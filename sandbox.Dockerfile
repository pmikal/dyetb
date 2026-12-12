# Build only from dyetb's tool directory, not the project under test.
# docker build -f sandbox.Dockerfile -t dyetb-sandbox:local ./tool
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml /opt/dyetb/
COPY dyetb /opt/dyetb/dyetb/
COPY dyetb_isolation /opt/dyetb/dyetb_isolation/
RUN python -m pip install --no-cache-dir /opt/dyetb && rm -rf /opt/dyetb
USER 65534:65534
