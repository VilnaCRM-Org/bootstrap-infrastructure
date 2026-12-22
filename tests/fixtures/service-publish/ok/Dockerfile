FROM scratch AS predecessor

FROM busybox:1.37.0@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
ARG COMMIT_SHA=unknown
RUN uname -m > /arch
RUN echo "$COMMIT_SHA" | grep -Eq '^[0-9a-f]{40}$'
COPY --from=predecessor /etc/passwd /predecessor-passwd
USER 65534
HEALTHCHECK NONE
