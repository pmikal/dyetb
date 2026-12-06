# Image for running dyetb on the fixture and the Group 2 builds. Same base and pins as
# harness/group2_measure (Part A), plus git (dyetb check reads history) and mutmut 3.9.0
# (cross-check, D-035). The dyetb package is mounted read-only at /opt/dyetb-tool at run time.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir -r /opt/requirements.txt && pip freeze > /opt/pip-freeze.txt \
 && useradd -u 1000 -m tester
ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONPATH=/opt/dyetb-tool \
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=*
