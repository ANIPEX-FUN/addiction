# Addiction v2 — план реализации

> Статус: Этапы 0–2 завершены. Этап 3 проходит нагрузочную проверку в Kiri.
> Зафиксированные решения: **Python API + Python workers**, **только новый API `/api/v2`**, **Docker Compose / Kiri + PostgreSQL + Redis**.

## 1. Цель и SLO

Addiction отдаёт метаданные и ссылки из собственного зеркала и не зависит от доступности внешних источников в момент пользовательского запроса.

| Показатель | Цель |
|---|---|
| Расчётная нагрузка | 10 000 пользователей/день; запас 10×: 100 RPS устойчиво, 500 RPS на пике |
| Нагрузочный тест | 1 000 RPS на read-эндпоинты |
| p99 API на горячем кэше | < 150 мс |
| p99 API при чтении из PostgreSQL | < 400 мс |
| Обращения к внешним сайтам из API | 0 (guardrail-метрика `upstream_calls_from_api_total == 0`) |
| Доступность зазеркаленных данных | 99.9% |
| Деградация источника | не влияет на latency API: stale-ответ или `202 Accepted` |

## 2. Архитектура

```
Клиенты ──► API (FastAPI, stateless) ──► Redis (hot cache, fail-open)
                  │                         │
                  │ read                   └─► PostgreSQL 16 (зеркало + очередь jobs)
                  ▼
             PostgreSQL (только SELECT + INSERT задачи в jobs)
                  ▲
                  │ claim задач (FOR UPDATE SKIP LOCKED)
        scheduler + worker-<source> + worker-links
                  │
                  ▼ timeout · retry · token bucket · circuit breaker · proxy
          внешние источники (Этап 1 — JSON через httpx.AsyncClient)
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
| `postgres` | PostgreSQL 16 | зеркало, очередь, freshness |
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
│   ├── ingestion/               # contracts, adapters, resilience, mirror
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

### 4.1. Нормализованное зеркало

- `anime` — единая карточка: `slug`, названия `ru/en/jp`, `kind`, `status`, `year`, `season`, `episodes_total`, `episode_duration`, `score`, `description`, `poster_url`, `genres[]`, `studios[]`, timestamps.
- `anime_external_ids` — маппинг ID: `(source, id_type, external_id)` уникален; `anime_id` → `anime.id`; хранит `url`.
- `anime_titles` — все варианты названий (`ru/en/jp/synonym`), GIN-индекс `pg_trgm` по `title` для локального поиска.
- `episodes` — `(anime_id, season, number)` уникален; `title`, `air_date`, `is_released`.
- `translations` — озвучки/субтитры: `(anime_id, source, translation_id)` уникален; `name`, `type`, `player`, `series_from`, `series_to`.
- `video_sources` — потоки: `source`, `kind` (`embed|hls|mp4|dash`), `quality`, `url`, `headers`, `timecodes`, `stream_key` (уникальный), `resolved_at`, `expires_at`, `state` (`ready|expired|failed`). Подписанные ссылки не вечные.
- `schedule_entries` — единое расписание: `source`, `external_id`, `air_at`, `episode_number`, `anime_id` (nullable).
- `updates` — лента обновлений озвучек: `source`, `external_id`, `kind`, `published_at`, `anime_id`.

### 4.2. Сырые данные и свежесть

- `raw_snapshots` — всё, что получали от источников: `source`, `operation`, `params_hash`, `source_url`, `http_status`, `payload JSONB`, `payload_bytes`, `content_hash`, `fetched_at`, `expires_at`. По нему можно переразобрать зеркало после бага парсера/смены вёрстки.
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
| GET | `/api/v2/search?q=&limit=&offset=&kind=&status=&year=&source=` | локальный поиск по зеркалу |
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
- HTML-парсеры понадобятся для других источников на Этапе 2.

Транзакция ingestion: `raw_snapshots` + upsert нормализованных сущностей + upsert `data_freshness` + `source_state.last_success_at`.

### 6.2. Пайплайны

| Kind | Источники | Что делает | Приоритет |
|---|---|---|---|
| `sync_catalog` | aniliberty, shikimori | полный/инкрементальный каталог, жанры, сезоны | 80 |
| `sync_schedule` | aniliberty, shikimori, animego, kodik | расписание → `schedule_entries` | 50 |
| `sync_updates` | aniliberty, shikimori, animego | обновления озвучек → `updates` | 50 |
| `sync_season` | aniliberty, shikimori | текущий сезон | 50 |
| `sync_anime` | все, кроме links | карточка + эпизоды + переводы | 20 |
| `remote_search` | aniliberty, shikimori, animego, kodik | поиск в источнике и наполнение зеркала | 30 |
| `resolve_stream` | links, kodik | резолв прямых ссылок | 20 |
| `validate_token` / `refresh_kodik_token` | kodik | токен Kodik в `source_state` | 20 |
| `backfill` | все, кроме links | добор исторических данных | 100 |

### 6.3. Политика свежести

| Сущность | `fresh_until` | `stale_until` |
|---|---|---|
| Справочники | 7 дней | 30 дней |
| Расписание / онгоинги | 5–15 мин | 1–2 часа |
| Обновления / текущий сезон | 10–15 мин | 2 часа |
| Карточка аниме | 1–6 часов (горячие — 1 ч) | 14 дней |
| Эпизоды / переводы | 3–6 часов | 7 дней |
| Embed-потоки | 6–24 часа | 7 дней |
| Прямые HLS/MP4 | срок жизни подписанной ссылки (15–30 мин) | не отдаём просроченные |

### 6.4. Резолв потоков

- Embed-ссылка стабильна, кэшируется надолго.
- Прямые ссылки: `stream_key = anime:episode:translation:source:kind:quality`, TTL = `min(expires_at ссылки, 15–30 мин)`.
- При истечении строка не отдаётся (`expires_at > now()`), при запросе ставится `resolve_stream`.
- Видеофайлы не зеркалируются — только метаданные и ссылки.

### 6.5. Scheduler

- Singleton через `pg_try_advisory_lock`; без лидерства процесс работает в standby и перепроверяет lock.
- Периодические задачи с jitter: справочники — раз в сутки, каталог — инкрементально раз в час, расписание — 5–15 мин, обновления/сезон — 10–15 мин, карточки — по freshness.
- Recovery зависших `running`-задач.
- При переполнении очереди перестаёт ставить low-priority `backfill`.

## 7. Кэш и деградация

- Redis: ключи `addiction:v2:<entity>`, `orjson`, TTL ≤ 60 с и всегда ≤ остатка `fresh_until`.
- При ошибке Redis: breaker открывается на `ADDICTION_REDIS_BREAKER_COOLDOWN_S` (5 с), чтения/записи мгновенно пропускаются, запрос обслуживается из PostgreSQL. Никаких 2-секундных таймаутов.
- `/readyz`: PostgreSQL обязателен; Redis — необязателен (статус `degraded`, readiness остаётся `ok`).
- Клиентский rate limit (Этап 2): token bucket в Redis DB 1, заголовки `X-RateLimit-*`, `429` + `Retry-After`, load shedding для low-priority.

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

Логи — JSON в stdout: `ts`, `level`, `logger`, `msg`, `request_id`, `route`, `method`, `status`, `latency_ms`, `source`, `job_id`, `event`, `error`, traceback. Трейсы — OpenTelemetry (Этап 2).

## 9. Тестирование

- **Unit**: config, freshness (`assess_freshness`, `combine_freshness`, `ttl_until`), сериализация, error handlers, ответы/заголовки/ETag, admin auth, сезон.
- **Integration** (PostgreSQL + Redis): миграции, поиск, каталог, CRUD-зеркало, очередь (`enqueue`/dedup/claim/retry/dead/recovery/stats), API-сценарии `fresh/stale/202`, Redis fail-open.
- **Contract fixtures** (Этап 1–2): записанные `raw_snapshots` источников → парсер + нормализация.
- **Load (k6)**: 100 / 500 / 1000 RPS; критерии — p99 в SLO, error rate < 0.1%, `upstream_calls_from_api_total == 0`.
- **Chaos**: Redis down, источник 429/500/timeout, очередь переполнена, воркеры остановлены — API остаётся в SLO (stale/202).
- **CI**: ruff, pytest, alembic upgrade, сборка образа.

## 10. Дорожная карта

### Этап 0 — Каркас (завершён 22.12.2026)
- Репозиторий, `pyproject.toml`, Dockerfile, compose, Prometheus, Grafana.
- Alembic + начальная схема БД.
- API v2 (read-эндпоинты, freshness, Redis-кэш, метрики, health/ready, JSON-логи).
- Воркеры-заглушки и scheduler с heartbeat, метриками и advisory lock.
- Тесты, README, этот план.
- **Готово, когда**: `docker compose up` поднимает стек, миграции применяются, `/healthz`, `/readyz`, `/metrics` отвечают, unit/integration-тесты зелёные.
- **Фактический результат**: 48 тестов зелёные (29 unit + 19 integration против PostgreSQL 16 + Redis 7), `ruff` чист; живой uvicorn проверен по HTTP (`healthz`, `readyz`, поиск, `fresh`/`stale`/`202`/`304`, стримы, CORS, `upstream_calls_from_api_total == 0`); Docker-образ собран, compose-стек (`migrate`, `api`, `scheduler`, 6 воркеров) поднялся с зелёными healthcheck'ами, Prometheus scrape'ит 9/9 targets, Grafana провижнит дашборд. Исправлено по итогам проверки: job коммитится до отправки `202` (в `enqueue_refresh`/`try_enqueue_refresh`), `ON CONFLICT` в очереди использует литеральный partial-index предикат (стабильный generic plan), жанры каталога матчатся без учёта регистра, Redis-клиент без `encoding=None` (совместимость с redis-py 8), worker metrics server на HTTP/1.0. В тестовом окружении `docker compose` работает через context `kiri`, который не публикует host-порты compose-сервисов; проверка выполнялась изнутри контейнеров, в Этапе 1 публикацию портов убрали из Compose.

### Этап 1 — Ядро зеркала (завершён 22.12.2026)

`app/ingestion/contracts.py` содержит протокол из §6.1. `RawResult` объединяет основной payload и список `RawSnapshotRecord` по HTTP-ответам. Адаптеры используют `httpx.AsyncClient` с подменяемым транспортом. Успешная операция фиксирует снимки, сущности, свежесть и состояние источника до завершения job. Счётчик последовательных ошибок, token bucket и semaphore локальны процессу. Поле `source_state.circuit_open_until` задаёт срок блокировки источника. Право на одну пробу выдаёт условный UPDATE.

AniLiberty совмещает week и now, жанры и каталог запрашиваются отдельно. Проверено на живых данных, что сезон и год нужно передавать в `f.seasons` и `f.years`. Shikimori отдаёт номер и дату следующей серии в `/api/calendar` за один запрос. Серии из детальных карточек восстанавливаются приблизительно. Синтетические записи сохраняют названия и флаг выхода от AniLiberty. Набор переводов Shikimori пустой и имеет собственную свежесть.

В реестре по семь обработчиков на источник. Лидер запускает периодическую синхронизацию, API ставит пользовательские задачи. Расписание обновляется через 8,5–10 мин, обновления и сезон через 10,2–12 мин, каталог примерно раз в час, справочник жанров раз в сутки. Первичная загрузка идёт по странице с курсором в завершённых jobs. Догрузка приостанавливается при 500 задачах на источник. Подробности запуска и тестов приведены в [README](README.md).

**Результат проверки в Kiri.** Прошли 64 теста (37 unit и 27 integration с PostgreSQL 16 и Redis 7), `ruff check .` без замечаний. Compose собран без публикации портов, миграция выполнена. Живые источники заполнили обе ленты и расписания. Во время проверки в БД было 898 снимков (462 AniLiberty, 436 Shikimori). Это промежуточный объём при bootstrap. Семь карточек Shikimori вернули 404, они переведены в failed. Для таких задач автоматический повтор ограничен одним разом в сутки. Prometheus видит 9/9 целей, promtool проверил десять правил, Grafana загрузила Addiction v2 — Overview. В API `upstream_calls_from_api_total = 0`.

**k6.** Три прогретых ключа с равномерным распределением запросов. В таблице приведён p99 в миллисекундах. Ошибок и пропущенных итераций в указанных прогонах не было.

| Режим | RPS / время | Поиск | Карточка | Расписание |
|---|---|---:|---:|---:|
| Работают воркеры и scheduler | 100 / 60 с | 32,27 | 9,70 | 10,94 |
| Воркеры и scheduler остановлены | 100 / 60 с | 144,54 | 22,89 | 28,90 |
| PostgreSQL, кэш выключен | 10 / 30 с | 251,89 | 51,26 | 31,11 |

Первые прогоны выявили обращения к БД до Redis и перегрузку при одновременных промахах. После переноса чтения кэша и добавления ограниченного кэша процесса замерили работу без воркеров. Затем объединили одновременные промахи поиска и повторили проверку с работающими воркерами. Из 6009 запросов с прогревом 5974 обслужены кэшем процесса. Это проверка горячих ключей. Производительность при высокой доле промахов, прирост p99 при отказе Redis из §11, пики 500 RPS и 1000 RPS этим прогоном не подтверждены.

### Этап 2 — Источники и потоки (завершён 22.12.2026)
- `worker-animego`, `worker-kodik`, `worker-links`; Kodik token manager.
- Резолв потоков с TTL, embed-fallback, `resolve_stream`.
- Клиентский rate limit, load shedding, circuit breaker для источников.
- Расширение дашбордов и алертов на остальные источники, OTel и дополнительные контрактные фикстуры.
- **Готово, когда**: хаос-тесты не ломают SLO; все источники синхронизируются по расписанию.

**Реализовано.** Четыре источника, отдельный worker-links и управление предоставленным токеном Kodik. JutSu исключён из активного состава v2. Миграции сохраняют старые записи. AnimeGO загружает HTML и JSON плеера, Kodik использует POST и курсор из next_page. В снимках токен заменяется маркером. Для Kodik обновление токена означает повторное чтение и проверку секрета. Расписание Kodik ограничено первой страницей онгоингов, у AnimeGO дата без времени получает 12:00 UTC. Резолв сохраняет только ссылки из метаданных. Прямые ссылки действуют до 15 минут, embed до 12 часов с учётом меньшего срока источника. На живых ответах получены HLS и embed. MP4 и DASH проверялись на тестовых данных.

**Защита API.** Квоты по IP в Redis DB 1, 429, ограничение нагрузки на поиск, каталог и admin, пропуск фонового поиска при заполненной очереди. Одновременные промахи карточек и расписания объединяются. Повторное обращение за активной задачей с достаточным приоритетом обходится без UPDATE. В PostgreSQL добавлены GIN-индексы для поиска и поддержка длинных идентификаторов релизов. Проверено прохождение страницы AnimeGO с идентификатором длиной 135 символов.

**Проверка Kiri.** Compose без host-портов, Alembic до 0003_search, Prometheus 8/8, 13 правил прошли promtool, Grafana загрузила 14 панелей. OTLP-коллектор принял трассировки. В ходе загрузки проверены снимки всех четырёх источников и нулевой upstream_calls_from_api_total. Сценарии 429/503/таймаута источника и переполнения очереди покрыты тестами.

**Отказ Redis и остановка всех воркеров и scheduler.** Первый прогон выявил 53 ошибки при конкуренции за задачи. После исправления tests/load/chaos.js выполнил 3 000 проверок на двух карточках (100 RPS, 30 с) без ошибок и потери итераций. p99 для 200 stale составил 35,42 мс, для 202 с Location и Retry-After — 27,34 мс. На тех же ключах при работающем Redis без воркеров прошли 3 001 из 3 001 проверок, p99 соответственно 18,00 и 45,02 мс. Это отдельные прогоны повторяющихся запросов к двум ключам. Разница p99 при отказе Redis укладывается в 100 мс.

**Итоговый прогон.** 77 тестов (40 unit, 37 integration), ruff без замечаний. В промежуточных прогонах при bootstrap горячий p99 превышал цель, были пропуски итераций. После объединения промахов и изменений очереди при работающих воркерах, мониторинге и OTLP сценарий tests/load/mirror.js прошёл 6 000 итераций за 60 с при 100 RPS. Ошибок и пропусков нет. p99 поиска 42,98 мс, карточки 25,02 мс, расписания 22,59 мс. Нагрузка распределена равномерно между тремя прогретыми ключами. Большая выборка холодных ключей, 500/1000 RPS и длительная нагрузка остаются для Этапа 3.

### Этап 3 — Эксплуатация и переключение (идёт часовой прогон)
- Нагрузочный тест 1000 RPS, soak 1–2 часа.
- Бэкапы PostgreSQL, retention `raw_snapshots`, runbook.
- Деплой на Kiri/Compose, reverse proxy, canary, наблюдение; выключение legacy.

**Состояние 22.12.2026.** Рабочий проект Addiction расположен в корне, переменные окружения имеют префикс ADDICTION_. Удалены старый API, локальный архив парсеров, два остановленных контейнера старого API и его Redis, оба тома кэша и старые образы проекта. Новый стек использует отдельные тома. Секрет Kodik вынесен из исходников. История миграций нужна для обновления схемы и остаётся в репозитории.

**Kiri.** Пять реплик API и canary за Nginx. Для проверки маршрута 5% запросов направляется на canary с тем же локальным образом. Внешнее переключение публичного домена не выполнялось. Prometheus видит 13/13 целей, Grafana загружает 39 панелей и обновляет данные раз в 10 с. Проверены все запросы панелей, 15 правил promtool, guardrail = 0, 79 тестов и ruff. [Инструкция](deploy/RUNBOOK.md) описывает локальные порты и откат.

**Восстановление.** Резервные копии PostgreSQL создаются при запуске backup и каждые сутки. Срок хранения на отдельном локальном томе — семь дней. Копия восстановлена в отдельную проверочную БД, подтверждены ревизия 0003_search, 768 карточек и 127 снимков. Для raw_snapshots применяется expires_at с пакетной очисткой до 1 000 записей за минуту. Внешняя копия и доставка уведомлений требуют отдельного хранилища и канала.

**Нагрузка.** k6 через Nginx, три прогретых ключа, 30 с на режим. Для одного генератора временно повышен лимит до 1 500 RPS, после теста восстановлены 120 RPS и burst 240. Итоги успешных прогонов, p99 в мс.

| Целевой RPS | Карточка | Расписание | Поиск | HTTP-ошибок | Пропущено |
|---|---:|---:|---:|---:|---:|
| 500 | 73,47 | 81,17 | 93,06 | 0 | 0 |
| 1 000 | 96,19 | 94,33 | 112,43 | 0 | 0 |

Первые прогоны показали перегрузку, а при перезапуске контейнеров часть запросов завершилась ошибкой. Уменьшены время keepalive и объём синхронных логов. Добавлены реплики, повторное использование сериализованных публичных ответов до двух секунд в пределах TTL и подсчёт общего числа совпадений в запросе страницы поиска. В итоговом тесте выполнено 30 000 итераций при заданной скорости 1 000 RPS, средняя скорость с учётом времени запуска k6 — 984 итерации/с. Это не проверка произвольного холодного каталога. Часовой прогон 100 RPS со штатными квотами запущен в контейнере addiction-soak. Его результат проверяется отдельно.

## 11. Guardrail-ы приёмки

- В `app/api/**` нет импортов `anime_parsers_ru`, `aiohttp`, `requests` и внешних URL источников.
- `upstream_calls_from_api_total == 0` в проде.
- API не ждёт инициализацию Kodik/токен/внешний сайт.
- Redis недоступен → p99 не растёт больше чем на ~100 мс (падение на PostgreSQL).
- Источник лежит → stale или `202`, а не 4–7 секунд.
- Каждый payload от источника сохранён в `raw_snapshots`.
- Прямые видео-URL не отдаются после `expires_at`; видеофайлы не зеркалируются.
