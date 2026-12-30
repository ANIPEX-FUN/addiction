# Локальный мониторинг Apex и Addiction

Откройте [общий обзор](http://127.0.0.1:3000/d/unified-overview) или [цели Prometheus](http://127.0.0.1:9091/targets).
Grafana читает файлы из grafana/dashboards каждые 30 секунд. Прежний dashboard доступен по /d/addiction-overview.
Для изменения панелей отредактируйте deploy/grafana/unified.mjs и выполните из корня Addiction

```powershell
node deploy/grafana/unified.mjs
docker compose -f docker-compose.yml -f deploy/local.yml -f deploy/kodik-file.yml --profile monitoring up -d --no-deps addiction-metrics prometheus grafana monitor
docker exec addiction-prometheus-1 promtool check config /etc/prometheus/prometheus.yml
if ($LASTEXITCODE -eq 0) { docker kill --signal HUP addiction-prometheus-1 }
```

Сначала запустите локальные приложения с именами проектов addiction и apex-api.
В Apex сборщик apex-metrics использует образ apex-local-api. Он подключён к сети addiction_edge и к своей сети.
Для полного набора целей нужен профиль gpu у Apex и четыре реплики worker-links у Addiction.
Если меняете число реплик, исправьте список в prometheus.yml. У worker-enrichment нет endpoint на 9101.
При отключении Apex его цели остаются в Prometheus и вызывают MirrorTargetDown через две минуты.

Сбор выполняется раз в 10 секунд. Правила из alerts.yml проверяются раз в 15 секунд.
Оповещения отображаются в Grafana и Prometheus. Внешняя доставка не настроена.
HTTP-метрики Apex исключают /health и локальные проверки корня от Node.
Время HTTP измеряется до завершения ответа, поэтому длительные потоки влияют на перцентили.
Когда нет запросов, перцентили не определены. Число строк таблиц приблизительное по pg_stat_user_tables.
Данные Kiri отражают Linux VM и файловую систему контейнера. Сеть и дисковый ввод-вывод показаны для пяти Node-сервисов Apex.
Метрики Redis и PostgreSQL обоих проектов содержат только статистику. Порты сборщиков не публикуются на хосте.
Сохраняйте локальную привязку портов Grafana и Prometheus, в локальной Grafana включён анонимный просмотр.

## Агрегаты

Дашборды «Аудитория», «Каталог» и «Источники и задачи» используют снимки PostgreSQL.
Сборщики читают данные в фоне раз в минуту и при сбое оставляют последний успешный снимок.
Возраст снимка виден в обзоре. AggregateSnapshotStale отслеживает задержку свыше трёх минут и отсутствие данных.
Просмотры учитывают только участников с положительным временем в member_minutes.
Граница дня совпадает с current_date в PostgreSQL (UTC). Последнее посещение берётся из member_cards.seen.
Состояния задач подсчитываются по текущим строкам jobs. Показатели за час фильтруют updated_at, а не журнал переходов.
Количество видеоисточников означает число записей video_sources, без проверки воспроизведения.
