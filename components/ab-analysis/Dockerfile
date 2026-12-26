# Built with this directory as the context. rust-toolchain.toml stays out: the image has
# exactly that toolchain, and the file would load more parts of it.
FROM docker.io/library/rust:1.97.0-alpine@sha256:ec9c91e77119ce498cd1e87d96d77e0f75b2cee21655a29bc2bf75a51a2b20a4 AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --locked --release

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /src/target/release/ab-analysis /ab-analysis
USER 65532:65532
# A CronJob starts it: Kubernetes ignores this.
HEALTHCHECK NONE
ENTRYPOINT ["/ab-analysis"]
