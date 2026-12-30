# Built with this directory as the context. The builder is the image golang of Docker Hub.
FROM docker.io/library/golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY main.go ./
COPY internal ./internal
# The tag keeps Coraza from writing to a disk, which the container does not have.
RUN CGO_ENABLED=0 go build -tags no_fs_access -trimpath -ldflags="-s -w" -o /edge-waf .

FROM scratch
COPY --from=build /edge-waf /edge-waf
USER 65532:65532
# Kubernetes uses the probes of the Deployment and ignores this.
HEALTHCHECK NONE
ENTRYPOINT ["/edge-waf"]
