![Anipex](docs/banner.jpg)

# Addiction v2

**Addiction — самостоятельный сервис для работы с каталогом аниме.** Через единый API можно найти тайтл, получить карточку, узнать расписание выхода серий и выбрать озвучку или субтитры.

[Быстрый старт](#быстрый-старт) · [Эндпоинты](#эндпоинты) · [Настройка](#переменные-окружения) · [Архитектура](architecture.md) · [Эксплуатация](deploy/RUNBOOK.md)

## Снимок Grafana

[![100 запросов в секунду, задержка p99 4,97 мс, 0 ответов 5xx за 5 минут, 3 задачи в очереди](docs/metrics.svg)](docs/grafana.png)

<details>
<summary>Показать графики запросов, задержек и фоновых задач</summary>

![Панель Grafana с динамикой ответов API, обращений к источникам и обработки очереди](docs/grafana.png)

[Конфигурация панели](deploy/grafana/dashboards/addiction-overview.json) · [Методика нагрузочного теста](#проверка-нагрузки)

</details>

## Возможности API

| Задача | Что возвращает сервис |
| --- | --- |
| Найти аниме | Результаты поиска, каталог с фильтрами и случайные тайтлы |
| Изучить тайтл | Карточку, список эпизодов и доступные переводы |
| Следить за релизами | Расписание, сезонные подборки и последние обновления |
| Открыть эпизод | Доступные потоки и срок действия прямых ссылок |

FastAPI читает данные из PostgreSQL и Redis. Воркеры обновляют каталог в фоне. Если данных ещё нет, API возвращает `202 Accepted` и ссылку на задачу в заголовке `Location`.

## Локальная эксплуатация

В [инструкции по эксплуатации](deploy/RUNBOOK.md) описаны запуск полного стека, резервные копии, проверка восстановления и откат canary. Параметры окружения используют префикс `ADDICTION_`. Приложение и Compose находятся в корне репозитория.

- [Сводный экран](http://127.0.0.1:9090/graph) открывает Grafana с автообновлением раз в 10 с. [Список целей](http://127.0.0.1:9090/targets) и [PromQL](http://127.0.0.1:9091/graph) доступны отдельно.
- [API v2](http://127.0.0.1:8080/api/v2) · [Swagger UI](http://127.0.0.1:8080/docs) · [OpenAPI](http://127.0.0.1:8080/openapi.json). Публикация на loopback включается через deploy/local.yml.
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
| POST | `/api/v2/anime/batch` | До 100 внутренних ID, тело `{"ids":[398,399]}` |
| GET | `/api/v2/anime/{id}/related` | Прямые связи и их тип |
| GET | `/api/v2/anime/{id}/franchise` | Тайтлы и граф связей |
| GET | `/api/v2/anime/{id}/watch-order` | Расчётный порядок просмотра |
| GET | `/api/v2/anime/{id}/characters?page=1` | Персонажи и японские сэйю |
| GET | `/api/v2/anime/{id}/staff` | Команда и роли |
| GET | `/api/v2/anime/{id}/screenshots` | Кадры |
| GET | `/api/v2/anime/{id}/trailers` | Проморолики |
| GET | `/api/v2/anime/{id}/statistics` | Распределение оценок и рейтинги источников |
| GET | `/api/v2/anime/{id}/similar` | Похожие тайтлы |
| GET | `/api/v2/translations?q=&limit=&offset=` | Озвучки и субтитры по названию, типу и источнику, число тайтлов |
| GET | `/api/v2/anime/{id}/episodes?season=` | Эпизоды |
| GET | `/api/v2/anime/{id}/translations` | Переводы |
| GET | `/api/v2/anime/{id}/episodes/{number}/players?season=1` | Плееры серии с озвучками и субтитрами |
| GET | `/api/v2/anime/{id}/episodes/{number}/streams?season=&provider=&translation_id=&source=&quality=` | Embed + прямые потоки |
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


### Рейтинг AniPex

Поле `score` используется для сортировки и фильтрации каталога. Сумма произведений оценок площадок на число их голосов делится на общее число голосов. Округление до сотых выполняется в конце. Например, 9 при 100 голосах и 7 при 300 дают 7,50.

Карточки и раздел `statistics` возвращают `scores_by_source` и `votes_by_source`. Число голосов берётся из распределения Shikimori, AniList (`stats.scoreDistribution`), Jikan (`scored_by`), AniLiberty (`rating.votes`) и Kodik (`kinopoisk_votes`). Один зритель может голосовать на нескольких площадках.

Учитываются оценки с положительным числом голосов. Если таких нет, берётся простое среднее оценок с неизвестным числом голосов. Явный ноль голосов исключает площадку. Без подходящих оценок результат равен `null`. Миграция `0007_anipex_score` пересчитывает доступные данные, сохраняя старую оценку, если пересчёт невозможен. Недостающие счётчики поступают при следующих обновлениях источников.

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

Интеграционные тесты применяют миграции Alembic, наполняют базу тестовыми данными и проверяют API (`fresh`/`stale`/`202`/`304`, стримы, каталог, расписание, поиск, admin/API-key), очередь (`enqueue`/dedup/claim/retry/dead/recovery), Redis fail-open, worker-цикл и advisory lock scheduler.

## Структура

```
app/
  main.py                 # create_app(), lifespan, middleware
  core/                   # config, db, redis, logging, metrics, errors
  api/                    # deps, responses, schemas, services, routes
  domain/                 # models, repositories, freshness, serializers, refresh, season
  ingestion/              # адаптеры, обработка ошибок и запись данных
  workers/                # queue, registry, handlers, periodic, scheduler, metrics server
alembic/                  # env.py + versions/0001_initial.py
deploy/                   # prometheus.yml, grafana provisioning + dashboard
tests/                    # unit + integration
```

## Хранение и обновление данных

`app/ingestion/contracts.py` определяет `SourceAdapter.fetch_anime/search/schedule`. `RawResult` содержит данные операции и список снимков HTTP-ответов. Для AniLiberty и Shikimori используются прямые JSON-запросы через `httpx.AsyncClient`. Клиент создаётся в воркере. Синхронный AnilibertyAPI и сессия библиотеки парсеров не нужны.

- Настройки `source_state` задают доступность, RPS, burst и concurrency. Bucket и semaphore локальны процессу. При масштабировании учтите суммарный RPS реплик. HTTP-шаг ограничен 4 с, операция 20 с. До трёх попыток на транспортные ошибки, 429 и 5xx с jitter и Retry-After. После пяти неудач breaker открывается на 60 с, повторно до 120 с. Один воркер получает пробный запрос через условный UPDATE в PostgreSQL.
- `sync_anime` принимает `external_id` или внутренний `anime_id` со связью источника. `remote_search` принимает `query` и `filters`. `sync_schedule`, `sync_updates`, `sync_season`, `sync_catalog`, `backfill` запускает лидер scheduler. Для ручной догрузки используйте `backfill` с `{"page_from": 2, "pages": 1}`. Первичная загрузка постраничная, курсор восстанавливается по завершённым задачам. При глубине очереди от 500 на источник scheduler приостанавливает догрузку.
- На старте запускаются расписание, обновления, сезон, каталог и справочник жанров. Интервалы составляют 10 мин, 12 мин, 12 мин, час и сутки с jitter до 15% в сторону уменьшения. Карточки добираются малыми партиями по свежести. Канал `addiction_jobs` будит нужный воркер после commit, резервный опрос идёт каждые 0,5 с.
- AniLiberty объединяет week и now. Для будущих серий используется ISO-день недели и время публикации либо 12:00 UTC. Сезон фильтруется через `f.seasons` и `f.years`. При наличии озвучки или external_player создаётся один перевод AniLiberty. Краткие ответы сохраняют существующие переводы.
- Shikimori отдаёт расписание через `/api/calendar`. Осень передаётся как `fall_YYYY`. Даты промежуточных эпизодов приблизительные с шагом в неделю. Пустой список переводов имеет собственную freshness. Время обновлений при отсутствии даты у источника соответствует первому наблюдению.
- При успехе снимки JSON с хешами, сущности, freshness и время успеха фиксируются одной транзакцией до `done`. Срок снимков по умолчанию 30 дней в `expires_at`. Автоматическая очистка пока не выполняется. Подписанные URL из сырья не публикуются. В фикстурах ссылки на видео удалены.
- Для расписания, обновлений и сезона сроки составляют 15 мин / 2 ч. При повторных чтениях метаданных процесс хранит до 256 ответов размером до 64 КиБ на оставшийся TTL Redis, максимум 60 с. Потоки и статусы задач исключены.

### Обновление карточек, серий и переводов

Интервалы отсчитываются от последней успешной загрузки каждого источника. Чтение не продлевает свежесть. Планировщик один раз догружает детали из каталога, затем периодически проверяет только активные и недавние релизы. Реальное время зависит от очереди и доступности источника.

| Категория | Интервал | Когда обновляем |
|---|---:|---|
| Онгоинг | 25 минут | По расписанию и при обращении |
| Анонс | 6 часов | По расписанию и при обращении |
| Завершён за последние 90 дней | 24 часа | По расписанию и при обращении |
| Архив, открывали в 3 разных дня из 7 | 24 часа | Только при обращении |
| Остальной архив | 7 дней | Только при обращении |

Приоритет имеет статус. Дата завершения берётся из released_on Shikimori. При её отсутствии сравниваем год выпуска с годом даты 90 дней назад. Если неизвестны и статус, и дата, применяется архивный режим. Для архива Redis хранит максимум одну отметку в день UTC на тайтл, без IP и идентификаторов людей. Учитываются обращения к деталям при чтении из PostgreSQL, попадания в готовый кэш могут не учитываться. При недоступности Redis действует недельный интервал.

Архивные данные остаются доступны как 200 stale даже через несколько лет (stale_until = null). Задания создаются для просроченных источников, в meta возвращается ID первой поставленной задачи. Для активных тайтлов сохраняется предельный срок выдачи карточек 14 дней, эпизодов и переводов 7 дней. При отсутствии данных действует 202. Срок действия ссылок на видео независим.




## Ограничения сервиса

- API не импортирует `anime_parsers_ru`, `aiohttp`, `requests` и не обращается к внешним сайтам.
- `upstream_calls_from_api_total` должен быть `0`.
- API-контейнер подключён только к internal-сети `backend`.
- Сервис не хранит видеофайлы. Прямые ссылки отдаются только до `expires_at`.


## Выбор плеера Alloha

GET /api/v2/anime/69/players/alloha?season=1&episode=1 возвращает selection, варианты items с URL iframe, ID перевода Alloha и сроком действия, а также available_episodes по сезонам. Список охватывает только действующие ссылки в локальной базе. Для выбора передайте translation из items. Внутренний translation_id из streams имеет другое значение.

POST /api/v2/anime/69/players/alloha/events?season=1&episode=1 принимает JSON события плеера. Примеры тел запросов

- {"event":"sp_season","season":2} выбирает сезон, первую серию и все переводы.
- {"event":"sp_episode","episode":2} меняет серию и сохраняет переданный перевод.
- {"event":"sp_translation","translation":66} выбирает перевод для текущей серии.

Клиент передаёт текущее состояние через параметры запроса. Сервер не хранит сеанс просмотра. Проверяйте origin и source сообщения iframe перед отправкой события. API не внедряет скрипты на страницы других сайтов.

При отсутствии ссылок ответ 202 содержит Location задачи. После завершения повторите запрос. После недавнего завершённого поиска без совпадения возвращается 404, при неудачной задаче 503. Обычный запрос streams?source=alloha также находит Alloha через AnimeGO. ADDICTION_ALLOHA_TOKEN включает прямой поиск. В Compose ADDICTION_EXTRA_PLAYERS=true включает DreamCast, Anixart и настроенный прямой Alloha. Если флаг выключен, ссылки AnimeGO остаются доступными.
