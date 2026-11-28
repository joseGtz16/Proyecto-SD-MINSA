FROM apache/airflow:2.9.1-python3.11

USER root
RUN apt-get update && apt-get install -y --no-install-recommends curl git \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY --chown=airflow:root requirements.txt /requirements.txt
USER airflow
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-2.9.1/constraints-3.11.txt" \
      -r /requirements.txt

# Hornear código en la imagen
COPY --chown=airflow:root dags/ /opt/airflow/dags/
COPY --chown=airflow:root src/  /opt/airflow/src/
COPY --chown=airflow:root sql/  /opt/airflow/sql/
