# Addiction · эксплуатация в Kiri

Apex использует native gRPC по адресу `gateway:50051`. [Контракт, настройка секретов и порядок обновления](../docs/grpc.md). Прикладные HTTP-маршруты ниже доступны только в режиме совместимости `ADDICTION_REST_ENABLED=true`.

Команды выполняются в PowerShell из корня. В локальном .env переменная ADDICTION_KODIK_FILE указывает на файл секрета вне репозитория. Основной Compose автоматически подключает его к worker-kodik при каждом пересоздании. Без токена оставьте переменную пустой.

```powershell
$stack = @('-f','docker-compose.yml','-f','deploy/local.yml','--profile','monitoring','--profile','rollout','--profile','ops')
docker --context kiri compose @stack build
docker --context kiri compose @stack up --no-build -d --wait
docker --context kiri compose @stack ps
```

Локальные порты привязаны к 127.0.0.1. [Обзор](http://127.0.0.1:9090/graph) ведёт в Grafana, [запросы](http://127.0.0.1:9091/graph) открывают штатный Prometheus. На уже открытой странице старого Prometheus обновите вкладку. Просмотр Grafana доступен без пароля на этом компьютере. [Цели](http://127.0.0.1:9090/targets) должны быть up. Список рядов внизу обзора подхватывает новые метрики приложения автоматически. Пустые панели сразу после запуска допустимы до появления событий или двух измерений. Для остановки без потери данных используйте `docker compose @stack stop`. Флаг down -v удаляет и резервные копии.

## Переключение API

Nginx на 127.0.0.1:8080 принимает /api/v2, /healthz, /docs и /openapi.json, закрывает admin и /metrics. Сервисы API доступны только внутри backend. Прокси перезаписывает X-Forwarded-For. Не публикуйте порты самих реплик. Перед публичным развёртыванием настройте TLS, сетевой доступ, собственные пароли БД и Grafana, API-ключи и внешнюю доставку уведомлений. По умолчанию пять стабильных реплик и canary используют один локальный образ для проверки маршрутизации. Чтобы проверить новый релиз, укажите отдельный неизменяемый тег ADDICTION_CANARY_IMAGE и выполните `docker compose @stack up -d --no-deps --wait canary`. Изменения БД должны поддерживать обе версии.

Файл deploy/nginx/traffic.conf направляет 5% запросов в candidate. Для отката удалите строку `5% candidate;`, оставив `* stable;`. Для продвижения меняйте долю постепенно, затем соберите и обновите стабильные реплики по одной. Для каждого изменения проверьте конфигурацию и перечитайте её без остановки прокси.

```powershell
docker compose @stack exec gateway nginx -t -c /etc/nginx/addiction/nginx.conf
if ($LASTEXITCODE -eq 0) { docker compose @stack exec gateway nginx -c /etc/nginx/addiction/nginx.conf -s reload }
curl.exe -sS -D - -o NUL http://127.0.0.1:8080/api/v2/schedule
```

Проверяйте X-Deployment, 5xx, p99, долю 202, очередь, guardrail и логи. При 5xx выше 0,1%, ухудшении p99 или ненулевом guardrail верните весь трафик в stable. При росте очереди проверьте состояние источников, успешные синхронизации и 429. При недоступности Redis проверьте задержку PostgreSQL и восстановите Redis. Для подробных HTTP-логов задайте ADDICTION_API_LOG_LEVEL=INFO и пересоздайте API. По умолчанию API пишет предупреждения и ошибки, метрики учитывают все запросы.

## Резервирование и восстановление

Сервис backup при запуске и затем раз в сутки выполняет pg_dump -Fc, проверяет каталог архива и публикует готовый файл в /backups. При ошибке повторяет попытку через пять минут. Healthcheck требует копию моложе 26 часов. Файлы старше семи суток удаляются после успешной записи. Том локальный. При потере диска он не обеспечивает восстановление. Регулярно экспортируйте проверенные копии в защищённое внешнее хранилище. Секреты и ключ Fernet храните отдельно.

```powershell
docker compose @stack exec backup sh /backup.sh once
docker compose @stack exec backup ls -lt /backups
$dump = Read-Host 'Имя готового файла addiction-*.dump'
docker compose @stack exec backup createdb addiction_restore_check
if ($LASTEXITCODE -ne 0) { throw 'Выберите свободное имя БД' }
docker compose @stack exec backup pg_restore --single-transaction --no-owner --no-acl -d addiction_restore_check "/backups/$dump"
if ($LASTEXITCODE -ne 0) { throw 'Восстановление не завершено' }
docker compose @stack exec backup psql -d addiction_restore_check -c 'select version_num,(select count(*) from anime),(select count(*) from raw_snapshots) from alembic_version'
```

Проверьте таблицы и дату данных. После проверки удалите только временную БД командой `docker compose @stack exec backup dropdb addiction_restore_check`. При аварии остановите API, планировщик, backup и воркеры, восстановите копию в новую БД и переключите ADDICTION_DATABASE_URL и PGDATABASE сервиса backup на неё. Смените ADDICTION_CACHE_PREFIX для исключения старых ключей, примените миграции, перезапустите стек и проверьте /readyz внутри API и метрики. Исходную БД сохраняйте до проверки восстановления.

## Нагрузка

Используйте отдельный стенд. В deploy/load.yml квота временно повышена для одного генератора. Обычная квота составляет 120 RPS на IP. Сначала убедитесь, что все три маршрута отдают 200. Подставьте актуальные ключи.

```powershell
$replicas = @('api','api-b','api-c','api-d','api-e','canary')
docker compose @stack -f deploy/load.yml up -d --no-deps --wait @replicas
try {
  foreach ($rate in 500,1000) {
    Get-Content -Raw tests/load/mirror.js | docker run --rm -i --network addiction_backend -e BASE_URL=http://gateway:8080/api/v2/ -e ANIME_ID=18 -e QUERY=Hunter -e VUS=160 -e RPS=$rate -e DURATION=30s grafana/k6:0.54.0 run -q -
    if ($LASTEXITCODE -ne 0) { Write-Warning "Нарушены пороги k6 на $rate RPS" }
  }
} finally { docker compose @stack up -d --no-deps --wait @replicas }
```

Для часового прогона используйте 100 RPS, DURATION=1h и штатные квоты. Проверяйте число пропущенных итераций, p99 каждого маршрута и долю ошибок. Серии коротких тестов не заменяют длительный прогон.

Проверка уже запущенного часового теста и получение отчёта после завершения:

```powershell
docker inspect addiction-soak --format "{{.State.Status}} {{.State.ExitCode}}"
docker logs --tail 40 addiction-soak
docker cp addiction-soak:/tmp/summary.json ./soak-summary.json
```

Отчёт формируется при завершении. Код 0 имеет смысл только для статуса exited. При неудаче сохраните отчёт и проверьте dropped_iterations, HTTP-ошибки, p99 маршрутов и графики квот. Падение Redis переводит ограничитель в fail-open.
