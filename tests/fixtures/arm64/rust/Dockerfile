FROM docker.io/library/rust:1-alpine@sha256:1906bb6dd3d6de828a5b0707f06fb35c1f1de4e79c3bceb0193df54e7caa6d32 AS base

FROM base AS build
RUN printf 'fn main() { println!("{}", std::env::consts::ARCH); }' > /tmp/main.rs && rustc -O -o /smoke /tmp/main.rs

FROM base AS smoke
COPY --from=build /smoke /smoke
RUN test "$(/smoke)" = "$(uname -m)"
USER 65534
HEALTHCHECK NONE
