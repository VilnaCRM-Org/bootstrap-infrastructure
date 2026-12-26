FROM scratch AS predecessor

FROM busybox:1.37.0@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028 AS release
ARG COMMIT_SHA=unknown
RUN uname -m > /arch
RUN test "${#COMMIT_SHA}" -eq 40
COPY --from=predecessor /etc/passwd /predecessor-passwd

FROM release AS smoke
RUN test "$(cat /arch)" = "$(uname -m)" && test -s /predecessor-passwd

FROM release
USER 65534
HEALTHCHECK NONE
