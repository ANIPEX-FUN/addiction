![Anipex](docs/banner.jpg)

# Addiction v2

API для каталога аниме. Можно найти тайтл, узнать, когда выйдет следующая серия, и выбрать плеер с нужной озвучкой или субтитрами.

[Быстрый старт](#быстрый-старт) · [Эндпоинты](#эндпоинты) · [Настройки](.env.example) · [Архитектура](architecture.md) · [Эксплуатация](deploy/RUNBOOK.md)

## Быстрый старт

В корне проекта запустите Docker Compose с профилем `rollout`. Он включает шлюз, через который API доступен на порту `8080`.

```sh
docker compose -f docker-compose.yml -f deploy/local.yml --profile rollout up -d --build --wait
```

Откройте [Swagger UI](http://127.0.0.1:8080/docs) или запросите [расписание релизов](http://127.0.0.1:8080/api/v2/schedule).

> **При первом запуске** каталог может быть пустым. Если API вернул `202 Accepted`, воркеры ещё загружают данные. Повторите запрос через число секунд из заголовка `Retry-After`. Статус задачи можно проверить по адресу из `Location`.

## Эндпоинты

В таблицах указаны полные пути. `{anime_id}` — внутренний ID тайтла, `{number}` — номер серии. Параметры и тела запросов можно посмотреть в [Swagger UI](http://127.0.0.1:8080/docs).

Если задан `ADDICTION_API_KEY`, передавайте его в заголовке `X-API-Key`.

### Каталог и расписание

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/api/v2` | Версия API и ссылки на основные разделы |
| GET | `/api/v2/search` | Поиск по названию, например `?q=Frieren` |
| GET | `/api/v2/catalog` | Каталог с фильтрами и сортировкой |
| GET | `/api/v2/catalog/filters` | Доступные значения фильтров |
| GET | `/api/v2/catalog/random` | Случайная подборка |
| GET | `/api/v2/schedule` | Расписание выхода серий |
| GET | `/api/v2/updates` | Последние обновления |
| GET | `/api/v2/season/current` | Аниме текущего сезона |
| GET | `/api/v2/translations` | Поиск по справочнику озвучек и субтитров |

### Карточка и связи

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/api/v2/anime/{anime_ref}` | Карточка по ID или слагу |
| GET | `/api/v2/anime/by-external/{source}/{external_id}` | Карточка по ID во внешнем каталоге |
| POST | `/api/v2/anime/batch` | Несколько карточек по списку ID |
| GET | `/api/v2/anime/{anime_id}/related` | Связанные тайтлы и типы связей |
| GET | `/api/v2/anime/{anime_id}/franchise` | Все части франшизы и связи между ними |
| GET | `/api/v2/anime/{anime_id}/watch-order` | Рекомендуемый порядок просмотра |
| GET | `/api/v2/anime/{anime_id}/similar` | Похожие тайтлы |
| GET | `/api/v2/anime/{anime_id}/characters` | Персонажи и сэйю |
| GET | `/api/v2/anime/{anime_id}/staff` | Команда проекта и роли |
| GET | `/api/v2/anime/{anime_id}/screenshots` | Кадры из аниме |
| GET | `/api/v2/anime/{anime_id}/trailers` | Трейлеры |
| GET | `/api/v2/anime/{anime_id}/statistics` | Оценки и рейтинги |

### Серии и плееры

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/api/v2/anime/{anime_id}/episodes` | Список серий, например `?season=1` |
| GET | `/api/v2/anime/{anime_id}/translations` | Озвучки и субтитры тайтла |
| GET | `/api/v2/anime/{anime_id}/episodes/{number}/players` | Плееры, переводы, форматы и качество |
| GET | `/api/v2/anime/{anime_id}/episodes/{number}/streams` | Ссылки на серию, например `?format=auto` |
| POST | `/api/v2/streams/resolve` | Запустить поиск ссылок на серию |
| GET | `/api/v2/anime/{anime_id}/players/alloha` | Варианты плеера Alloha и доступные серии |
| POST | `/api/v2/anime/{anime_id}/players/alloha/events` | Обработать смену сезона, серии или перевода |

### Фоновые задачи и источники

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/api/v2/jobs/{job_id}` | Статус фоновой задачи |
| GET | `/api/v2/sources` | Состояние источников |
| POST | `/api/v2/admin/refresh` | Запустить обновление данных вручную |

### Сервис и документация

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/` | Название, версия и служебные ссылки |
| GET | `/healthz` | Проверка работы приложения |
| GET | `/readyz` | Готовность принимать запросы |
| GET | `/metrics` | Метрики Prometheus |
| GET | `/docs` | Интерактивная документация Swagger UI |
| GET | `/docs/oauth2-redirect` | Возврат в Swagger UI после авторизации OAuth2 |
| GET | `/redoc` | Документация ReDoc |
| GET | `/openapi.json` | Схема OpenAPI |

Через локальный шлюз на порту `8080` доступны публичные маршруты API, `/healthz`, `/docs`, `/docs/oauth2-redirect` и `/openapi.json`. Остальные служебные пути и `/api/v2/admin/refresh` доступны напрямую в контейнере API. Для ручного обновления нужен `X-Admin-Key`.

## Как выбрать озвучку и формат

В ответе `players` найдите плеер и нужную озвучку в списке `translations`. У каждого перевода есть `id`, доступные форматы (`modes`) и варианты качества (`qualities`).

Передайте `id` перевода в параметре `translation_id`. В этом примере запрашиваем первую серию у Kodik с переводом № 42.

```http
GET /api/v2/anime/{id}/episodes/1/streams?provider=kodik&translation_id=42&format=auto
```

- `format=auto` выбирает первый доступный формат в порядке **HLS → DASH → MP4 → embed** и сохраняет все варианты качества.
- `format=hls` вернёт только HLS. Если поиск завершился и HLS недоступен, API ответит `404 format_unavailable`.
- Без `format` вы получите все доступные варианты.

Сервис не хранит видео. Прямые ссылки действуют до `expires_at`.

<details>
<summary>Мониторинг в Grafana</summary>

Добавьте `--profile monitoring` перед `up` в команде запуска и откройте [Grafana](http://127.0.0.1:9090/graph).

[![Запросы, время ответа и очередь фоновых задач](docs/grafana.png)](docs/grafana.png)

</details>
