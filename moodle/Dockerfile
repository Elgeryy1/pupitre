# Moodle LTS de su fuente oficial, comprobado con su suma, y encima los plugins de Pupitre. El núcleo no se toca.
FROM php:8.4.29-apache-trixie@sha256:1811802e779f3f1926156ff8d1b299437cc161cd8272c2db0144bb79273fcff9 AS base
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends libfreetype6 libicu76 libjpeg62-turbo libpng16-16t64 libpq5 libwebp7 libxml2 libzip5 \
      $PHPIZE_DEPS libfreetype-dev libicu-dev libjpeg62-turbo-dev libpng-dev libpq-dev libwebp-dev libxml2-dev libzip-dev; \
    docker-php-ext-configure gd --with-freetype --with-jpeg --with-webp; \
    docker-php-ext-install -j"$(nproc)" exif gd intl pgsql soap zip; \
    php -m | grep -qi opcache || docker-php-ext-install opcache; \
    apt-get purge -y --auto-remove -o APT::AutoRemove::RecommendsImportant=false $PHPIZE_DEPS \
      libfreetype-dev libicu-dev libjpeg62-turbo-dev libpng-dev libpq-dev libwebp-dev libxml2-dev libzip-dev; \
    rm -rf /var/lib/apt/lists/*; \
    install -d -o www-data -g www-data -m 0750 /var/moodledata
COPY contenedor/php.ini /usr/local/etc/php/conf.d/pupitre.ini
COPY contenedor/apache.conf /etc/apache2/sites-available/000-default.conf
RUN a2enmod -q rewrite; sed -i 's/^Listen 80$/Listen 8080/' /etc/apache2/ports.conf; cp /usr/local/etc/php/php.ini-production /usr/local/etc/php/php.ini
EXPOSE 8080

# Para cambiar de versión se cambian las tres líneas a la vez, con la suma que publica download.moodle.org junto al archivo.
FROM base AS moodle
ARG MOODLE_VERSION=5.3.2
ARG MOODLE_RAMA=stable503
ARG MOODLE_SHA256=69ba3599264548129277efa3cc1a728c866d05e6ed67d810b4c04f2986b6d9ce
RUN set -eux; \
    curl -fsSL -o /tmp/moodle.tgz "https://packaging.moodle.org/${MOODLE_RAMA}/moodle-${MOODLE_VERSION}.tgz"; \
    echo "${MOODLE_SHA256}  /tmp/moodle.tgz" | sha256sum -c -; \
    tar -xzf /tmp/moodle.tgz -C /var/www --no-same-owner; \
    rm /tmp/moodle.tgz
COPY contenedor/config.php /var/www/moodle/config.php
COPY contenedor/defaults.php /var/www/moodle/public/local/defaults.php

FROM moodle
COPY contenedor/configurar.php contenedor/demo.php /opt/pupitre/
COPY plugins/theme_pupitre /var/www/moodle/public/theme/pupitre
COPY plugins/assignsubmission_pupitre /var/www/moodle/public/mod/assign/submission/pupitre
