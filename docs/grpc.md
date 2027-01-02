# Native gRPC между Apex и Addiction

Контракт хранится в [api.proto](../proto/addiction/v1/api.proto). Пакет называется `addiction.v1`. Сервисы API, media, catalog-sync и серверная часть web в Apex используют общий Node.js-клиент. Браузер обращается к Apex. Адрес gRPC внутри Docker — `gateway:50051`. Порт не публикуется на хост.

## Настройка

1. Для новой установки создайте случайный секрет командой `python -c "import secrets; print(secrets.token_hex(32))"`. Задайте одинаковое значение `ANIPEX_RPC_SECRET` в локальных файлах окружения Addiction и apex-api. Не отправляйте их в Git. В продакшене передайте секрет через систему управления секретами.
2. Запустите Addiction с профилем `rollout`. Nginx распределяет RPC между stable и canary по правилам [traffic.conf](../deploy/nginx/traffic.conf). На всех репликах должен быть совместимый контракт. Автоповторы на шлюзе отключены.
3. Соберите Apex из корня apex-api. Сервисы получают `ADDICTION_GRPC_TARGET=gateway:50051` и ключ через Compose. Убедитесь, что обе группы контейнеров подключены к сети `addiction_edge`.
4. Для запуска вне Compose задайте серверу `ADDICTION_GRPC_BIND` и `ADDICTION_GRPC_API_KEY`, клиенту — `ADDICTION_GRPC_TARGET` и тот же ключ. Клиент отправляет `x-api-key` в metadata. HTTP для медиа продолжает использовать отдельный ключ.

В Compose между контейнерами используется HTTP/2 без TLS. Такой канал предназначен для доверенной сети одного хоста. Для прямого подключения между хостами задайте путь к сертификату и ключу сервера через `ADDICTION_GRPC_TLS_CERT` и `ADDICTION_GRPC_TLS_KEY`. Для mTLS добавьте `ADDICTION_GRPC_CLIENT_CA`. В Node.js задайте `ADDICTION_GRPC_CA`, `ADDICTION_GRPC_CERT` и `ADDICTION_GRPC_KEY`. Подключайтесь непосредственно к TLS listener или настройте TLS на прокси отдельно. Штатный gateway использует h2c.

Reflection и AdminService по умолчанию выключены. Для администрирования на закрытой реплике нужны `ADDICTION_GRPC_ADMIN=true`, `ADDICTION_ADMIN_API_KEY` и metadata `x-admin-key` вместе с обычным ключом. Шлюз блокирует AdminService и PosterService. Постеры и превью запрашиваются API по отдельному каналу `poster-service:50052`, доступному внутри Docker. Снаружи файлы, логотипы и изображения по-прежнему выдаются по HTTP. TimingService обращается к кеширующему прокси AniSkip на gateway.

## Обновление работающей установки

Перед переключением сохраните теги предыдущих образов и проверьте состояние очередей. Если база ещё на ревизии 0015 или ниже, сначала выполните [миграцию каталога 0016](catalog-storage.md). Команды ниже переключают транспорт и предполагают, что схема БД уже обновлена. Выполняйте их в PowerShell в соответствующих каталогах. Сохраните все используемые на вашей площадке файлы Compose и профили.

В Addiction сначала оставьте доступными оба транспорта. Сервис постеров и реплики API нужно обновлять согласованно. Старый клиент постеров использует HTTP.

```powershell
$stack = @('-f','docker-compose.yml','-f','deploy/local.yml','--profile','rollout')
$env:ADDICTION_REST_ENABLED='true'
docker compose @stack build api poster-service
docker compose @stack up -d --wait --no-deps poster-service api api-b api-c api-d api-e canary
docker compose @stack exec gateway nginx -t -c /etc/nginx/addiction/nginx.conf
docker compose @stack exec gateway nginx -s reload -c /etc/nginx/addiction/nginx.conf
```

В apex-api соберите оба образа, переключите потребителей и проверьте каталог, поиск, карточку, эпизоды и фоновую синхронизацию.

```powershell
docker compose build api web
docker compose up -d --no-deps --wait api media catalog-sync web
docker compose logs --tail=30 catalog-sync
```

Убедитесь, что запросы к старым прикладным маршрутам прекратились. Проверьте `addiction_grpc_calls_total` по кодам и `addiction_grpc_seconds_bucket` по методам, задержки PostgreSQL и размер очереди. После проверки в Addiction отключите REST. Обновляйте по одной реплике.

```powershell
$env:ADDICTION_REST_ENABLED='false'
foreach ($service in 'canary','api-b','api-c','api-d','api-e','api') {
    docker compose @stack up -d --no-deps --wait $service
    if ($LASTEXITCODE) { throw "Failed to update $service" }
}
```

Для отката сначала верните REST в Addiction через `ADDICTION_REST_ENABLED=true` и пересоздайте API. Затем установите пустое значение `ADDICTION_GRPC_TARGET=` в окружении Compose apex-api и пересоздайте четыре потребителя. Ошибка отдельного RPC никогда не вызывает скрытый повтор по HTTP. Если откатываете образы Addiction, верните также соответствующий образ poster-service и конфигурацию Nginx.

## Контракт и диагностика

- Для обычных запросов проверьте `WhichOneof("result")`. Вариант `data` содержит ответ с `meta`, вариант `pending` — идентификатор уже зафиксированной задачи и задержку повтора. Отдельные разделы в GetSections могут иметь собственный статус.
- GetJob возвращает снимок. WatchJob передаёт изменения до done, failed, dead или завершения пятиминутного окна. Один клиентский deadline должен ограничивать всю операцию.
- Некорректные параметры дают INVALID_ARGUMENT, переполнение квоты — RESOURCE_EXHAUSTED, отказ зависимости — UNAVAILABLE. Проверяйте trailers `error-code` и `retry-after`, если они присутствуют. Записи нельзя повторять без проверки результата предыдущего вызова.
- gRPC Health Check проверяет PostgreSQL. Redis допускает деградацию. HTTP `/healthz`, `/readyz` и `/metrics` остаются на репликах. Отсутствие readiness не отключает liveness.
- Не переиспользуйте номера удалённых полей. Регенерация Python выполняется через `python tools/generate_grpc.py` после установки dev-зависимостей. Для проверки совместимости выполните `buf lint` и `buf breaking --against <предыдущий-снимок>` с предыдущим релизом контракта. Обновите копию в Apex через `python tools/sync_apex.py <путь-к-apex>`.
- Тесты integration очищают БД и Redis. Используйте только отдельные `ADDICTION_TEST_DATABASE_URL` и `ADDICTION_TEST_REDIS_URL`. Для короткого замера на стенде с заполненным каталогом запустите из сети Docker `python tests/load/grpc_smoke.py --target gateway:50051 --queries 100 --clients 4`. Для проверки реальной ёмкости повторите профиль боевой нагрузки на полном каталоге.
