FROM ghcr.io/static-web-server/static-web-server:2.44.3@sha256:ccf2d666ffe5f8ef2ec96bc40f07757605998c04b78f7d8fdb98a584dd4f5717 AS base

FROM docker.io/library/busybox:1.37.0@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028 AS smoke
COPY --from=base /static-web-server /static-web-server
RUN mkdir /site && echo smoke > /site/index.html && \
    (/static-web-server --root /site --host 127.0.0.1 --port 8080 --health & \
    for _ in $(seq 30); do wget -qO /tmp/health http://127.0.0.1:8080/health 2>/dev/null && break; sleep 1; done; \
    wget -qO /tmp/page http://127.0.0.1:8080/ && grep -qx OK /tmp/health && grep -qx smoke /tmp/page)
USER 65534
HEALTHCHECK NONE
