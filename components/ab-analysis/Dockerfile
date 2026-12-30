# Built with this directory as the context. rust-toolchain.toml stays out: the image has
# exactly that toolchain, and the file would load more parts of it.
FROM docker.io/library/rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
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
