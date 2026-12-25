FROM composer:2@sha256:e9b7acaf51666397cca0df2e570b7e1bf01a3bb8154737244025b6e215baaa0e
WORKDIR /app
COPY composer.json composer.lock ./
RUN composer install --no-dev --no-interaction --no-scripts --no-plugins --prefer-dist --no-progress --optimize-autoloader
COPY router.php .
USER 1000:1000
ENTRYPOINT ["php","-d","display_errors=0","-d","default_socket_timeout=5","-S","0.0.0.0:8080","router.php"]
