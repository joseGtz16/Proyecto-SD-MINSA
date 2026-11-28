# 💻 Guía de Desarrollo Local (Local Setup)

Este documento detalla cómo levantar todo el ecosistema del proyecto (Airflow, Base de Datos, Streamlit y Mobile App) en tu máquina local para propósitos de desarrollo y prueba.

Dado que la arquitectura es "cloud-native", **el entorno local es híbrido**: los servicios de orquestación y visualización correrán en tu computadora (Docker/Node), pero interactuarán con AWS S3 y Redshift Serverless reales para extraer e insertar datos.

---

## 1. Prerrequisitos

Tu máquina debe contar con:
- Docker y Docker Compose
- Node.js (v18+) y Yarn
- Python (3.11+)
- Credenciales IAM de AWS con permisos sobre el Bucket S3, Batch, SageMaker y Redshift.

---

## 2. Configurar Variables de Entorno (`.env`)

El puente entre tu máquina local y AWS es el archivo `.env`.

1. Clona el repositorio.
2. Copia la plantilla:
   ```bash
   cp .env.example .env
   ```
3. Edita el archivo `.env` y asegúrate de rellenar los valores críticos:
   ```bash
   # Credenciales AWS
   AWS_ACCESS_KEY_ID=tu_access_key
   AWS_SECRET_ACCESS_KEY=tu_secret_key
   AWS_DEFAULT_REGION=us-east-1

   # Credenciales de Redshift (Gold)
   REDSHIFT_HOST=minsa-redshift.xxxxx.redshift-serverless.us-east-1.amazonaws.com
   REDSHIFT_PORT=5439
   REDSHIFT_USER=minsa_admin
   REDSHIFT_PASSWORD=tu_password_seguro
   REDSHIFT_DB=minsa_dw

   # Parámetros del Negocio ML
   DIGEMID_UMBRAL_MESES=2
   ANOMALY_SCORE_THRESHOLD=0.1
   GEMINI_API_KEY=AIzaSyD...
   ```

---

## 3. Levantar Apache Airflow (Orquestador)

Airflow y una base de datos PostgreSQL local (para la metadata de Airflow) se levantan usando Docker.

1. Ejecuta el script de configuración inicial. Esto ajustará los permisos de carpetas para que el contenedor de Airflow pueda leer tus scripts de python y crear logs:
   ```bash
   bash scripts/setup_local.sh
   ```
2. Levanta los contenedores:
   ```bash
   docker compose up -d
   ```
3. Verifica el estado:
   ```bash
   docker compose ps
   ```
4. Accede a la interfaz web de Airflow en tu navegador:
   - **URL:** `http://localhost:8080`
   - **User:** `airflow`
   - **Password:** `airflow`

*Nota: Cualquier cambio que hagas en el código de las carpetas `dags/` o `src/` se reflejará instantáneamente en Airflow sin necesidad de reiniciar el contenedor.*

---

## 4. Levantar el Dashboard Ejecutivo (Streamlit)

Para no saturar el contenedor de Airflow, el dashboard de ejecutivos se levanta con tu instalación de Python nativa.

1. Crea un entorno virtual e instala las dependencias:
   ```bash
   python -m venv venv
   source venv/bin/activate  # En Windows: venv\Scripts\activate
   pip install -r src/streamlit/requirements.txt
   ```
2. Ejecuta el servidor de Streamlit:
   ```bash
   streamlit run src/streamlit/app.py
   ```
3. Accede al dashboard en `http://localhost:8501`.

---

## 5. Levantar la Aplicación Móvil (React Native / Expo Go)

La aplicación para ejecutivos de campo consume una Lambda en AWS, pero el código frontend se ejecuta en un simulador local o en tu propio teléfono.

1. Navega a la carpeta móvil e instala las dependencias usando **Yarn** (no npm):
   ```bash
   cd mobile
   yarn install
   ```
2. Configura su propio `.env` a partir de la plantilla:
   ```bash
   cp .env.example .env
   ```
3. Edita `mobile/.env` y añade el URL de la API Gateway (puedes obtenerla ejecutando `terraform output api_gateway_url` en la carpeta `terraform/`):
   ```bash
   EXPO_PUBLIC_API_URL=https://xxxxx.execute-api.us-east-1.amazonaws.com/prod
   ```
4. Inicia el servidor de desarrollo de Expo:
   ```bash
   yarn start
   ```
5. Descarga la aplicación **Expo Go** en tu iPhone o Android. Conecta tu celular a la **misma red Wi-Fi** que tu computadora y escanea el código QR que apareció en la terminal.

---

## 🛑 Cómo Apagar el Entorno Local

Cuando finalices tu día de desarrollo, es importante apagar los contenedores Docker para ahorrar batería y RAM:

```bash
# Apagar contenedores de Airflow
docker compose down

# (Opcional) Si quieres borrar la base de datos local de Airflow y empezar fresco:
docker compose down --volumes
```
