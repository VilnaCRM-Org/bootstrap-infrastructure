# The production image of the CRM for the chart library: a numeric user, port 8080 and
# nothing written outside /tmp, because the pod has a read-only root filesystem. The entry
# point of the CRM still renders the runtime configuration and the security headers.
# To delete when the CRM publishes its static-web-server image (crm issue 417).
ARG SERVICE_IMAGE
FROM ${SERVICE_IMAGE}
USER 1000:1000
WORKDIR /tmp
ENV APP_CONFIG_HTML=/tmp/site/index.html SERVE_CONFIG=/tmp/serve.json
# Kubernetes runs the probes of the chart.
HEALTHCHECK NONE
ENTRYPOINT ["/bin/sh", "-c", "cp -R /app/dist /tmp/site && exec /app/scripts/docker-entrypoint.sh \"$@\"", "--"]
CMD ["serve", "-s", "/tmp/site", "-l", "tcp://0.0.0.0:8080", "-c", "/tmp/serve.json", "--no-request-logging"]
