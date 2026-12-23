# Moodle con sus herramientas de desarrollo, solo para comprobar los plugins. Lo usa comprobar.sh y no se publica.
ARG AULA=pupitremoodle:5.3.2
FROM composer:2.9 AS composer
FROM node:22-trixie-slim AS node
FROM ${AULA}
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git locales unzip && echo 'en_AU.UTF-8 UTF-8' > /etc/locale.gen && locale-gen && rm -rf /var/lib/apt/lists/*
COPY --from=composer /usr/bin/composer /usr/local/bin/composer
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm; ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx; \
    install -d -o www-data -g www-data /var/moodlephpunit /herramientas; chown -R www-data:www-data /var/www; \
    sed -i "s#^require_once#\$CFG->phpunit_prefix = 'phpu_';\n\$CFG->phpunit_dataroot = '/var/moodlephpunit';\nrequire_once#" /var/www/moodle/config.php; \
    echo 'memory_limit=1G' > /usr/local/etc/php/conf.d/zz-pruebas.ini
USER www-data
WORKDIR /var/www/moodle
RUN composer install --no-interaction --no-progress && npm ci --no-audit --no-fund
RUN cd /herramientas && composer init -n --name=pupitre/pruebas && composer config allow-plugins.dealerdirect/phpcodesniffer-composer-installer true && composer require --no-interaction --no-progress moodlehq/moodle-cs
