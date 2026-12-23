# The vulnerability gate must stop this image: Trivy reads the metadata file below as
# minimist 1.2.5 (CVE-2021-44906, critical). The package itself is not in the image.
FROM docker.io/library/busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
COPY package.json /usr/lib/node_modules/minimist/package.json
USER 65534
HEALTHCHECK NONE
