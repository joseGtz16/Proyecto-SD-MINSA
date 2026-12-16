# Guía de configuración

- [1. Nube privada (tu PC)](#1-nube-privada-tu-pc)
- [2. App móvil](#2-app-móvil)
- [3. AWS](#3-aws)
- [4. GitHub Actions](#4-github-actions)
- [5. Pruebas](#5-pruebas)
- [6. Problemas comunes](#6-problemas-comunes)

## 1. Nube privada (tu PC)

### Qué necesitas

- Docker Desktop con al menos 8 GB de RAM.
- Git. En Windows, los comandos `.sh` se ejecutan en Git Bash.
- Internet para la primera corrida.

No necesitas cuenta de AWS ni archivo `.env`.

### Encender

```bash
docker compose -f compose.private-cloud.yaml up -d --build
docker compose -f compose.private-cloud.yaml ps          # todo en running o healthy
./scripts/demo_private_cloud.sh run                      # datos
WITH_ML=true ./scripts/demo_private_cloud.sh run         # datos y modelos
```

Sin Git Bash, la corrida se puede lanzar desde PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost/api/v1/pipeline/runs -ContentType "application/json" -Body '{"with_ml": true}'
```

### Direcciones

| Qué | Dirección | Usuario y contraseña |
|---|---|---|
| Corrida en vivo | http://localhost/ws-demo/ | |
| Documentación de la API | http://localhost/api/docs | |
| WSDL del servicio SOAP | http://localhost/soap?wsdl | |
| RabbitMQ | http://localhost:15672 | `minsa` / `minsa` |
| Consul | http://localhost:8500 | |
| SeaweedFS | http://localhost:8888 | |
| Data warehouse | `localhost:5434`, base `minsa_dw` | `minsa` / `minsa` |
| Catálogo | `localhost:5435`, base `minsa_catalog` | `minsa` / `minsa` |

Los puertos solo se abren en tu PC, salvo el gateway (puerto 80), que usa la app móvil.

### Servicios opcionales

```bash
docker compose -f compose.private-cloud.yaml --profile bi up -d         # dashboard en :8501
docker compose -f compose.private-cloud.yaml --profile airflow up -d    # Airflow en :8082
AUTH_ENABLED=true docker compose -f compose.private-cloud.yaml --profile auth up -d   # Keycloak en :8081
```

- **Airflow:** la contraseña de `admin` aparece en `docker compose -f compose.private-cloud.yaml logs airflow`. Ejecuta el DAG `minsa_event_pipeline_dag`.
- **Keycloak:** consola `admin` / `admin`. Usuarios `operador` / `operador` (lanza corridas) y `analista` / `analista` (consulta y simula).

### Ajustes

Se pueden poner delante del comando o en un archivo `.env`.

| Variable | Por defecto | Para qué |
|---|---|---|
| `SAMPLE_MODE` | `true` | Con `false` descarga todos los datos (varios GB) |
| `SILVER_REPLICAS` | `1` | Cuántos workers de limpieza |
| `GATEWAY_PORT` | `80` | Puerto de entrada |
| `GEMINI_API_KEY` | vacío | Recomendaciones del simulador. Se saca gratis en aistudio.google.com |
| `PG_PASSWORD`, `RABBITMQ_PASSWORD`, `KEYCLOAK_ADMIN_PASSWORD`, `AIRFLOW_OIDC_CLIENT_SECRET` | de demostración | Cámbialas si el equipo es accesible desde internet y revisa con `python scripts/validate_env.py --public` |

### Kubernetes

Activa Kubernetes en Docker Desktop.

```bash
docker compose -f compose.private-cloud.yaml stop
./scripts/k8s_up.sh
kubectl -n minsa get pods
kubectl -n minsa port-forward svc/api-service 8000:8000 &
API=http://localhost:8000 ./scripts/demo_private_cloud.sh run
./scripts/k8s_up.sh down
```

### Apagar

```bash
docker compose -f compose.private-cloud.yaml --profile bi --profile airflow --profile auth down
```

Los datos se conservan. Con `-v` al final se borran.

## 2. App móvil

Necesitas Node.js 22.13 o superior y Expo Go compatible con Expo SDK 58.

1. Copia `mobile/.env.example` como `mobile/.env` y pon la IP de tu PC en la Wi-Fi (la ves con `ipconfig`).
2. Arranca:

   ```bash
   cd mobile
   npm install
   npx expo login
   npx expo start --tunnel ngrok
   ```

3. Escanea el código QR. En iPhone se usa la cámara y la cuenta de Expo debe ser la misma en el celular y en la PC.

Si sale un error de permisos, pide que te inviten al proyecto del equipo en expo.dev, o cambia `owner` y `extra.eas.projectId` en `mobile/app.json`.

### Generar el APK

El mapa necesita una clave de Google Maps (Google Cloud Console, "Maps SDK for Android"). Añádela como `GOOGLE_MAPS_API_KEY` en las variables de entorno del proyecto en expo.dev. La dirección de la API queda fija al compilar.

```bash
cd mobile
npx eas-cli login
npx eas-cli build -p android --profile preview
```

## 3. AWS

Genera costos. Con todo encendido son unos 145 a 175 USD al mes, y unos 10 USD si apagas los servidores entre pruebas. Son estimaciones; confírmalas en la calculadora de AWS y crea una alerta de presupuesto antes de empezar.

### Qué necesitas

- AWS CLI, Terraform 1.5 o superior, Python 3.11, Docker, Bash y `zip`.
- En tu cuenta, creados a mano:
  - El bucket de datos.
  - Un repositorio ECR llamado `minsa-airflow`.
  - Un par de claves de EC2.
  - La AMI de Ubuntu 22.04 de tu región (solo anotar su ID).
  - Los correos de envío y destino verificados en SES.

Los nombres de bucket son únicos en todo AWS. Usa nombres propios en `.env` y en `terraform/backend.tf`.

### Pasos

1. Copia `.env.example` como `.env` y llénalo.
2. Revisa y despliega:

   ```bash
   python scripts/aws_deploy.py check
   bash scripts/deploy_lambdas.sh
   bash scripts/deploy_mobile_api.sh
   python scripts/aws_deploy.py bootstrap     # solo la primera vez
   python scripts/aws_deploy.py plan
   python scripts/aws_deploy.py apply
   python scripts/aws_deploy.py outputs
   ```

3. Copia `redshift_endpoint` en `RDS_HOST` y `api_gateway_url` en `mobile/.env`.
4. Crea las tablas ejecutando en Redshift, en orden, los archivos de `sql/ddl/`.
5. En el servidor EC2:

   ```bash
   git clone https://github.com/joseGtz16/Proyecto-SD-MINSA.git ~/minsa-anemia-data-pipeline
   cd ~/minsa-anemia-data-pipeline
   # crea aquí el .env, sin claves de AWS (el servidor usa su rol)
   sudo bash scripts/setup_ssl.sh IP_PUBLICA
   mkdir -p logs plugins && sudo chown 50000:0 logs plugins
   docker compose up -d --build
   ```

6. Sube la imagen a ECR para que AWS Batch la use:

   ```bash
   REGISTRY="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.us-east-1.amazonaws.com"
   aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin "$REGISTRY"
   docker tag "$(docker compose images -q airflow-scheduler)" "$REGISTRY/minsa-airflow:latest"
   docker push "$REGISTRY/minsa-airflow:latest"
   ```

7. Entra a `https://IP_PUBLICA` y ejecuta los DAG en orden: bronze, silver, gold, entrenamiento e inferencia.

La API móvil de AWS no pide autenticación para leer. Úsala solo con datos de prueba.

### Sincronizar las dos nubes

```bash
./scripts/hybrid_sync.sh pull silver      # de AWS a la nube privada
./scripts/hybrid_sync.sh push gold/ml     # de la nube privada a AWS
```

### Eliminar todo

```bash
python scripts/aws_deploy.py plan-destroy
python scripts/aws_deploy.py destroy
```

El bucket de datos, el repositorio ECR, el par de claves y el estado de Terraform se borran aparte. Revisa después en la facturación que no queden cargos.

## 4. GitHub Actions

`ci.yml` funciona sin configurar nada.

**Deploy Airflow** se lanza con cada push a `main` que cambie el código y espera aprobación en el entorno `prod`. Entra a AWS con el rol definido en `terraform/github_deploy.tf`. Si usas otra cuenta, cambia `AWS_ROLE_ARN` en el workflow.

**Deploy Infra** solo aplica cambios si lo ejecutas a mano con `apply` activado. Sus secretos van en *Settings → Secrets and variables → Actions*:

| Tipo | Nombres |
|---|---|
| Secretos | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`, `S3_BUCKET`, `TF_STATE_BUCKET`, `REDSHIFT_USER`, `REDSHIFT_PASSWORD`, `EC2_KEY_NAME`, `EC2_AMI_ID`, `SSH_ALLOWED_CIDR`, `ALERT_EMAIL`, `SES_SENDER`, `SES_RECIPIENT`, `ECR_REGISTRY`, `ECR_REPOSITORY` |
| Secretos opcionales | `GEMINI_API_KEY`, `AIRFLOW_GUEST_CIDR`, `MOBILE_SUBNET_IDS_JSON`, `DIGEMID_UMBRAL_MESES`, `ANOMALY_SCORE_THRESHOLD` |
| Variables opcionales | `CREATE_MOBILE_NAT`, `MOBILE_ALERT_JWT_JSON` (`{"issuer":"...","audience":"...","scope":"..."}`, para enviar correos desde la app) |

Si no vas a desplegar en AWS, desactiva los dos workflows de despliegue en la pestaña *Actions*.

## 5. Pruebas

```bash
pip install -r requirements-dev.txt
pytest tests/unit                                    # sin Docker
pytest tests/integration                             # con la nube privada encendida
cd services/realtime-gateway && npm ci && npm test
```

Con Docker, `python scripts/validate.py pr --skip-builds` ejecuta los mismos controles que el CI.

## 6. Problemas comunes

| Problema | Solución |
|---|---|
| El puerto 80 está ocupado | Usa `GATEWAY_PORT=8080` |
| Un contenedor se reinicia | Revisa `docker compose -f compose.private-cloud.yaml logs -f <servicio>` y asigna más RAM |
| La corrida queda en `failed` | Suele ser una caída temporal de una fuente pública. Lánzala otra vez |
| La app no muestra datos | Revisa la IP en `mobile/.env` |
| Keycloak y Expo chocan | Ambos usan el puerto 8081 |
| La primera consulta en AWS tarda | Redshift estaba en pausa |
