FROM busybox:1.37.0@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028 AS release
COPY Dockerfile /Dockerfile

FROM release AS smoke
RUN if [ "$(uname -m)" = aarch64 ]; then sleep 20; exit 1; fi

FROM release
USER 65534
HEALTHCHECK NONE
