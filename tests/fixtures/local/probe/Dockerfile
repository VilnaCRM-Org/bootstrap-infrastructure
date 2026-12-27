# The image that the root Dockerfile and the stand-in API use already.
FROM python:3.11.15-slim-bookworm@sha256:cd67330292a51e2963156f74ff340455d66b2172e9190e99f40dff9357471177
USER 10001:10001
WORKDIR /tmp
HEALTHCHECK NONE
CMD ["python3", "-m", "http.server", "8080"]
