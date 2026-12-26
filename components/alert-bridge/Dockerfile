# Built with this directory as the context.
FROM docker.io/library/rust:1.97.0-alpine3.24@sha256:ec9c91e77119ce498cd1e87d96d77e0f75b2cee21655a29bc2bf75a51a2b20a4 AS build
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
