# Архитектура Addiction v2

Apex использует native gRPC по адресу `gateway:50051`. [Контракт, настройка секретов и порядок обновления](docs/grpc.md). Прикладные HTTP-маршруты ниже доступны только в режиме совместимости `ADDICTION_REST_ENABLED=true`.

## 1. Цель и SLO

Addiction управляет каталогом аниме и предоставляет API для поиска, расписания, эпизодов и переводов. Воркеры обновляют данные независимо от запросов клиентов.

| Показатель | Цель |
|---|---|
| Расчётная нагрузка | 10 000 пользователей/день; запас 10×: 100 RPS устойчиво, 500 RPS на пике |
| Нагрузочный тест | 1 000 RPS на read-эндпоинты |
| p99 API на горячем кэше | < 150 мс |
| p99 API при чтении из PostgreSQL | < 400 мс |
| Обращения к внешним сайтам из API | 0 (guardrail-метрика `upstream_calls_from_api_total == 0`) |
| Доступность сохранённых данных | 99.9% |
| Деградация источника | не влияет на latency API: stale-ответ или `202 Accepted` |

## 2. Архитектура

```
Клиенты ──► API (FastAPI, stateless) ──► Redis (hot cache, fail-open)
                  │                         │
                  │ read                   └─► PostgreSQL 16 (каталог + очередь jobs)
                  ▼
             PostgreSQL (только SELECT + INSERT задачи в jobs)
                  ▲
                  │ claim задач (FOR UPDATE SKIP LOCKED)
        scheduler + worker-<source> + worker-links
                  │
                  ▼ timeout · retry · token bucket · circuit breaker · proxy
          внешние источники
```

Принципы:

- **API и ingestion — разные процессы и разные контейнеры.** API не импортирует `anime_parsers_ru`, `aiohttp`, `requests`, не знает про токены Kodik и не имеет доступа в интернет (internal network).
- **PostgreSQL — источник истины и очередь.** Redis — только горячий кэш с TTL; при его недоступности API читает PostgreSQL.
- **Никаких ожиданий источника в request path.** API отвечает `200` (fresh/stale), `202` + задача либо `404/503`.
- Один Docker-образ, разные entrypoint-команды.

### Контейнеры (`docker-compose.yml`)

| Сервис | Команда | Назначение |
|---|---|---|
| `migrate` | `alembic upgrade head` | миграции перед стартом (one-shot) |
| `api` | `uvicorn app.main:app` | read-only API |
| `scheduler` | `python -m app.workers.scheduler` | периодические задачи, singleton через advisory lock |
| `worker-aniliberty`, `worker-shikimori`, `worker-animego`, `worker-kodik` | `python -m app.workers.main --source <name>` | синхронизация источника |
| `worker-links` | `--source links` | резолв прямых HLS/MP4/DASH-ссылок |
| `postgres` | PostgreSQL 16 | каталог, очередь, freshness |
| `redis` | Redis 7, `volatile-lru`, 512 МБ | hot cache (DB 0); DB 1 — rate limit |
| `prometheus`, `grafana` (profile `monitoring`) | — | метрики и дашборды |

API, scheduler, migrate, PostgreSQL и Redis подключены только к `backend` с `internal: true`. Воркерам и мониторингу доступна также `edge`. Compose не публикует порты на хост.

## 3. Структура репозитория `addiction`

```
addiction
├── app/
│   ├── main.py                  # create_app(), lifespan, middleware
│   ├── core/                    # config, db, redis, logging, metrics, errors
│   ├── api/
│   │   ├── deps.py              # API-key, admin-key, cache, settings
│   │   ├── responses.py         # JSON + freshness-заголовки + ETag
│   │   ├── schemas/common.py    # Pydantic-схемы v2
│   │   ├── services/freshness.py# fresh/stale/202, enqueue, cache helpers
│   │   └── routes/              # system, search, anime, streams, schedule, catalog, jobs, admin
│   ├── domain/                  # models (SQLAlchemy), repositories, freshness, serializers
│   ├── ingestion/               # адаптеры, обработка ошибок и запись данных
│   └── workers/                 # queue, registry, handlers, periodic, scheduler, metrics_server
├── alembic/                     # env.py + versions/0001_initial.py
├── deploy/                      # prometheus.yml, grafana provisioning + dashboard
├── tests/                       # unit + integration (PostgreSQL/Redis)
├── docs/                        # архитектура и runbook (по мере развития)
├── docker-compose.yml
├── Dockerfile
├── pyproject.toml
└── .env.example
```

## 4. Модель данных

### 4.1. Схема каталога

- `anime` — единая карточка: `slug`, названия `ru/en/jp`, `kind`, `status`, `year`, `season`, `episodes_total`, `episode_duration`, `score`, `description`, `poster_url`, `genres[]`, `studios[]`, timestamps.
- `anime_external_ids` — маппинг ID: `(source, id_type, external_id)` уникален; `anime_id` → `anime.id`; хранит `url`.
- `anime_titles` — все варианты названий (`ru/en/jp/synonym`), GIN-индекс `pg_trgm` по `title` для локального поиска.
- `episodes` — `(anime_id, season, number)` уникален; `title`, `air_date`, `is_released`.
- `translations` — озвучки/субтитры: `(anime_id, source, translation_id)` уникален; `name`, `type`, `player`, `series_from`, `series_to`.
- `video_sources` — потоки: `source`, `kind` (`embed|hls|mp4|dash`), `quality`, `url`, `headers`, `timecodes`, `stream_key` (уникальный), `resolved_at`, `expires_at`, `state` (`ready|expired|failed`). Подписанные ссылки не вечные.
- `schedule_entries` — единое расписание: `source`, `external_id`, `air_at`, `episode_number`, `anime_id` (nullable).
- `updates` — лента обновлений озвучек: `source`, `external_id`, `kind`, `published_at`, `anime_id`.

### 4.2. Сырые данные и свежесть

- `raw_snapshots` — всё, что получали от источников: `source`, `operation`, `params_hash`, `source_url`, `http_status`, `payload JSONB`, `payload_bytes`, `content_hash`, `fetched_at`, `expires_at`. По нему можно повторно обработать данные после бага парсера/смены вёрстки.
- `data_freshness` — `(entity_type, entity_key, source)` PK; `fetched_at`, `fresh_until`, `stale_until`, `last_error`, `updated_at`. API агрегирует строки консервативно: `fresh_until = min(...)`, `stale_until = min(...)`.

### 4.3. Очередь и состояние источников

- `jobs` — `id`, `job_key`, `source`, `kind`, `payload JSONB`, `priority` (меньше = важнее), `state` (`queued|running|done|failed|dead`), `attempts`, `max_attempts`, `not_before`, `locked_by`, `locked_at`, `last_error`, timestamps.
  - partial unique index `uq_jobs_active_key(job_key) WHERE state IN ('queued','running')` — дедупликация активных задач;
  - partial index `ix_jobs_claim_queued(priority, not_before, id) WHERE state='queued'` — быстрый claim;
  - `ix_jobs_running_locked_at` — поиск зависших задач.
- `source_state` — `source` PK, `enabled`, `rate_limit_rps`, `burst`, `concurrency`, `circuit_open_until`, `last_success_at`, `last_error`, `token` (шифрованный), `token_checked_at`. Засеян миграцией для 6 источников.

### 4.4. Жизненный цикл задачи

1. Enqueue: `INSERT ... ON CONFLICT (job_key) WHERE state IN ('queued','running') DO UPDATE SET priority = LEAST(priority, new_priority)`.
2. Claim: `SELECT ... WHERE state='queued' AND not_before <= now() ORDER BY priority, not_before, id LIMIT 1 FOR UPDATE SKIP LOCKED` → `state='running'`, `attempts += 1`, commit.
3. Успех: `state='done'`, метрики `jobs_total{state="done"}`, `job_duration_seconds`.
4. Ошибка: retryable → `state='queued'` с exponential backoff + jitter; неretryable → `failed`; попытки исчерпаны → `dead`.
5. Recovery: `running` с `locked_at < now() - 120s` возвращаются в очередь или `dead`.
6. Пробуждение воркеров: `LISTEN/NOTIFY` в канале `addiction_jobs` + fallback-опрос каждые 0,5 с.

## 5. API v2

Префикс `/api/v2`. Ошибки: `{"error": {"code": "...", "message": "..."}}`. Заголовки ответа: `X-Request-Id`, `X-Data-Freshness: fresh|stale|missing|local`, `X-Data-Age`, `X-Job-Id`, `ETag`, `Cache-Control`, `Location`, `Retry-After`.

### 5.1. Эндпоинты

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/v2/search?q=&limit=&offset=&kind=&status=&year=&source=` | поиск по каталогу |
| GET | `/api/v2/anime/{ref}` | карточка по внутреннему id или slug |
| GET | `/api/v2/anime/by-external/{source}/{external_id}` | карточка по ID источника |
| GET | `/api/v2/anime/{id}/episodes?season=` | эпизоды |
| GET | `/api/v2/anime/{id}/translations` | озвучки/субтитры |
| GET | `/api/v2/anime/{id}/episodes/{number}/streams?season=&translation_id=&source=&quality=` | embed + прямые потоки |
| POST | `/api/v2/streams/resolve` | поставить задачу резолва |
| GET | `/api/v2/schedule?from=&to=&source=&limit=` | расписание |
| GET | `/api/v2/updates?source=&limit=` | обновления |
| GET | `/api/v2/season/current` | текущий сезон |
| GET | `/api/v2/catalog?genres=&types=&seasons=&year_from=&year_to=&sort=&page=&limit=` | каталог |
| GET | `/api/v2/catalog/filters` | справочники для фильтров |
| GET | `/api/v2/random?limit=` | случайные тайтлы |
| GET | `/api/v2/jobs/{id}` | статус задачи |
| GET | `/api/v2/sources` | состояние источников, очередей, Redis |
| POST | `/api/v2/admin/refresh` | ручная постановка задачи (X-Admin-Key) |
| GET | `/healthz`, `/readyz`, `/metrics`, `/docs`, `/redoc` | служебные |

### 5.2. Семантика чтения

1. Redis hit (payload не older than `fresh_until`/короткий stale TTL) → `200`.
2. PostgreSQL: есть данные + `now < fresh_until` → `200`, `fresh`, кэшируем до `min(fresh_until, now + 60s)`.
3. Есть данные + `now < stale_until` → сразу `200`, `stale`, ставим refresh-задачу (дедуплицируется), кэшируем на ≤ 10 с.
4. Данные есть, но нет строки freshness → считаем `stale`, отдаём и ставим refresh.
5. Данные старше `stale_until` или отсутствуют → `202 Accepted`, `meta.job_id`, `Location: /api/v2/jobs/{id}`, `Retry-After: 2`.
6. Поиск: всегда `200` с локальными результатами; если ничего не найдено — ставит `remote_search` и возвращает `meta.refresh_queued=true`, `meta.job_id`.
7. Потоки: embed-ссылки отдаются сразу; если прямых ссылок ещё нет — `200` с embed + фоновая задача `resolve_stream`; если нет вообще ничего — `202`.
8. Каталог/фильтры/рандом — всегда локальные, `meta.freshness="local"`, `200`.

### 5.3. Аутентификация

- `X-API-Key` — если задан `ADDICTION_API_KEY`, обязателен для `/api/v2/*`.
- `X-Admin-Key` — обязателен для `/api/v2/admin/*`; если `ADDICTION_ADMIN_API_KEY` не задан, admin API выключен (`403 admin_disabled`).
- `/healthz`, `/readyz`, `/metrics`, `/docs`, `/openapi.json` не требуют ключ.

## 6. Воркеры и ingestion

### 6.1. Адаптер источника

```python
class SourceAdapter(Protocol):
    source: str
    async def fetch_anime(self, external_id: str) -> RawResult: ...
    async def search(self, query: str, **filters) -> RawResult: ...
    async def schedule(self) -> RawResult: ...
```

Каждый вызов оборачивается в:

- `asyncio.timeout`: HTTP-шаг 2–5 с, операция 15–20 с;
- явные таймауты `httpx.Timeout` (connect 2 с, HTTP 4 с, на операцию 20 с);
- token bucket на источник (настройки из `source_state`: rps, burst, concurrency);
- retry с exponential backoff + jitter только на сетевые ошибки/5xx/429, с учётом `Retry-After`;
- circuit breaker: N ошибок → open на 30–120 с → half-open;

Транзакция ingestion: `raw_snapshots` + upsert нормализованных сущностей + upsert `data_freshness` + `source_state.last_success_at`.

### 6.2. Пайплайны

| Kind | Источники | Что делает | Приоритет |
|---|---|---|---|
| `sync_catalog` | aniliberty, shikimori | полный/инкрементальный каталог, жанры, сезоны | 80 |
| `sync_schedule` | aniliberty, shikimori, animego, kodik | расписание → `schedule_entries` | 50 |
| `sync_updates` | aniliberty, shikimori, animego | обновления озвучек → `updates` | 50 |
| `sync_season` | aniliberty, shikimori | текущий сезон | 50 |
| `sync_anime` | все, кроме links | карточка + эпизоды + переводы | 20 |
| `remote_search` | aniliberty, shikimori, animego, kodik | поиск в источнике и обновление каталога | 30 |
| `resolve_stream` | links, kodik | резолв прямых ссылок | 20 |
| `validate_token` / `refresh_kodik_token` | kodik | токен Kodik в `source_state` | 20 |
| `backfill` | все, кроме links | добор исторических данных | 100 |

### 6.3. Политика свежести

| Сущность | `fresh_until` | `stale_until` |
|---|---|---|
| Справочники | 7 дней | 30 дней |
| Расписание / онгоинги | 5–15 мин | 1–2 часа |
| Обновления / текущий сезон | 10–15 мин | 2 часа |
| Карточка, эпизоды и переводы активных релизов | Онгоинг 25 мин, анонс 6 ч, недавно завершённые 24 ч | Карточка 14 дней, эпизоды и переводы 7 дней |
| Архив после первичной загрузки | При обращении через 24 ч для популярных или 7 дней для остальных | 200 stale без предельного срока для сохранённых метаданных |
| Embed-потоки | 6–24 часа | 7 дней |
| Прямые HLS/MP4 | срок жизни подписанной ссылки (15–30 мин) | не отдаём просроченные |

### 6.4. Резолв потоков

- Embed-ссылка стабильна, кэшируется надолго.
- Прямые ссылки: `stream_key = anime:episode:translation:source:kind:quality`, TTL = `min(expires_at ссылки, 15–30 мин)`.
- При истечении строка не отдаётся (`expires_at > now()`), при запросе ставится `resolve_stream`.
- Сервис хранит метаданные и ссылки без видеофайлов.

### 6.5. Scheduler

- Singleton через `pg_try_advisory_lock`; без лидерства процесс работает в standby и перепроверяет lock.
- Периодические задачи с jitter: справочники — раз в сутки, каталог — инкрементально раз в час, расписание — 5–15 мин, обновления/сезон — 10–15 мин, карточки — по freshness.
- Recovery зависших `running`-задач.
- При переполнении очереди перестаёт ставить low-priority `backfill`.

## 7. Кэш и деградация

- Redis: ключи `addiction:v2:<entity>`, `orjson`, TTL ≤ 60 с и всегда ≤ остатка `fresh_until`.
- При ошибке Redis: breaker открывается на `ADDICTION_REDIS_BREAKER_COOLDOWN_S` (5 с), чтения/записи мгновенно пропускаются, запрос обслуживается из PostgreSQL. Никаких 2-секундных таймаутов.
- `/readyz`: PostgreSQL обязателен; Redis — необязателен (статус `degraded`, readiness остаётся `ok`).
- Клиентский rate limit: token bucket в Redis DB 1, заголовки `X-RateLimit-*`, `429` + `Retry-After`, load shedding для low-priority.

## 8. Prometheus, логи, алерты

### API

- `http_requests_total{method,route,status}` — route только шаблон пути;
- `http_request_duration_seconds{method,route}` — histogram;
- `http_in_flight_requests`;
- `cache_reads_total{layer,result}`, `cache_writes_total{layer,result}`;
- `stale_served_total{route}`, `pending_responses_total{route}`, `jobs_enqueued_total{kind,priority}`;
- `db_queries_total{operation,result}`, `db_query_duration_seconds{operation}`, `db_pool_connections{state}`, `db_available`, `redis_available`;
- `upstream_calls_from_api_total` — **guardrail, всегда 0**.

### Воркеры

- `upstream_requests_total{source,operation,result}`, `upstream_latency_seconds{source,operation}`;
- `upstream_rate_limit_hits_total{source}`, `circuit_breaker_state{source}`;
- `jobs_total{source,kind,state}`, `job_duration_seconds{source,kind}`, `queue_depth{source}`, `queue_age_seconds{source}`;
- `sync_last_success_timestamp{source,operation}`, `kodik_token_valid`;
- `worker_up{source}`, `worker_registered_handlers{source}`, `scheduler_leader`.

### Алерты

- p99 API > 300 мс;
- `upstream_calls_from_api_total > 0`;
- доля stale-ответов > 20%;
- `queue_age_seconds > 60`;
- всплеск 429/5xx от источника, circuit breaker open;
- свежесть хуже SLO (`time() - sync_last_success_timestamp > ...`);
- PostgreSQL/Redis недоступны.

Логи — JSON в stdout: `ts`, `level`, `logger`, `msg`, `request_id`, `route`, `method`, `status`, `latency_ms`, `source`, `job_id`, `event`, `error`, traceback. Трейсы — OpenTelemetry.

## 9. Тестирование

- **Unit**: config, freshness (`assess_freshness`, `combine_freshness`, `ttl_until`), сериализация, error handlers, ответы/заголовки/ETag, admin auth, сезон.
- **Integration** (PostgreSQL + Redis): миграции, поиск, каталог, CRUD-каталог, очередь (`enqueue`/dedup/claim/retry/dead/recovery/stats), API-сценарии `fresh/stale/202`, Redis fail-open.
- **Contract fixtures**: записанные `raw_snapshots` источников → парсер + нормализация.
- **Load (k6)**: 100 / 500 / 1000 RPS; критерии — p99 в SLO, error rate < 0.1%, `upstream_calls_from_api_total == 0`.
- **Chaos**: Redis down, источник 429/500/timeout, очередь переполнена, воркеры остановлены — API остаётся в SLO (stale/202).
- **CI**: ruff, pytest, alembic upgrade, сборка образа.

## 10. Нагрузочные тесты

**Нагрузка.** k6 через Nginx, три прогретых ключа, 30 с на режим. Для одного генератора временно повышен лимит до 1 500 RPS, после теста восстановлены 120 RPS и burst 240. Итоги успешных прогонов, p99 в мс.

| Целевой RPS | Карточка | Расписание | Поиск | HTTP-ошибок | Пропущено |
|---|---:|---:|---:|---:|---:|
| 500 | 73,47 | 81,17 | 93,06 | 0 | 0 |
| 1 000 | 96,19 | 94,33 | 112,43 | 0 | 0 |

При 1 000 RPS генератор выполнил 30 000 итераций. Эти показатели относятся к коротким запросам с прогретым кэшем и не характеризуют длительную нагрузку или работу с холодным кэшем.

## 11. Ограничения и контроль качества

- В `app/api/**` нет импортов `anime_parsers_ru`, `aiohttp`, `requests` и внешних URL источников.
- `upstream_calls_from_api_total == 0` в проде.
- API не ждёт инициализацию Kodik/токен/внешний сайт.
- Redis недоступен → p99 не растёт больше чем на ~100 мс (падение на PostgreSQL).
- Источник лежит → stale или `202`, а не 4–7 секунд.
- Каждый payload от источника сохранён в `raw_snapshots`.
- Прямые видео-URL не отдаются после `expires_at`; видеофайлы не хранятся.

## Данные Anipex

Миграции 0005 и 0006 добавляют JSONB-метаданные тайтлов и эпизодов, таблицу разделов с ключом (anime_id, section), лимиты AniList и Jikan и индексы. После миграций для существующей базы можно выполнить `docker compose run --rm --no-deps scheduler python -m app.ingestion.replay`. Команда дополняет пропущенные поля из raw_snapshots, сохраняя имеющиеся значения и сроки свежести.

Задачи sync_section выполняет worker-shikimori. Для каждого провайдера применяются его собственные настройки source_state. Успешные ответы записываются в raw_snapshots в транзакции с обновлением зеркала. Загрузка MAL через Jikan имеет низкий приоритет и одну попытку, при заполненной очереди пропускается. Внешние ID выбираются одним запросом на страницу. Без горячего кэша стандартный каталог выполняет три SELECT для подсчёта, выборки тайтлов и загрузки их идентификаторов.
