![Anipex](docs/banner.jpg)

# Addiction v2

**API метаданных аниме для Anipex** собирает каталог, расписание, эпизоды и переводы из AniLiberty, Shikimori, AnimeGO и Kodik. FastAPI отвечает из PostgreSQL и Redis. Фоновые воркеры обновляют данные независимо от пользовательских запросов.

[Быстрый старт](#быстрый-старт) · [Эндпоинты](#эндпоинты) · [Настройка](#переменные-окружения) · [Архитектура](plan.md) · [Эксплуатация](deploy/RUNBOOK.md)

## Снимок Grafana

[![100 запросов в секунду, задержка p99 4,97 мс, 0 ответов 5xx за 5 минут, 3 задачи в очереди](docs/metrics.svg)](docs/grafana.png)

<details>
<summary>Показать графики запросов, задержек и фоновых задач</summary>

![Панель Grafana с динамикой ответов API, обращений к источникам и обработки очереди](docs/grafana.png)

[Конфигурация панели](deploy/grafana/dashboards/addiction-overview.json) · [Методика нагрузочного теста](#проверка-нагрузки)

</details>

## Состояние проекта

- **API `/api/v2`**: поиск, карточки, эпизоды, переводы, потоки, расписание, обновления, сезон, каталог, фильтры, random, задачи, источники, admin refresh.
- **Freshness-семантика**: `200 fresh`, `200 stale` + фоновая refresh-задача, `202 Accepted` + `Location: /api/v2/jobs/{id}` при отсутствии/истечении данных.
- **PostgreSQL-схема** (Alembic до `0003_search`): нормализованное зеркало, `raw_snapshots`, `data_freshness`, `jobs` с partial unique index, `source_state`.
- **Очередь на PostgreSQL**: enqueue с дедупликацией активных задач, claim `FOR UPDATE SKIP LOCKED`, retry с backoff+jitter, recovery зависших задач.
- **Redis hot cache**: `orjson`, короткие таймауты, circuit breaker, fail-open на PostgreSQL.
- **Воркеры и scheduler**: отдельные процессы, heartbeat, `/metrics` на порту 9101, advisory lock для scheduler. Подключены AniLiberty, Shikimori, AnimeGO, Kodik и отдельный worker-links.
- **Prometheus + Grafana** (profile `monitoring`), JSON-логи с `request_id`.
- **Docker Compose / Kiri Runtime**: API изолирован во внутренней сети без выхода в интернет.
- **Этап 2** прошёл 77 тестов (40 unit и 37 integration). Результаты нагрузочной проверки и ограничения приведены в [плане](plan.md#10-дорожная-карта). Первичная загрузка продолжается в фоне после запуска API.

**Этап 3** развернут в Kiri. Прошли 79 тестов и короткие прогоны на 500 и 1 000 RPS с повышенной квотой генератора. Условия и результаты указаны в [плане](plan.md#10-дорожная-карта).

## Локальная эксплуатация

В [инструкции по эксплуатации](deploy/RUNBOOK.md) описаны запуск полного стека, резервные копии, проверка восстановления и откат canary. Параметры окружения используют префикс `ADDICTION_`. Приложение и Compose находятся в корне репозитория.

- [Сводный экран](http://127.0.0.1:9090/graph) открывает Grafana с автообновлением раз в 10 с. [Список целей](http://127.0.0.1:9090/targets) и [PromQL](http://127.0.0.1:9091/graph) доступны отдельно.
- [API через Nginx](http://127.0.0.1:8080/api/v2/schedule) принимает только v2. Публикация на loopback включается через deploy/local.yml.
- Резервные копии хранятся семь дней в отдельном томе. Scheduler удаляет истёкшие raw_snapshots партиями до 1 000 строк раз в минуту. Срок новых снимков задаёт ADDICTION_RAW_SNAPSHOT_TTL_DAYS (30 дней).

## Быстрый старт

```bash
cd addiction
cp .env.example .env        # опционально
docker compose up -d --build
# с мониторингом:
docker compose --profile monitoring up -d --build
```

В Kiri используйте контекст `kiri`. Базовый файл Compose не публикует порты. API и scheduler подключены только к внутренней сети `backend`. Проверки выполняются в контейнерах.

```bash
docker compose exec api curl -fsS localhost:8000/readyz
docker compose exec api curl -fsS localhost:8000/metrics
docker compose exec api curl -i localhost:8000/api/v2/schedule
docker compose exec api curl -i localhost:8000/api/v2/anime/by-external/shikimori/52991
docker compose exec postgres psql -U addiction -d addiction -c "select source,kind,state,count(*) from jobs group by 1,2,3"
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
```

При первом запросе возможен `202`. Задача уже закоммичена, её статус доступен по `Location`. Через `Retry-After: 2` повторите исходный запрос. Панель Grafana и правила Prometheus из `deploy/alerts.yml` включаются профилем `monitoring`. Доставка уведомлений во внешние каналы не настроена.

## Переменные окружения

Все настройки имеют префикс `ADDICTION_`; полный список — в [`.env.example`](.env.example).

Ключевые:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `ADDICTION_API_KEY` | Если задан — обязательный `X-API-Key` для `/api/v2/*` | пусто |
| `ADDICTION_ADMIN_API_KEY` | Ключ для `/api/v2/admin/*`; без него admin API выключен | пусто |
| `ADDICTION_CORS_ORIGINS` | `*` или домены через запятую | `*` |
| `ADDICTION_DATABASE_URL` | PostgreSQL DSN (asyncpg) | `postgresql+asyncpg://addiction:addiction@localhost:5432/addiction` |
| `ADDICTION_REDIS_URL` | Redis для hot cache | `redis://localhost:6379/0` |
| `ADDICTION_REDIS_SOCKET_TIMEOUT_MS` / `ADDICTION_REDIS_CONNECT_TIMEOUT_MS` | Таймауты Redis | `100` / `100` |
| `ADDICTION_DB_STATEMENT_TIMEOUT_MS` | `statement_timeout` для запросов API | `500` |
| `ADDICTION_CACHE_MAX_TTL_S` | Максимальный TTL горячего кэша | `60` |
| `ADDICTION_WORKER_METRICS_PORT` | Порт `/metrics` воркеров и scheduler | `9101` |
| `ADDICTION_WORKER_HEARTBEAT_SECONDS` | Период heartbeat/обновления queue-метрик | `15` |

## Эндпоинты

Базовый префикс — `/api/v2`. Ошибки: `{"error": {"code": "...", "message": "..."}}`.

| Метод | Путь | Описание |
|---|---|---|
| GET | `/api/v2/search?q=&limit=&offset=&kind=&status=&year=&source=` | Локальный поиск; при 0 результатов ставит `remote_search` |
| GET | `/api/v2/anime/{id\|slug}` | Карточка |
| GET | `/api/v2/anime/by-external/{source}/{external_id}` | Карточка по ID источника |
| GET | `/api/v2/anime/{id}/episodes?season=` | Эпизоды |
| GET | `/api/v2/anime/{id}/translations` | Переводы |
| GET | `/api/v2/anime/{id}/episodes/{number}/streams?season=&translation_id=&source=&quality=` | Embed + прямые потоки |
| POST | `/api/v2/streams/resolve` | Задача резолва потоков |
| GET | `/api/v2/schedule?from=&to=&source=&limit=` | Расписание |
| GET | `/api/v2/updates?source=&limit=` | Обновления озвучек |
| GET | `/api/v2/season/current` | Текущий сезон |
| GET | `/api/v2/catalog?genres=&types=&seasons=&year_from=&year_to=&sort=&page=&limit=` | Каталог |
| GET | `/api/v2/catalog/filters` | Справочники фильтров |
| GET | `/api/v2/catalog/random?limit=` | Случайные тайтлы |
| GET | `/api/v2/jobs/{id}` | Статус задачи |
| GET | `/api/v2/sources` | Источники, очереди, Redis |
| POST | `/api/v2/admin/refresh` | Ручная постановка задачи (`X-Admin-Key`) |
| GET | `/healthz`, `/readyz`, `/metrics`, `/docs`, `/redoc` | Служебные |

### Семантика ответов

- `200`, `X-Data-Freshness: fresh` — данные свежие.
- `200`, `X-Data-Freshness: stale` — данные просрочены, но в пределах `stale_until`; в фоне поставлена refresh-задача (`meta.job_id`, `meta.refresh_queued`).
- `200`, `X-Data-Freshness: local` — локальные выборки (поиск, каталог, потоки, задачи, источники).
- `202`, `X-Data-Freshness: missing`, `Location: /api/v2/jobs/{id}`, `Retry-After: 2` — данных нет или они старше `stale_until`; задача поставлена в очередь.
- `503 db_unavailable` / `queue_unavailable` — временная недоступность; есть `Retry-After`.
- `ETag` и `If-None-Match` → `304` для `200 GET`.

## Разработка

```bash
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check .
```

### Тесты

- `tests/unit` — без внешних сервисов: freshness, сезон, refresh-хелперы, error handlers, readiness (с фейками), метрики.
- `tests/integration` — PostgreSQL + Redis. Запускаются, если заданы `ADDICTION_TEST_DATABASE_URL` (и опционально `ADDICTION_TEST_REDIS_URL`), иначе `skipped`. Тесты очищают таблицы и Redis. Используйте отдельный проект с одноразовыми томами.

```bash
docker compose -p addictioncheck up -d --wait postgres redis
docker build --target test -t addictioncheck-tests .
docker run --rm --network addictioncheck_backend -e ADDICTION_TEST_DATABASE_URL=postgresql+asyncpg://addiction:addiction@postgres:5432/addiction -e ADDICTION_TEST_REDIS_URL=redis://redis:6379/0 addictioncheck-tests
docker compose -p addictioncheck down -v
```

Интеграционные тесты применяют миграции Alembic, наполняют зеркало тестовыми данными и проверяют API (`fresh`/`stale`/`202`/`304`, стримы, каталог, расписание, поиск, admin/API-key), очередь (`enqueue`/dedup/claim/retry/dead/recovery), Redis fail-open, worker-цикл и advisory lock scheduler.

## Структура

```
app/
  main.py                 # create_app(), lifespan, middleware
  core/                   # config, db, redis, logging, metrics, errors
  api/                    # deps, responses, schemas, services, routes
  domain/                 # models, repositories, freshness, serializers, refresh, season
  ingestion/              # contracts, adapters, resilience, mirror
  workers/                # queue, registry, handlers, periodic, scheduler, metrics server
alembic/                  # env.py + versions/0001_initial.py
deploy/                   # prometheus.yml, grafana provisioning + dashboard
tests/                    # unit + integration
```

## Ядро зеркала

`app/ingestion/contracts.py` определяет `SourceAdapter.fetch_anime/search/schedule`. `RawResult` содержит данные операции и список снимков HTTP-ответов. Для AniLiberty и Shikimori используются прямые JSON-запросы через `httpx.AsyncClient`. Клиент создаётся в воркере. Синхронный AnilibertyAPI и сессия библиотеки парсеров не нужны.

- Настройки `source_state` задают доступность, RPS, burst и concurrency. Bucket и semaphore локальны процессу. При масштабировании учтите суммарный RPS реплик. HTTP-шаг ограничен 4 с, операция 20 с. До трёх попыток на транспортные ошибки, 429 и 5xx с jitter и Retry-After. После пяти неудач breaker открывается на 60 с, повторно до 120 с. Один воркер получает пробный запрос через условный UPDATE в PostgreSQL.
- `sync_anime` принимает `external_id` или внутренний `anime_id` со связью источника. `remote_search` принимает `query` и `filters`. `sync_schedule`, `sync_updates`, `sync_season`, `sync_catalog`, `backfill` запускает лидер scheduler. Для ручной догрузки используйте `backfill` с `{"page_from": 2, "pages": 1}`. Первичная загрузка постраничная, курсор восстанавливается по завершённым задачам. При глубине очереди от 500 на источник scheduler приостанавливает догрузку.
- На старте запускаются расписание, обновления, сезон, каталог и справочник жанров. Интервалы составляют 10 мин, 12 мин, 12 мин, час и сутки с jitter до 15% в сторону уменьшения. Карточки добираются малыми партиями по свежести. Канал `addiction_jobs` будит нужный воркер после commit, резервный опрос идёт каждые 0,5 с.
- AniLiberty объединяет week и now. Для будущих серий используется ISO-день недели и время публикации либо 12:00 UTC. Сезон фильтруется через `f.seasons` и `f.years`. При наличии озвучки или external_player создаётся один перевод AniLiberty. Краткие ответы сохраняют существующие переводы.
- Shikimori отдаёт расписание через `/api/calendar`. Осень передаётся как `fall_YYYY`. Даты промежуточных эпизодов приблизительные с шагом в неделю. Пустой список переводов имеет собственную freshness. Время обновлений при отсутствии даты у источника соответствует первому наблюдению.
- При успехе снимки JSON с хешами, сущности, freshness и время успеха фиксируются одной транзакцией до `done`. Срок снимков по умолчанию 30 дней в `expires_at`. Автоматическая очистка пока не выполняется. Подписанные URL из сырья не публикуются. В фикстурах ссылки на видео удалены.
- Fresh/stale по источнику для карточки составляют 3 ч / 14 дней, для эпизодов и переводов 6 ч / 7 дней, для расписания, обновлений и сезона 15 мин / 2 ч. При повторных чтениях метаданных процесс хранит до 256 ответов размером до 64 КиБ на оставшийся TTL Redis, максимум 60 с. Потоки и статусы задач исключены.

### Проверка нагрузки

В заполненном проекте замените имя сети, внутренний ID и поисковый запрос на существующие. Сценарий прогревает три ключа и поровну распределяет 100 RPS между поиском, карточкой и расписанием в течение 60 с.

```bash
docker run --rm -i --network addiction_backend -e ANIME_ID=1 -e QUERY=Dark grafana/k6:0.54.0 run -q - < tests/load/mirror.js
```

Сценарий также принимает переменные `BASE_URL` (с завершающим `/api/v2/`), `RPS`, `DURATION` и `P99` в миллисекундах. На Этапе 1 в Kiri на трёх горячих ключах при работающих воркерах за 60 с выполнены 6000 итераций без ошибок. p99 поиска составил 32,27 мс, карточки 9,70 мс, расписания 10,94 мс. Замер без кэша проводился отдельно при 10 RPS. На Этапе 2 с работающими воркерами и OTLP при 100 RPS за 60 с все 6 000 итераций прошли без ошибок и пропусков. p99 поиска составил 42,98 мс, карточки 25,02 мс, расписания 22,59 мс.

## Потоки и источники Этапа 2

Примените `alembic upgrade head` перед обновлением процессов. В Compose это делает сервис migrate. Идентификатор AnimeGO — полный slug релиза (до 512 символов), у Kodik — идентификатор материала. Для поиска в Kodik также можно передать числовой Shikimori ID воркеру. AnimeGO разбирает HTML каталога, расписания и фрагменты плеера. Если для дня нет точного времени, используется 12:00 UTC. Расписание Kodik ограничено первой выборкой онгоингов с next_episode_at.

Kodik запускается с предоставленным токеном. Для файла задайте `ADDICTION_KODIK_FILE` как абсолютный путь на хосте и используйте команду ниже. Файл доступен только worker-kodik для чтения.

```sh
docker compose -f docker-compose.yml -f deploy/kodik-file.yml --profile monitoring up -d --build
```

Можно задать `ADDICTION_KODIK_TOKEN` в окружении. Файл внутри контейнера (`ADDICTION_KODIK_TOKEN_FILE`) имеет приоритет. При наличии `ADDICTION_SECRET_KEY` (ключ Fernet) проверенный токен сохраняется в зашифрованном виде в source_state. При ротации замените содержимое файла или пересоздайте worker-kodik с обновлённым окружением. Воркер проверяет токен при запуске, затем каждые 50–60 минут. Он не выпускает новые токены. На чистой БД без токена остальные источники работают самостоятельно. Токен исключается из снимков, в том числе из ссылок пагинации.

GET потоков выдаёт только действительные ссылки с `Cache-Control: no-store`. Максимальный срок прямой ссылки HLS, MP4 или DASH составляет 15 минут, плеера — 12 часов. Более ранний срок из URL имеет приоритет. Если источник даёт только embed, API возвращает его с 200 и ставит фоновое обновление. После успешной задачи повторный автоматический запуск для тех же параметров отложен на пять минут. При отсутствии ссылок клиент получает 202 и адрес задачи. Для Kodik worker-links ставит дочернюю задачу в очередь worker-kodik. Завершение диспетчеризации не гарантирует появления прямой ссылки. Видеофайлы не скачиваются.

## Ограничение запросов и наблюдаемость

Квота по IP использует Redis DB 1 (`ADDICTION_REDIS_RATELIMIT_URL`) отдельно от кэша DB 0. По умолчанию доступны 120 запросов/с с burst 240. Ответы содержат X-RateLimit-Limit, X-RateLimit-Remaining и X-RateLimit-Reset. При исчерпании квоты возвращается 429 с Retry-After. Учитывайте адрес доверенного прокси при размещении за балансировщиком. При отказе Redis запросы проходят без распределённой квоты. При 128 одновременных запросах на процесс поиск, каталог и admin получают 503. Фоновый поиск пропускается при заполненной очереди источника.

Для локальной проверки трассировки задайте `ADDICTION_OTLP_ENDPOINT=http://otel:4317` и добавьте `--profile tracing` в команду Compose. Коллектор выводит сводку в журнал без долговременного хранения. Контекст переносится через jobs.traceparent. Профиль monitoring включает панели для квот, валидации токена, времени запросов к источникам и задач resolve_stream.

### Проверка при отказе Redis и остановке воркеров

Используйте отдельный тестовый проект. Подготовьте две карточки, которые ещё не читались через API. У первой fresh_until должен быть в прошлом, stale_until в будущем, у второй оба срока в прошлом. Остановите scheduler, воркеры и Redis. Подставьте ID и сеть своего проекта.

```sh
docker run --rm -i --network addiction_backend -e STALE_ID=28 -e EXPIRED_ID=32 grafana/k6:0.54.0 run - < tests/load/chaos.js
```

Сценарий чередует карточки при 100 RPS в течение 30 с. Проверяет статус, заголовки, p99 < 400 мс и отсутствие пропущенных итераций. Для сравнения с работающим Redis повторите на тех же карточках после запуска Redis. Результаты и границы замеров записаны в плане.

## Guardrail-ы

- API не импортирует `anime_parsers_ru`, `aiohttp`, `requests` и не обращается к внешним сайтам.
- `upstream_calls_from_api_total` должен быть `0`.
- API-контейнер подключён только к internal-сети `backend`.
- Видеофайлы не зеркалируются; прямые ссылки отдаются только до `expires_at`.
