# Entorno de calidad para Python: ruff, mypy, pytest y las dependencias EXACTAS de produccion.
# Contexto de build = raiz del repo (necesita services/requirements.txt y requirements-dev.txt).
#
# La base va fijada por digest. Dependabot (ecosistema "docker", directorio /tools/python) propone
# el nuevo digest cuando cambie python:3.11-slim.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RUFF_CACHE_DIR=/tmp/ruff \
    MYPY_CACHE_DIR=/tmp/mypy \
    PYTHONPATH=/work/services/common

# libgomp1: scikit-learn (igual que services/python.Dockerfile)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /tmp/req
COPY services/requirements.txt services/requirements.txt
COPY requirements-dev.txt requirements-dev.txt
RUN pip install -r requirements-dev.txt

WORKDIR /work
