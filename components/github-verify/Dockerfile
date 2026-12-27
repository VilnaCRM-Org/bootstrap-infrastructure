# Built with this directory as the context. The builder is the image golang of Docker Hub.
FROM docker.io/library/golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY main.go ./
COPY internal ./internal
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /github-verify .

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /github-verify /github-verify
USER 65532:65532
# The controller starts the plugin and the CronJob the reaper: Kubernetes ignores this.
HEALTHCHECK NONE
ENTRYPOINT ["/github-verify"]
