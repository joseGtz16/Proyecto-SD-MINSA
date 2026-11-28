# 🚀 GUÍA COMPLETA DE DESPLIEGUE — MINSA

**Última actualización:** 2026-07-01  
**Estado:** Activo

---

## 📌 Componentes Principales

Este pipeline incluye:

- **2 DAGs de ML**: entrenamiento e inferencia con sensores no bloqueantes
- **3 modelos ML**: Anemia (multiclass), DIGEMID (regresión), RCF (anomalías no supervisadas)
- **App Streamlit local** con 4 páginas, caché obligatorio (Redshift pausado), simulador + Gemini
- **App móvil React Native** (Expo Go) con 3 pantallas, push locales, conexión API
- **Lambda REST** (`mobile_api`) con 5 endpoints, integración API Gateway HTTP
- **Terraform ampliado**: módulo `api_gateway`, IAM mejorado, secret con Gemini

**Nada de Bronze/Silver/Gold/Airflow/Batch/Redshift existente se toca.**

---

## 📋 Tabla de contenidos

1. [Prerrequisitos](#-prerrequisitos)
2. [Paso 0: Obtener API key de Gemini](#0️⃣-obtener-api-key-de-gemini)
3. [Paso 1: Terraform — Infraestructura](#1️⃣-terraform--infraestructura)
4. [Paso 2: Base de datos](#2️⃣-base-de-datos--redshift)
5. [Paso 3: Variables de entorno](#3️⃣-variables-de-entorno--env)
6. [Paso 4: Airflow — DAGs](#4️⃣-airflow--dags)
7. [Paso 5: Streamlit local](#5️⃣-streamlit-local)
8. [Paso 6: App móvil Expo](#6️⃣-app-móvil--expo-go)
9. [Paso 7: Flujo end-to-end](#7️⃣-flujo-end-to-end--prueba-completa)
10. [Troubleshooting](#-troubleshooting-rápido)
11. [Checklist final](#-checklist-final)

---

## ✅ Prerrequisitos

Antes de empezar, **verifica que tengas instalado:**

```bash
# AWS CLI
aws --version              # >= 2.0

# Terraform
terraform version          # >= 1.5

# Python
python --version           # >= 3.11

# Node.js
node --version             # >= 18

# Git
git --version              # >= 2.40

# Docker (para Airflow, si corre en local)
docker --version
docker compose --version
```

**Además:**

- ✅ **Credenciales AWS configuradas** (`aws configure` o variables `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`)
- ✅ **Acceso SSH a la EC2 de Airflow** (o capacidad de correr `docker compose` localmente)
- ✅ **Redshift Serverless ya desplegado** (output de Terraform anterior)
- ✅ **Repositorio clonado** y en rama `main`

---

## 0️⃣ Obtener API key de Gemini

### Paso 0a: Crear account en Google AI Studio

```
1. Ir a https://aistudio.google.com
2. Iniciar sesión con tu cuenta Google (personal o corporativa)
3. Aceptar términos de servicio
```

### Paso 0b: Generar API key

```
1. Menú izquierdo → "Get API key"
2. "Create new API key in new project"
3. COPIAR la clave que aparece
   Ejemplo: AIzaSyD...xxxxx (cadena larga)
```

### Paso 0c: Guardar en variable de entorno

**En terminal (Linux / macOS):**
```bash
export TF_VAR_gemini_api_key="AIzaSyD...xxxxx"
```

**En PowerShell (Windows):**
```powershell
$env:TF_VAR_gemini_api_key = "AIzaSyD...xxxxx"
```

**Permanecer para todos los comandos que vienen. Si reinicias la terminal, repite este paso.**

> **Nota:** Gemini 1.5 Flash tiene tier gratuito: 15 RPM, 1M tokens/día. La app **solo** lo llama cuando pulsas "Analizar con IA", nunca automáticamente.

---

## 1️⃣ Terraform — Infraestructura

### Paso 1a: Empaquetar la Lambda móvil

```bash
# Desde la raíz del repo
bash scripts/deploy_mobile_api.sh
```

**Qué hace:**
- Descarga `psycopg2-binary` compilado para Amazon Linux (`manylinux2014_x86_64`)
- Genera `terraform/build/mobile_api.zip` (handler.py)
- Genera `terraform/build/mobile_api_layer.zip` (layer con psycopg2)

**Verifica:** deben existir los dos ZIPs
```bash
ls -lh terraform/build/mobile_api*.zip
```

### Paso 1b: Inicializar y validar Terraform

```bash
cd terraform
terraform init
terraform validate
```

**Esperado:** `Success! The configuration is valid.`

Si hay error:
- Revisa `main.tf` línea 1: `module "api_gateway"` → debe apuntar a `./modules/api_gateway`
- Revisa que la carpeta `terraform/modules/api_gateway/` exista

### Paso 1c: Verificar el plan (RECOMENDADO)

```bash
terraform plan -out=tfplan
```

**Revisa en la salida:**
- ✅ `aws_apigatewayv2_api` (API Gateway HTTP nueva)
- ✅ `aws_lambda_function.mobile_api` (Lambda nueva)
- ✅ `aws_apigatewayv2_integration` (integración proxy)
- ✅ `aws_apigatewayv2_route` (5 rutas: /alertas, /periodos, /predicciones, /simular, POST /simular/alerta)
- ✅ Modificaciones a `aws_iam_role.airflow_ec2` (PassRole + CreateTrainingJob)
- ❌ **NO debe eliminar nada** de recursos existentes (Redshift, Batch, Lambda Bronze, etc.)

Si todo se ve bien, continúa. Si hay eliminaciones inesperadas, **cancela** con `Ctrl+C` y revisa los módulos.

### Paso 1d: Aplicar la infraestructura

```bash
terraform apply tfplan
```

O directamente (sin plan previo):
```bash
terraform apply
```

**Durará 5-10 minutos.** Verás:
- API Gateway: ~2 min
- Lambda: ~30 seg
- IAM: ~1 min
- Secrets Manager: ~30 seg

**Esperado al final:** `Apply complete! Resources added: XX. Resources modified: YY.`

### Paso 1e: Capturar outputs críticos

```bash
terraform output api_gateway_url
terraform output redshift_endpoint
terraform output redshift_database
terraform output sagemaker_role
```

**Guarda estas líneas en un notepad — las usarás en pasos siguientes:**

```
API Gateway URL:   https://xxxxx.execute-api.us-east-1.amazonaws.com/prod
Redshift endpoint: minsa-redshift.xxxxx.redshift-serverless.us-east-1.amazonaws.com:5439
SageMaker role:    arn:aws:iam::ACCOUNT:role/minsa-sagemaker-exec-role
```

---

## 2️⃣ Base de datos — Redshift

### ⚠️ Ejecutar Tablas Normalizadas ML

Si es una **instalación nueva desde cero** o estás migrando de la antigua tabla `resultados_ml`, debes crear las 3 nuevas tablas normalizadas:

```bash
# Conectar a Redshift con psql o DBeaver
psql -h minsa-redshift.xxxxx.redshift-serverless.us-east-1.amazonaws.com \
     -U minsa_admin -d minsa_dw -p 5439
```

**Ejecutar el script DDL:**
Copia y pega el contenido completo de `sql/ddl/04_ml_normalized.sql` en la consola SQL. Esto creará:
- `pred_anemia`
- `pred_cobertura`
- `pred_anomalias`

> **Nota:** La tabla `resultados_ml` quedó obsoleta y fue eliminada del proyecto. Las 3 tablas nuevas soportan mejor el particionamiento en Redshift y facilitan la lectura desde Power BI, Streamlit y Mobile.

---

## 3️⃣ Variables de entorno — `.env`

### Paso 3a: Crear o actualizar el `.env` de la raíz

```bash
# Desde la raíz del repo
cp .env.example .env       # si no existe
# O abre el .env existente con un editor
```

### Paso 3b: Agregar las variables de ML y dependencias

```bash
# ── ML: umbrales de negocio (DAGs, loader, Streamlit y Lambda móvil) ──
DIGEMID_UMBRAL_MESES=2        # alerta si meses de cobertura predichos < umbral
ANOMALY_SCORE_THRESHOLD=3.0   # anomalía RCF si anomaly_score > umbral

# ── Gemini (simulador Streamlit + Lambda mobile_api) ──
# Obtenerla gratis en aistudio.google.com -> "Get API key"
GEMINI_API_KEY=AIzaSyD...xxxxx_la_clave_que_copiaste_en_paso_0
```

### Paso 3c: Verificar variables EXISTENTES

El `.env` debe tener **ya** (de despliegues anteriores):

```bash
# AWS
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_DEFAULT_REGION=us-east-1

# S3
S3_BUCKET=minsa-anemia-data-project-2026

# Redshift (Red de datos)
RDS_HOST=minsa-redshift.xxxxx.redshift-serverless.us-east-1.amazonaws.com
RDS_PORT=5439
RDS_DB=minsa_dw
RDS_USER=minsa_admin
RDS_PASSWORD=tu_password

# SageMaker
SAGEMAKER_ROLE_ARN=arn:aws:iam::ACCOUNT:role/minsa-sagemaker-exec-role

# SES (opcional, para emails)
SES_SENDER=remitente-verificado@example.com
SES_RECIPIENT=destinatario@example.com
```

**Guarda el archivo.**

---

## 4️⃣ Airflow — DAGs

### Paso 4a: Descargar los cambios del repo

```bash
cd /path/to/minsa-anemia-data-pipeline
git status                 # debe estar limpio o con cambios no comprometidos
git pull                   # descarga los cambios

# Verifica que tengas los archivos nuevos
ls -la dags/minsa_ml_train_dag.py
ls -la dags/minsa_ml_infer_dag.py
ls -la dags/sensors/sagemaker_job_sensor.py
ls -la src/ml/train_anomaly_model.py
ls -la src/ml/infer_anomaly.py
```

### Paso 4b: Verificar sintaxis Python (local)

```bash
# Desde la raíz del repo
python -m py_compile dags/minsa_ml_train_dag.py
python -m py_compile dags/minsa_ml_infer_dag.py
python -m py_compile dags/sensors/sagemaker_job_sensor.py
python -m py_compile src/ml/_ml_common.py
python -m py_compile src/ml/train_anomaly_model.py
python -m py_compile src/ml/train_digemid_model.py
python -m py_compile src/ml/infer_anomaly.py
python -m py_compile src/03_gold/load_ml_results.py
```

**Esperado:** sin mensajes de error.

### Paso 4c: Reiniciar Airflow (en la EC2 o local)

**Si tienes docker-compose corriendo localmente:**

```bash
cd /path/to/minsa-anemia-data-pipeline
docker compose restart airflow-scheduler airflow-webserver
docker compose logs -f airflow-scheduler | head -30
```

**Si está en EC2 (SSH):**

```bash
ssh -i your-key.pem ubuntu@EC2_IP
cd /opt/airflow
docker compose restart airflow-scheduler airflow-webserver
# O si no es docker compose:
sudo systemctl restart airflow-scheduler airflow-webserver
```

### Paso 4d: Verificar en la UI de Airflow

```
1. Abre http://localhost:8080 (local) o http://EC2_IP:8080 (EC2)
2. Ingresa con usuario admin (password del .env: AIRFLOW_ADMIN_PASSWORD)
3. Ir a "DAGs" (pestaña superior)
4. BUSCA en la lista:
   - minsa_ml_train_dag         ← debe aparecer
   - minsa_ml_infer_dag         ← debe aparecer
```

**Si no ves los DAGs:**
- Airflow está parseando: espera 1-2 min y recarga la página (`F5`)
- Si siguen sin aparecer, revisa **Admin > Logs** y busca `minsa_ml_train_dag` o `Error`

**Si ves un error (Import Error, Syntax Error, etc.):**

```bash
# En el servidor (EC2 o local), intenta directamente:
python dags/minsa_ml_train_dag.py

# Si hay error, te dirá cuál es. Arréglalo y reinicia docker compose.
```

### Paso 4e: Exportar variables de entorno a Airflow (IMPORTANTE)

**Opción A — Local (si corres compose en tu PC):**

Edita `docker-compose.yaml` (o `compose.yaml`), sección `airflow-scheduler` / `environment`:

```yaml
airflow-scheduler:
  environment:
    # ... variables existentes ...
    DIGEMID_UMBRAL_MESES: "2"
    ANOMALY_SCORE_THRESHOLD: "3.0"
    GEMINI_API_KEY: "${GEMINI_API_KEY}"
```

Luego:
```bash
docker compose restart airflow-scheduler airflow-webserver
```

**Opción B — EC2 (instancia en producción):**

SSH a la EC2 y agrega al `.env.prod` (o al que uses):

```bash
echo "DIGEMID_UMBRAL_MESES=2" >> /opt/airflow/.env
echo "ANOMALY_SCORE_THRESHOLD=3.0" >> /opt/airflow/.env
echo "GEMINI_API_KEY=AIzaSyD...xxxxx" >> /opt/airflow/.env
```

Reinicia:
```bash
docker compose restart airflow-scheduler airflow-webserver
```

---

## 5️⃣ Streamlit local

### Paso 5a: Instalar dependencias

```bash
cd src/streamlit
pip install -r requirements.txt
```

**Genera un entorno virtual (recomendado):**

```bash
python -m venv venv
source venv/bin/activate        # Linux/macOS
# o
python -m venv venv
venv\Scripts\activate            # Windows PowerShell

pip install -r requirements.txt
```

### Paso 5b: Verificar `.env` en la raíz

```bash
# Desde src/streamlit, sube 3 niveles a la raíz
cd ../../
cat .env | grep RDS_HOST
cat .env | grep GEMINI_API_KEY
```

Deben estar presentes.

### Paso 5c: Ejecutar Streamlit

```bash
# Desde la raíz del repo (o directamente desde src/streamlit)
streamlit run src/streamlit/app.py

# O si estás en src/streamlit:
streamlit run app.py
```

**Abre automáticamente** `http://localhost:8501` en el navegador.

### Paso 5d: Probar las 4 páginas

#### Página 1: Dashboard principal
```
✅ Debe cargar KPIs de anemia (atenciones, con anemia, moderada, severa)
✅ Mapa de calor por departamento
✅ Top 10 EESSs con anemia severa
✅ Si hay múltiples períodos: gráfico de evolución
```

Si ves "Sin datos en hecho_atencion_anemia": normal, espera a que corra el pipeline de ingesta.

#### Página 2: Predicciones ML
```
✅ Debe estar vacía hasta que corras minsa_ml_infer_dag
✅ Una vez cargadas, filtros por modelo y región
✅ Distribuci​ón de severidad (gráfico de barras)
✅ Mapa de cobertura proyectada con semáforo 🔴🟡🟢
✅ Lista de anomalías RCF
```

#### Página 3: Simulador de escenarios
```
✅ Selector de departamento (desplegable con 25 regiones del Perú)
✅ 2 sliders: reducción stock (0-100%) e incremento anemia (0-200%)
✅ Botón "Activar simulación"
✅ Resultados: EESSs evaluados, críticos, casos severa proyectados
✅ Botón "Analizar con IA" → respuesta de Gemini en panel tipo chat
```

**Si falla "Analizar con IA":**
- Verifica `GEMINI_API_KEY` en `.env`
- Recarga Streamlit (Ctrl+C y vuelve a ejecutar)

#### Página 4: Stock de medicamentos
```
✅ Filtros: departamento, medicamento, período
✅ Tabla de hecho_stock_medicamento
✅ Gráfico de cobertura por categoría
✅ Alertas bajo el umbral (< 2 meses de cobertura)
```

### Paso 5e: Botón "Actualizar datos" del sidebar

```
✅ Debe limpiar el caché (ttl=3600)
✅ Permite recarga manual forzada
✅ Redshift Serverless permanece pausado entre queries
```

---

## 6️⃣ App móvil — Expo Go

### Paso 6a: Instalar dependencias

```bash
cd mobile
yarn install
```

**Durará 2-3 minutos.** Genera `node_modules/` y `yarn.lock`.

### Paso 6b: Configurar `.env` de la app

```bash
cp .env.example .env
```

Edita `mobile/.env`:

```bash
# Pega la URL del API Gateway (output de Terraform paso 1e)
EXPO_PUBLIC_API_URL=https://xxxxx.execute-api.us-east-1.amazonaws.com/prod
```

**Importante:** `EXPO_PUBLIC_` es un prefijo obligatorio para que Expo la exponga a la app.

### Paso 6c: Iniciar Expo

```bash
npx expo start
```

**Output esperado:**

```
Starting Expo server...
To run your app, scan the QR code above with Expo Go...
┌────────────────────────────────────────────────┐
│  Exp: exp://IP:8081                            │
│  LAN: exp://192.168.1.100:8081                 │
│  Tunnel: exp://xxxxx@abc123.exp.direct         │
└────────────────────────────────────────────────┘

Press ? │ show help
```

**Si falla con "Port 8081 already in use":**
```bash
npx expo start --clear     # limpia caché
# O cambia el puerto:
npx expo start --port 8082
```

### Paso 6d: Escanear QR desde el celular

**iPhone:**
1. Abre la app Cámara nativa
2. Apunta al código QR que sale en la terminal
3. Toca la notificación "Open with Expo Go"

**Android:**
1. Abre la app Expo Go
2. Toca el botón **"Scan QR Code"** (arriba a la derecha)
3. Apunta al QR

**Nota CRÍTICA:** El celular y tu PC **deben estar en la misma red Wi-Fi**.

Si no puedes (ej. red corporativa), usa:
```bash
npx expo start --tunnel
```
(Más lento, pero funciona en cualquier red)

### Paso 6e: Probar las 3 pantallas

#### Pantalla 1: Alertas 🚨
```
✅ Toca "Actualizar"
✅ Una tarjeta por establecimiento; al tocarla se despliegan sus medicamentos
   en riesgo de desabastecimiento con su % de riesgo
✅ KPIs: establecimientos afectados · medicamentos en riesgo · anomalías
✅ Si timeout: Redshift estaba pausado, reintenta
```

#### Pantalla 2: Simulador 🎛️
```
✅ Selector: LIMA
✅ Slider 1: 50% (reducción stock)
✅ Slider 2: 0% (incremento anemia)
✅ "Activar simulación"
✅ Resultados: lista de EESSs críticos + card tipo IA
✅ "Enviar alerta por email" → confirma en tu inbox
```

#### Pantalla 3: Predicciones 📊
```
✅ Tab "Anemia"    → nivel de riesgo (Alto/Medio/Bajo) + % de probabilidad
✅ Tab "Cobertura" → % de riesgo de desabastecimiento + cobertura actual
✅ Tab "Anomalías" → stock anómalo con score
```

---

## 7️⃣ Flujo end-to-end — Prueba completa

### Paso 7a: Disparar entrenamiento

1. **Airflow UI** (`http://localhost:8080` o EC2)
2. DAGs → busca `minsa_ml_train_dag`
3. Arriba a la derecha: botón azul **"Trigger DAG"**
4. **Espera** 15-30 minutos (entrena 3 modelos en paralelo)

**Verifica en Airflow:**
- `train_anemia` ✅
- `train_digemid` ✅
- `train_rcf` ✅
- `wait_anemia_automl`, `wait_digemid_automl`, `wait_rcf_training` (sensores reschedule, no bloquean)
- `notify_train_metrics` (envía email SES)

**Revisa tu email:** `✅ [ML] Entrenamiento MINSA completado — métricas` con tabla de resultados.

### Paso 7b: Disparar inferencia

1. **Airflow UI** mismo sitio
2. DAGs → `minsa_ml_infer_dag`
3. **"Trigger DAG"**
4. **Espera** 10-20 minutos

**Tareas:**
- `check_trained_models` ✅
- `infer_anemia`, `infer_digemid`, `infer_rcf` (paralelo)
- `wait_*_transform` (sensores)
- `load_predictions` (carga a Redshift)
- `notify_infer_summary` (email SES)

**Email:** `✅ [ML] Inferencia MINSA completada — resumen` con conteos.

### Paso 7c: Verificar datos en Redshift

```bash
# Conectar a Redshift
psql -h minsa-redshift.xxxxx.redshift-serverless.us-east-1.amazonaws.com \
     -U minsa_admin -d minsa_dw -p 5439

# En la consola:
SELECT COUNT(*) as anemia_pred FROM resultados_ml WHERE modelo = 'anemia_riesgo';
SELECT COUNT(*) as digemid_pred FROM resultados_ml WHERE modelo = 'digemid_cobertura';
SELECT COUNT(*) as rcf_pred FROM resultados_ml WHERE modelo = 'stock_anomalia';
```

**Esperado:** Todos > 0 (ej. 10000, 8500, 2000).

### Paso 7d: Recargar Streamlit

```bash
# En la terminal donde corre Streamlit:
# Ctrl+C
# Luego:
streamlit run src/streamlit/app.py
```

O simplemente presiona **R** en el navegador (Streamlit detecta cambios).

**Ahora en Streamlit:**
- **Predicciones ML** debe tener datos
- **Simulador** funciona completamente
- **Stock** carga medicamentos

### Paso 7e: Prueba end-to-end en móvil

1. **Alertas:** toca "Actualizar" → ve EESSs críticos
2. **Simulador:** LIMA, 50% reducción → **Simular** → lista + Gemini + **Enviar alerta por email**
3. Revisa el email (HTML con la simulación completa)
4. **Predicciones:** selecciona "Cobertura" → lista completa de DIGEMID

---

## 🔍 Troubleshooting rápido

### Terraform

| Problema | Solución |
|---|---|
| **"module not found"** | Verifica que `terraform/modules/api_gateway/` exista. Revisa `main.tf` línea del módulo. |
| **"Missing input variable"** | Ejecuta `terraform validate` para ver cuál falta. Agrega a `terraform.tfvars.example` o export `TF_VAR_*`. |
| **"Insufficient IAM permissions"** | Las credenciales de AWS no tienen permisos. Usa `aws sts get-caller-identity` para verificar. |
| **Lambda layer falla** | `scripts/deploy_mobile_api.sh` necesita `pip` instalado. Verifica `terraform/build/mobile_api_layer.zip`. |

### Airflow

| Problema | Solución |
|---|---|
| **DAGs no aparecen en la UI** | Espera 1-2 min, recarga la página. Si sigue: `docker compose logs airflow-scheduler \| grep minsa` → busca error. |
| **"ImportError: No module named dags.sensors"** | Falta `dags/sensors/__init__.py`. Verifica que exista (vacío). |
| **"ModuleNotFoundError: No module named 'sagemaker'"** | Correcto: boto3 en lugar de SDK. Verifica que no haya `from sagemaker import` en DAGs. |
| **Sensor timeout** | Normal con Redshift pausado. Aumenta timeout en Sensor (parámetro `timeout=`). |

### Streamlit

| Problema | Solución |
|---|---|
| **"GEMINI_API_KEY not configured"** | Agrega a `.env` (raíz): `GEMINI_API_KEY=AIzaSyD...`. Cierra y reabre Streamlit. |
| **"Cannot connect to Redshift"** | Verifica `RDS_HOST`, `RDS_USER`, `RDS_PASSWORD` en `.env`. Redshift Serverless quizá está pausado (espera 10 seg). |
| **Primera carga lenta** | Redshift se está reanudando. Reintenta. Las siguientes cargas (1 hora) usan caché. |
| **Gráficos vacíos** | Sin datos en las tablas de Gold. Corre primero los DAGs de ingesta (Bronze/Silver/Gold). |

### App móvil

| Problema | Solución |
|---|---|
| **"Cannot find EXPO_PUBLIC_API_URL"** | Verifica `mobile/.env`: debe tener `EXPO_PUBLIC_API_URL=https://...`. Cierra Expo y reinicia (`npx expo start`). |
| **Timeout en la app** | Redshift pausado o Lambda no responde. Espera 10 seg y reintenta. Revisa `terraform output api_gateway_url` es correcta. |
| **Push local no aparece** | Notificación requiere permisos en iOS/Android. Streamlit de pantalla = permisos otorgados; revisa settings del celular. |
| **"Error de red"** | Celular y PC no en misma Wi-Fi. Usa `npx expo start --tunnel` (más lento, funciona en cualquier red). |
| **QR no funciona** | Abre Expo Go manualmente, espera a que aparezca Expo Server en pantalla, toca la IP local (`exp://192.168.1.XXX`). |

---

## ✅ Checklist final

Antes de dar por completo el despliegue:

- [ ] **Gemini API key** obtenida y en `.env` (paso 0)
- [ ] **Terraform apply** completado sin errores (paso 1)
  - [ ] API Gateway URL capturada
  - [ ] Lambda móvil en AWS Console visible
- [ ] **Redshift** columna `meses_cobertura_pred` agregada (paso 2, solo si era antigua)
- [ ] **`.env` configurado** con las variables requeridas (paso 3)
  - [ ] `DIGEMID_UMBRAL_MESES`
  - [ ] `ANOMALY_SCORE_THRESHOLD`
  - [ ] `GEMINI_API_KEY`
- [ ] **Airflow reiniciado** y DAGs visibles sin errores (paso 4)
  - [ ] `minsa_ml_train_dag` aparece
  - [ ] `minsa_ml_infer_dag` aparece
  - [ ] Admin > Logs: sin `ImportError`
- [ ] **Streamlit instalado** y funcionando (paso 5)
  - [ ] Dashboard principal carga (aunque sin datos)
  - [ ] Predicciones ML vacío (normal antes de correr DAGs)
  - [ ] Simulador responde a interacciones
  - [ ] Botón "Analizar con IA" funciona (o error claro si falta GEMINI_API_KEY)
- [ ] **Móvil Expo** instalado y QR escaneado (paso 6)
  - [ ] Las 3 pantallas navegan sin crash
  - [ ] "Actualizar" en Alertas toca el API (timeout o datos son OK)
- [ ] **`minsa_ml_train_dag` completado** (paso 7a)
  - [ ] Email ✅ recibido con métricas
  - [ ] Airflow UI: 6/6 tareas en `success`
- [ ] **`minsa_ml_infer_dag` completado** (paso 7b)
  - [ ] Email ✅ recibido con resumen
  - [ ] SQL Redshift: conteos > 0 en las 3 tablas
- [ ] **Streamlit recargado** (paso 7d)
  - [ ] Predicciones ML: datos filtrados por modelo
  - [ ] Simulador: Gemini responde
- [ ] **Móvil end-to-end** (paso 7e)
  - [ ] Alertas actualiza sin timeout
  - [ ] Simulador: LIMA 50% → críticos + Gemini
  - [ ] Email recibido del simulador

---

## 📞 Soporte

Si algo no funciona:

1. **Errores de sintaxis Python:** copia la línea del error, búscala en el archivo con el editor. Verifica indentación.
2. **Errores de Terraform:** revisa `terraform validate` output.
3. **Errores de Airflow:** Admin > Logs, busca el DAG que falla.
4. **Errores de Streamlit:** la terminal dice dónde (file:line).
5. **Errores de Lambda/API:** `terraform output api_gateway_url` — llámalo manualmente con curl para ver el error.

**Contacto del equipo:** abre un *issue* en el repositorio.

---

## 📚 Documentación de referencia

- **PLAN.md** — Arquitectura y decisiones técnicas
- **src/streamlit/README.md** — Detalles de Streamlit
- **mobile/README.md** — Detalles de la app Expo
- **src/01_bronze/lambdas/mobile_api/handler.py** — Endpoints REST (comentarios en código)
- **dags/minsa_ml_train_dag.py** — DAG entrenamiento (comentarios en código)
- **dags/minsa_ml_infer_dag.py** — DAG inferencia (comentarios en código)

---

**🎉 ¡Listo!** Sigue este documento paso a paso y tendrás la infra completa funcionando.

**Última revisión:** 2026-07-01  
**Estado:** Activo
