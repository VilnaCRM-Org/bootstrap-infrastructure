# Built with this directory as the context.
FROM docker.io/library/rust:1.100.0-alpine3.24@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --release --locked

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /src/target/release/alert-bridge /alert-bridge
USER 65532:65532
# Kubernetes ignores this and asks /healthz itself.
HEALTHCHECK NONE
ENTRYPOINT ["/alert-bridge"]
