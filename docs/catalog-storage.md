# Хранение каталога после миграции 0016

## Обновление

На копии базы оцените длительность миграции и нагрузку на запись. На время обновления остановите API, планировщик и загрузчики. Выполните `alembic upgrade head`, затем запустите процессы на новой версии. Первичное заполнение title_stats читает весь каталог и блокирует запись в связанные таблицы. Старые читатели архива получат NULL из raw_snapshots.payload для перенесённых записей.

Планировщик обрабатывает старые ответы по 100 строк за проход восстановления (по умолчанию раз в минуту). Для 152 тыс. строк это около 25 часов непрерывной работы. На время переноса нужен запас для новых данных и WAL. Обычный VACUUM делает место доступным для повторного использования внутри PostgreSQL. Уменьшение файла на диске сразу после переноса не гарантировано.

Временная остановка планировщика не нарушает чтение смешанного архива. Откат через `alembic downgrade 0015_read_capacity` возвращает содержимое в каждую строку, требует места для распаковки и удаляет признаки происхождения серий. Пропущенные будущие серии откат не создаёт.

## Архив

ORM-атрибут RawSnapshot.payload читает оба варианта. Для прямого SQL используйте выборку ниже. Сопоставление идёт по сохранённому JSONB после обработки источника. Исходный content_hash и дата каждого запроса сохраняются.

```sql
SELECT s.id, s.source, s.fetched_at, coalesce(s.payload, p.body) AS payload
FROM raw_snapshots s LEFT JOIN snapshot_payloads p ON p.digest = s.payload_digest
ORDER BY s.id DESC LIMIT 10;

SELECT count(*) AS events, count(*) FILTER (WHERE payload_digest IS NULL) AS pending,
       count(DISTINCT payload_digest) AS shared_bodies
FROM raw_snapshots;
```

## Доступность

Триггеры после INSERT, UPDATE и DELETE обновляют затронутые тайтлы. Фильтр каталога сравнивает video_until с текущим временем. Для бессрочного embed используется infinity. У каждого эпизода учитывается максимальный срок среди его вариантов. Доступность по срокам проверяется без обращения к плееру. Время жизни кэша страниц с фильтром ограничено двумя секундами и ближайшим окончанием доступности тайтла.

```sql
SELECT anime_id, has_video, video_until, available_episodes, released, translations
FROM title_availability WHERE anime_id = 42;
```

released считает строки с is_released, включая расчётные. translations считает записи источников, включая одноимённые переводы от разных поставщиков. Для тайтлов без связанных данных отсутствие строки эквивалентно нулевым показателям. После массового TRUNCATE отдельных дочерних таблиц требуется пересборка статистики, поскольку триггеры обслуживают обычные изменения строк.

## Проверка серий

is_synthetic равен true для серий по счётчику или расписанию и false при наличии записи от источника. У старых строк без подтверждения остаётся NULL. Появление подтверждения для той же тройки тайтл, сезон, номер сохраняет ID. Одно лишь количество будущих серий хранится в anime.episodes_total. Расхождения между сезонами требуют проверки соответствия внешних ID.

```sql
SELECT a.id, a.episodes_total, count(*) AS stored, count(DISTINCT e.season) AS seasons,
       count(*) FILTER (WHERE e.is_synthetic) AS estimated,
       count(*) FILTER (WHERE e.is_synthetic IS NULL) AS unknown_origin
FROM anime a JOIN episodes e ON e.anime_id = a.id
WHERE a.episodes_total > 0
GROUP BY a.id HAVING count(*) > a.episodes_total
ORDER BY count(*) - a.episodes_total DESC LIMIT 100;
```
