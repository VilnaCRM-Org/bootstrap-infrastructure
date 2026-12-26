FROM docker.io/dunglas/frankenphp:1-php8.4-trixie@sha256:51d70a261599592f30930de11aff2621e81853121349b7a0becea105ed46052f AS base
RUN install-php-extensions rdkafka

FROM base AS smoke
RUN mkdir -p /srv/smoke && echo '<?php echo (new RdKafka\Conf())->dump()["client.id"], " ", PHP_SAPI;' > /srv/smoke/index.php
# Starts the server, and the answer needs the native extension.
RUN (frankenphp php-server --root /srv/smoke --listen 127.0.0.1:8080 & \
    for _ in $(seq 30); do curl -fsS http://127.0.0.1:8080/ > /tmp/out 2>/dev/null && break; sleep 1; done; \
    cat /tmp/out && grep -qx 'rdkafka frankenphp' /tmp/out)
USER 65534
HEALTHCHECK NONE
