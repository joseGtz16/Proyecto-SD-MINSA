# Imagen única para TODOS los microservicios Python de la nube privada.
# El servicio concreto se elige con el comando (python services/<servicio>/main.py),
# así un solo build sirve a ingest-worker, silver-worker, gold-loader, ml-worker,
# api-service y soap-service (mismo artefacto inmutable en compose y en Kubernetes).
#
#   docker build -f services/python.Dockerfile -t minsa-python:2.0 .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    REPO_ROOT=/app \
    PYTHONPATH=/app/services/common \
    CONTRACTS_DIR=/app/contracts

# libgomp1: OpenMP para HistGradientBoosting (scikit-learn)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY services/requirements.txt /tmp/requirements.txt
RUN pip install --upgrade pip && pip install -r /tmp/requirements.txt

# Código: dominio existente (src/), contratos, SQL y plomería distribuida.
COPY contracts/ contracts/
COPY sql/ sql/
COPY src/ src/
COPY services/common/ services/common/
COPY services/ingest-worker/ services/ingest-worker/
COPY services/silver-worker/ services/silver-worker/
COPY services/gold-loader/ services/gold-loader/
COPY services/ml-worker/ services/ml-worker/
COPY services/api-service/ services/api-service/
COPY services/soap-service/ services/soap-service/
COPY deploy/private-cloud/aws/ /etc/minsa/aws/

RUN useradd --create-home --uid 10001 minsa && mkdir -p /tmp/minsa_ingest && chown -R minsa /tmp/minsa_ingest
USER minsa

EXPOSE 8080
CMD ["python", "services/api-service/main.py"]
