<div align="center">

# MINSA — Sistema Distribuido de Datos y Machine Learning

**Sistema distribuido híbrido (AWS + nube privada en contenedores) para analizar y predecir la anemia y la desnutrición crónica infantil en el Perú.**

<p>
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker" />
  <img src="https://img.shields.io/badge/Kubernetes-Kustomize_+_HPA-326CE5?logo=kubernetes&logoColor=white" alt="Kubernetes" />
  <img src="https://img.shields.io/badge/RabbitMQ-Middleware_MOM-FF6600?logo=rabbitmq&logoColor=white" alt="RabbitMQ" />
  <img src="https://img.shields.io/badge/Consul-Servicio_de_nombres-F24C53?logo=consul&logoColor=white" alt="Consul" />
  <img src="https://img.shields.io/badge/Redis-Locks_y_caché-DC382D?logo=redis&logoColor=white" alt="Redis" />
  <img src="https://img.shields.io/badge/PostgreSQL-2PC-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL" />
  <img src="https://img.shields.io/badge/Python-FastAPI-3776AB?logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Node.js-WebSockets_+_RxJS-339933?logo=nodedotjs&logoColor=white" alt="Node.js" />
  <img src="https://img.shields.io/badge/AWS-Nube_pública-FF9900?logo=amazonaws&logoColor=white" alt="AWS" />
  <img src="https://img.shields.io/badge/Terraform-IaC-7B42BC?logo=terraform&logoColor=white" alt="Terraform" />
  <img src="https://img.shields.io/badge/Expo-React_Native-000020?logo=expo&logoColor=white" alt="Expo" />
  <img src="https://img.shields.io/badge/Streamlit-Dashboard-FF4B4B?logo=streamlit&logoColor=white" alt="Streamlit" />
</p>

*Proyecto final de Sistemas Distribuidos — UNMSM, FISI, sección 3, 2026-II*

</div>

---

## 📑 Contenido

1. [¿Qué es este proyecto?](#-qué-es-este-proyecto)
2. [¿Qué incluye?](#-qué-incluye)
3. [Arquitectura](#️-arquitectura)
4. [Requisitos](#-requisitos)
5. [Descargar el proyecto](#-descargar-el-proyecto)
6. [Encender el sistema](#-encender-el-sistema)
7. [Usar el sistema](#️-usar-el-sistema)
8. [Clientes opcionales: Streamlit, Airflow y Keycloak](#-clientes-opcionales-streamlit-airflow-y-keycloak)
9. [App móvil con Expo Go](#-app-móvil-con-expo-go)
10. [Demostraciones de los temas del curso](#-demostraciones-de-los-temas-del-curso)
11. [Kubernetes](#️-kubernetes)
12. [Pruebas automatizadas](#-pruebas-automatizadas)
13. [Apagar y limpiar](#️-apagar-y-limpiar)
14. [Solución de problemas](#-solución-de-problemas)
15. [Nube pública (AWS)](#️-nube-pública-aws)
16. [Estructura del repositorio](#-estructura-del-repositorio)
17. [Cobertura del sílabo, lo que falta y limitaciones](#-cobertura-del-sílabo-de-sistemas-distribuidos)
18. [Documentación adicional](#-documentación-adicional)
19. [Equipo](#-equipo)

---

## 🎯 ¿Qué es este proyecto?

Un sistema que automatiza el ciclo completo de los datos públicos de salud infantil del Perú. Descarga las fuentes abiertas del MINSA, SUSALUD y DIGEMID, las limpia y valida, las carga en un *data warehouse* con modelo estrella, entrena modelos de *machine learning* y publica los resultados en un dashboard web, una app móvil, Power BI y servicios web REST y SOAP.

El procesamiento sigue la **arquitectura Medallion** (Bronze → Silver → Gold → ML) y corre en **dos nubes con el mismo código de dominio** (`src/`):

| | Nube pública (AWS) | Nube privada (contenedores, en tu PC) |
|---|---|---|
| Coordinación | Airflow **orquesta** Lambdas y Batch | Microservicios **coreografiados** por eventos en RabbitMQ |
| Datos | S3 + Redshift Serverless | SeaweedFS (API compatible con S3) + PostgreSQL |
| Garantías | Reintentos de Airflow | Outbox transaccional, commit en dos fases (2PC), lock distribuido, dead-letter |
| Interfaces | API Gateway + Lambda | REST/XML (FastAPI), SOAP/WSDL, WebSocket (Node.js + RxJS), Consul |
| Despliegue | Terraform | Docker Compose y Kubernetes (Kustomize, HPA) |

**La nube privada no necesita una cuenta de AWS**: se levanta entera en tu computadora con Docker. Es la forma recomendada de probar el proyecto, y la que describe esta guía.

### Problemáticas que analiza (ENDES 2024)

| Problemática | Regiones críticas |
|:---|:---|
| 🩸 **Anemia infantil** | Puno, Loreto, Apurímac, Moquegua |
| 🍽️ **Desnutrición crónica infantil (DCI)** | Huancavelica, Cajamarca, Amazonas |
| 📦 **Logística hospitalaria** | Stock de micronutrientes (hierro, ácido fólico, zinc, vitamina A) en los establecimientos de salud (DIGEMID) |

---

## 📦 ¿Qué incluye?

### Fuentes de datos (públicas)
- **SIEN-HIS:** tamizajes de hemoglobina y antropometría de niños menores de 5 años.
- **RENIPRESS:** padrón de establecimientos de salud.
- **CIE-10:** catálogo de diagnósticos.
- **DIGEMID:** stock mensual de medicamentos por establecimiento (unos 9 GB en total; la demo usa una muestra).

### Componentes de la nube privada

| Componente | Tecnología | Función |
|---|---|---|
| `ingest-worker` | Python | Capa Bronze: descarga las fuentes y las guarda en el almacén de objetos |
| `silver-worker` (×N) | Python | Capa Silver: limpieza, quality gate y *map-reduce* distribuido de DIGEMID |
| `gold-loader` (×N) | Python | Capa Gold: carga al DWH con commit en dos fases y lock distribuido |
| `ml-worker` | Python, scikit-learn | Entrena e infiere los modelos; atiende el simulador por RPC sobre AMQP |
| `api-service` | FastAPI | API REST (JSON y XML validado con XSD), OpenAPI, caché Redis |
| `soap-service` | Python, lxml | Servicio SOAP 1.1 con WSDL |
| `realtime-gateway` | Node.js, `ws`, RxJS | Envía en vivo los eventos del pipeline y las alertas por WebSocket |
| `gateway` | nginx | Punto de entrada único: `/api`, `/soap`, `/ws`, `/ws-demo` |
| `rabbitmq` | RabbitMQ 3 | Middleware de mensajería: comandos, eventos, reintentos y dead-letter |
| `consul` | Consul | Servicio de nombres: búsqueda por nombre (páginas blancas) y por capacidad (páginas amarillas) |
| `redis` | Redis 7 | Locks distribuidos, contadores del scatter-gather y caché |
| `postgres-dw` | PostgreSQL | *Data warehouse* (modelo estrella y tablas de predicciones) |
| `postgres-catalog` | PostgreSQL | Estado de las corridas, outbox, idempotencia y log de decisiones del 2PC |
| `seaweedfs` | SeaweedFS | Almacén de objetos distribuido con API S3 (reemplaza a Amazon S3) |

### Clientes
- **Dashboard web en Streamlit:** indicadores de anemia, stock de DIGEMID, predicciones, simulador y la vista *Pipeline distribuido*.
- **App móvil** (Expo / React Native): alertas de stock, simulador y predicciones, con alertas en vivo por WebSocket.
- **Página `ws-demo`:** línea de tiempo del pipeline en tiempo real.
- **Power BI:** reportes en `power_bi/`, que se conectan al DWH.
- **Airflow:** DAG que lanza una corrida y espera a que termine (orquestación sobre la coreografía).

### Modelos de machine learning

| Modelo | Qué responde | Cómo se valida |
|---|---|---|
| **Riesgo de anemia** | ¿A qué niños tamizar primero, antes de la prueba de hemoglobina? | ROC AUC 0.73 · recall 80% · lift 2.8× en el decil superior |
| **Cobertura DIGEMID (t+1)** | ¿Qué establecimientos se quedan sin hierro el mes siguiente? | Split temporal contra un baseline de persistencia |
| **Anomalías de stock** | ¿Dónde hay mermas inusuales que auditar? | Recall sobre anomalías sintéticas inyectadas |

> Las métricas son deliberadamente modestas y reales: una versión anterior reportaba 99.4% de exactitud por **fuga de datos**. Ver [docs/MACHINE_LEARNING.md](docs/MACHINE_LEARNING.md).

---

## 🏗️ Arquitectura

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagramas/arquitectura-dark.png" />
  <img src="docs/diagramas/arquitectura.png" alt="Diagrama de arquitectura: clientes, nube privada en Docker/Kubernetes y AWS" />
</picture>

*Versión interactiva: [docs/diagramas/arquitectura.html](docs/diagramas/arquitectura.html). Debajo, el mismo flujo de la nube privada en Mermaid.*

```mermaid
flowchart TB
  subgraph Clientes
    ST["Streamlit :8501"]
    APP["App móvil (Expo Go)"]
    WSD["ws-demo"]
    PBI["Power BI"]
    AF["Airflow :8082"]
  end

  GW["gateway nginx :80<br/>/api · /soap · /ws · /ws-demo"]
  ST --> GW
  APP --> GW
  WSD --> GW
  AF --> API

  GW --> API["api-service<br/>REST · XML"]
  GW --> SOAP["soap-service<br/>SOAP · WSDL"]
  GW --> RT["realtime-gateway<br/>WebSocket · RxJS"]

  API -- "comandos / RPC" --> MQ{{"RabbitMQ<br/>minsa.commands · minsa.events · dead-letter"}}
  MQ --> ING["ingest-worker"]
  MQ --> SIL["silver-worker ×N"]
  MQ --> GOLD["gold-loader ×N"]
  MQ --> ML["ml-worker"]
  MQ -- "eventos" --> RT

  ING --> S3[("SeaweedFS<br/>API S3")]
  SIL --> S3
  ML --> S3
  GOLD -- "2PC" --> DW[("PostgreSQL DWH")]
  GOLD -- "2PC" --> CAT[("PostgreSQL catálogo")]
  GOLD -. "lock" .-> R[("Redis")]
  SIL -. "scatter-gather" .-> R
  PBI --> DW
  ST --> DW

  CON["Consul<br/>servicio de nombres"] -. "registro y descubrimiento" .- API
  CON -.- SOAP
  CON -.- RT
```

**Flujo de una corrida**, coreografiado por eventos:

1. `POST /api/v1/pipeline/runs` publica `ingest.request.<fuente>`.
2. Ingesta → `bronze.completed.<fuente>`.
3. Silver → `silver.completed.<dataset>` (DIGEMID se reparte en particiones entre los workers).
4. Gold, cuando se cumplen sus dependencias → `gold.loaded.<tabla>`.
5. ML → `ml.completed.<modelo>`.
6. Alertas → `alert.stock.critical`, que llegan en vivo a la web y al celular.

Todos los eventos usan un sobre al estilo CloudEvents (`event_id`, `type`, `run_id`, `correlation_id`, `occurred_at`, `payload`) validado con JSON Schema (`contracts/`). El detalle técnico de cada mecanismo está en [docs/SISTEMAS_DISTRIBUIDOS.md](docs/SISTEMAS_DISTRIBUIDOS.md).

---

## 🧰 Requisitos

| Herramienta | ¿Para qué? | ¿Obligatoria? |
|---|---|---|
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) con **al menos 8 GB de RAM** asignados | Levantar la nube privada | ✅ Sí |
| [Git](https://git-scm.com/downloads) | Descargar el proyecto. En Windows incluye **Git Bash**, necesario para los scripts `.sh` | ✅ Sí |
| Conexión a internet | La primera corrida descarga los datos de las fuentes públicas | ✅ Sí |
| Python 3.11 | Pruebas automatizadas y cliente SOAP de ejemplo | Opcional |
| Node.js **22.13 o superior** | App móvil (Expo SDK 58 / React Native 0.88 lo exigen; con Node 20 `yarn install` falla) | Opcional |
| Node.js 20 o superior | Pruebas del `realtime-gateway` | Opcional |
| Expo Go en el celular | Abrir la app móvil | Opcional |

> **Windows:** ejecuta los comandos de esta guía en **Git Bash**, abierto en la carpeta del proyecto. Los comandos `docker compose` también funcionan en PowerShell, pero los scripts `.sh` necesitan Git Bash.

---

## 📥 Descargar el proyecto

```bash
git clone https://github.com/joseGtz16/Proyecto-SD-MINSA.git
cd Proyecto-SD-MINSA
```

También puedes descargarlo como ZIP desde GitHub (**Code → Download ZIP**) y descomprimirlo.

No hace falta crear ningún archivo `.env` para la nube privada: todos los valores tienen un valor por defecto pensado para la demo.

---

## 🔌 Encender el sistema

### 1. Abre Docker Desktop
Espera a que diga **"Engine running"**.

### 2. Levanta la nube privada

```bash
docker compose -f compose.private-cloud.yaml up -d --build
```

- Construye las imágenes y levanta **14 servicios** (15 contenedores: `gold-loader` arranca con dos réplicas y `silver-worker` con una, para gastar menos RAM; `SILVER_REPLICAS=4` o `./scripts/demo_private_cloud.sh scale 4` lo escalan).
- La **primera vez tarda varios minutos** por la descarga y construcción de las imágenes. Las siguientes, segundos.

### 3. Comprueba que todo está arriba

```bash
docker compose -f compose.private-cloud.yaml ps
```

Todos los servicios deben estar en estado `running`, y la infraestructura (PostgreSQL, RabbitMQ, Redis) en `healthy`. Luego abre en el navegador:

| Interfaz | Dirección | Credenciales |
|---|---|---|
| Línea de tiempo en vivo (WebSocket) | http://localhost/ws-demo/ | — |
| API REST (Swagger / OpenAPI) | http://localhost/api/docs | — |
| WSDL del servicio SOAP | http://localhost/soap?wsdl | — |
| RabbitMQ (colas y exchanges) | http://localhost:15672 | `minsa` / `minsa` |
| Consul (servicios registrados) | http://localhost:8500 | — |
| SeaweedFS (explorador de archivos) | http://localhost:8888 | — |
| DWH PostgreSQL (Power BI, DBeaver) | `localhost:5434`, base `minsa_dw` | `minsa` / `minsa` |
| Catálogo PostgreSQL | `localhost:5435`, base `minsa_catalog` | `minsa` / `minsa` |

Si en Consul ves los servicios en verde y Swagger carga, el sistema está listo.

> **Red:** por seguridad, todos los puertos de servicio (bases de datos, RabbitMQ, Consul, SeaweedFS, API directa…) se publican **solo en `127.0.0.1`**; el único punto de entrada para la red local es el gateway (puerto 80, el que usa la app móvil). Si necesitas abrirlos (p. ej. DBeaver desde otra PC): `BIND_ADDR=0.0.0.0 docker compose -f compose.private-cloud.yaml up -d`. La demo del 2PC con caída simulada del coordinador (`fail_point`) está habilitada por defecto en este compose (`ENABLE_FAULT_INJECTION=true`) y **desactivada** en Kubernetes.

---

## ▶️ Usar el sistema

### Lanzar una corrida del pipeline

Deja abierta http://localhost/ws-demo/ y, en Git Bash:

```bash
./scripts/demo_private_cloud.sh run                 # 13 pasos: bronze → silver → gold
WITH_ML=true ./scripts/demo_private_cloud.sh run    # 16 pasos: incluye entrenamiento e inferencia de ML
```

- En `ws-demo` verás avanzar cada etapa en tiempo real.
- La terminal termina con `estado: completed {'completed': 13}`, o 16 con ML.
- En **modo muestra** (el de por defecto) una corrida tarda unos minutos.

Sin Git Bash, desde PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost/api/v1/pipeline/runs -ContentType "application/json" -Body '{"with_ml": true}'
Invoke-RestMethod http://localhost/api/v1/pipeline/runs/<run_id>     # estado de la corrida
```

### Consultar los resultados

| Qué | Cómo |
|---|---|
| Periodos disponibles (JSON) | http://localhost/api/v1/periodos |
| Alertas de stock (JSON) | http://localhost/api/v1/alertas |
| Alertas en XML | `curl -H "Accept: application/xml" http://localhost/api/v1/alertas` |
| Servicios registrados en Consul | http://localhost/api/v1/services |
| Cliente SOAP de ejemplo | `python scripts/soap_client_demo.py` (requiere `pip install zeep`) |
| Tablas del DWH | Conéctate a `localhost:5434` con DBeaver o Power BI |

---

## 🧩 Clientes opcionales: Streamlit, Airflow y Keycloak

Van en perfiles aparte para no consumir RAM si no los necesitas.

### Dashboard web (Streamlit)

```bash
docker compose -f compose.private-cloud.yaml --profile bi up -d
```

Abre **http://localhost:8501**. La primera vez tarda alrededor de un minuto, mientras instala dependencias. Tiene dashboards de anemia, stock, predicciones y simulador, y una vista **Pipeline distribuido** desde la que puedes lanzar corridas (con o sin ML) y seguirlas en vivo.

> Los dashboards muestran datos después de que termine al menos una corrida. Si están vacíos, lanza una desde la vista *Pipeline distribuido*.

### Airflow

```bash
docker compose -f compose.private-cloud.yaml --profile airflow up -d
docker compose -f compose.private-cloud.yaml logs airflow | grep -i password    # contraseña de admin
```

Abre **http://localhost:8082** con el usuario `admin` y la contraseña que aparece en los logs. Activa y ejecuta el DAG `minsa_event_pipeline_dag`: publica una corrida en la API y espera con un sensor a que termine.

### Seguridad OIDC (Keycloak, equivalente local de Okta)

```bash
AUTH_ENABLED=true docker compose -f compose.private-cloud.yaml --profile auth up -d
```

| Dato | Valor |
|---|---|
| Consola de Keycloak | http://localhost:8081 (`admin` / `admin`) |
| Realm | `minsa` |
| Usuarios de demo | `operador` / `operador` (puede lanzar corridas) · `analista` / `analista` (consultas y simulador, sin lanzar corridas) |

Con `AUTH_ENABLED=true`, la API, el WebSocket y Airflow exigen un token JWT. Cómo obtenerlo con `curl`: [docs/SISTEMAS_DISTRIBUIDOS.md](docs/SISTEMAS_DISTRIBUIDOS.md).

---

## 📱 App móvil con Expo Go

La app usa **Expo SDK 58**. Necesitas **Node.js** en la PC y **Expo Go** en el celular, en una versión que soporte SDK 58. Expo Go muestra la SDK soportada en *Settings*.

### 1. Configura la dirección de la PC
El celular no puede usar `localhost`: necesita la IP de tu PC en la Wi-Fi. Búscala con `ipconfig` (Windows) o `ifconfig` (macOS/Linux) y crea `mobile/.env`:

```env
EXPO_PUBLIC_API_URL=http://<IP-de-tu-PC>/api/v1
EXPO_PUBLIC_WS_URL=ws://<IP-de-tu-PC>/ws
```

Para comprobarlo, abre en el navegador del celular `http://<IP-de-tu-PC>/api/v1/periodos`: debe mostrar un JSON.

### 2. Inicia sesión en Expo
En **iPhone**, Expo Go exige una cuenta de Expo (gratuita, en [expo.dev](https://expo.dev/signup)). Hay que iniciar sesión con la **misma cuenta** en el celular y en la PC:

```bash
cd mobile
npm install            # o: npx yarn install
npx expo login
```

### 3. Arranca la app

```bash
npx expo start --tunnel ngrok
```

Espera a que diga **"Tunnel ready"** y escanea el código QR. En iPhone, con la app **Cámara**; en Android, desde Expo Go.

- `--tunnel ngrok` hace que funcione aunque la Wi-Fi o el firewall bloqueen la conexión entre el celular y la PC.
- En una red doméstica sin firewall basta con `npx expo start`.

> El proyecto de Expo está asociado a la cuenta del equipo (`owner` en `mobile/app.json`). Si al abrirlo con tu cuenta aparece un error de permisos, pide que te inviten al equipo en expo.dev, o cambia `owner` y `extra.eas.projectId` por los de tu cuenta.

Para compilar un APK instalable: [mobile/README.md](mobile/README.md).

---

## 🎓 Demostraciones de los temas del curso

Con el sistema levantado, cada comando demuestra un tema del sílabo:

```bash
./scripts/demo_private_cloud.sh scale 4             # escalabilidad: 4 workers se reparten las particiones (competing consumers)
./scripts/demo_private_cloud.sh 2pc after_prepare   # transacciones: el coordinador 2PC "muere" y la recuperación resuelve
./scripts/demo_private_cloud.sh 2pc after_decision  #   …la misma caída, pero después de registrar la decisión
./scripts/demo_private_cloud.sh dlq                 # tolerancia a fallos: un mensaje inválido acaba en la cola dead-letter
./scripts/demo_private_cloud.sh naming              # servicio de nombres: páginas blancas y amarillas en Consul
./scripts/demo_private_cloud.sh formats             # servicios web: JSON, XML validado con XSD, WSDL y SOAP
python scripts/soap_client_demo.py                  # cliente SOAP externo (zeep)
```

Qué debes observar en cada demo y por qué funciona: sección 6 y guion de exposición en [docs/SISTEMAS_DISTRIBUIDOS.md](docs/SISTEMAS_DISTRIBUIDOS.md).

---

## ☸️ Kubernetes

Probado con el Kubernetes de Docker Desktop (*Settings → Kubernetes → Enable*, modo kubeadm).

```bash
docker compose -f compose.private-cloud.yaml stop     # libera RAM; los datos se conservan
./scripts/k8s_up.sh                                   # aplica k8s/ (instala metrics-server si falta)
kubectl -n minsa get pods                             # espera a que todos estén Ready
kubectl -n minsa port-forward svc/api-service 8000:8000 &
API=http://localhost:8000 ./scripts/demo_private_cloud.sh run
kubectl -n minsa get hpa -w                           # el autoescalado de silver-worker sube y baja durante la corrida
./scripts/k8s_up.sh down                              # elimina el namespace minsa
```

Incluye StatefulSets para los datos, Deployments para los servicios, Services con DNS interno, ConfigMap/Secret y un HPA (de 2 a 6 réplicas de `silver-worker`).

---

## 🧪 Pruebas automatizadas

```bash
pip install -r requirements-dev.txt
pytest tests/unit                                    # 66 pruebas; no necesitan Docker
pytest tests/integration                             # 12 pruebas contra la nube privada levantada
cd services/realtime-gateway && npm ci && npm test   # 4 pruebas de Node.js
```

- Las unitarias cubren contratos de eventos, traducción del DDL, grafo del pipeline, XML/XSD, SOAP, el coordinador 2PC (incluidas sus carreras con la recuperación), locks, mensajería y autenticación.
- La prueba de integración de OIDC se omite (*skipped*) si Keycloak no está levantado.
- El CI de GitHub Actions (`.github/workflows/ci.yml`) ejecuta lo mismo en cada push: ruff, pytest, pruebas de Node, validación del compose y de Kustomize, y build de imágenes.

---

## ⏹️ Apagar y limpiar

```bash
docker compose -f compose.private-cloud.yaml --profile bi --profile airflow --profile auth down      # apaga; conserva los datos
docker compose -f compose.private-cloud.yaml --profile bi --profile airflow --profile auth down -v   # apaga y BORRA los datos
```

Al volver a encender con `up -d`, los datos siguen ahí, salvo que hayas usado `-v`.

---

## 🩺 Solución de problemas

| Síntoma | Causa probable y solución |
|---|---|
| `localhost` no carga o el puerto 80 está ocupado | Otro programa usa el puerto 80. Levanta con `GATEWAY_PORT=8080 docker compose -f compose.private-cloud.yaml up -d` y usa `http://localhost:8080` |
| Un contenedor se reinicia o queda en `exited` | Revisa sus logs: `docker compose -f compose.private-cloud.yaml logs -f <servicio>` |
| Todo va muy lento o se cierran contenedores | Falta RAM. Asigna 8 GB o más en *Docker Desktop → Settings → Resources* y no levantes todos los perfiles a la vez |
| La corrida queda en `failed` | Mira los logs de `ingest-worker` y `silver-worker`. Suele ser una caída temporal de una fuente pública; vuelve a lanzarla |
| `localhost:8501` dice *failed to load page* | Streamlit no está levantado: `docker compose -f compose.private-cloud.yaml --profile bi up -d` |
| `./scripts/...sh` no funciona en Windows | Ejecútalo en **Git Bash**, no en PowerShell ni en CMD |
| Expo Go: *"incompatible with this version"* | Tu Expo Go soporta otra SDK. La app usa SDK 58 |
| Expo Go: *"request timed out"* | El celular no llega a la PC. Usa `npx expo start --tunnel ngrok` |
| Expo Go: *"You need to be signed in"* | Inicia sesión con la misma cuenta en Expo Go y con `npx expo login` |
| La app abre pero no muestra datos | Revisa la IP de `mobile/.env`. Si cambiaste de Wi-Fi, la IP cambió |
| Keycloak y Expo chocan en el puerto 8081 | No levantes el perfil `auth` mientras usas Expo |

---

## ☁️ Nube pública (AWS)

El despliegue original en AWS (S3, Lambda, Batch/Fargate, Redshift Serverless, Airflow en EC2 y API Gateway) sigue en el repositorio y usa el mismo código de dominio. **Genera costos en tu cuenta de AWS**, así que no es necesario para probar el proyecto.

```bash
cp .env.example .env            # credenciales AWS, bucket y Redshift
cd terraform && cp terraform.tfvars.example terraform.tfvars && terraform init && terraform apply
```

- **Plan de despliegue híbrido** (costos, credenciales, IAM, prerrequisitos, paso a paso y apagado): [docs/PLAN_DESPLIEGUE.md](docs/PLAN_DESPLIEGUE.md).
- Guía completa: [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md).
- Airflow híbrido en local: [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md).
- Arquitectura en AWS: [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).
- Sincronización entre nubes (SeaweedFS ↔ S3): `scripts/hybrid_sync.sh`.

---

## 📂 Estructura del repositorio

```text
├── services/                    # Nube privada: microservicios
│   ├── common/minsa_dist/       #   Librería compartida: mensajería, nombres, 2PC, outbox, locks, contratos, S3
│   ├── ingest-worker/ · silver-worker/ · gold-loader/ · ml-worker/
│   ├── api-service/ · soap-service/
│   ├── realtime-gateway/        #   Node.js: WebSocket + RxJS (con página ws-demo)
│   └── python.Dockerfile        #   Imagen única para los servicios Python
├── compose.private-cloud.yaml   # Nube privada completa (Docker Compose)
├── k8s/                         # Manifiestos Kubernetes (Kustomize: base + overlays/dev + addons)
├── deploy/private-cloud/        # Configuración de SeaweedFS, Keycloak (realm) y AWS CLI local
├── nginx/                       # Gateway de la nube privada y proxy de Airflow en AWS
├── contracts/                   # JSON Schema (eventos), XSD (XML) y WSDL (SOAP)
├── sql/ddl/                     # Modelo estrella (Redshift; se traduce a PostgreSQL en la nube privada)
├── sql/catalog/                 # Catálogo: corridas, outbox, idempotencia, log del 2PC
├── src/                         # Código de dominio, el mismo en las dos nubes
│   ├── 01_bronze/               #   Fuentes de ingesta y Lambdas
│   ├── 02_silver/               #   Limpieza y quality gates
│   ├── 03_gold/                 #   Cargas al DWH
│   ├── ml/                      #   Entrenamiento e inferencia
│   ├── alerts/                  #   Alertas por correo (AWS SES)
│   └── streamlit/               #   Dashboard web
├── dags/                        # DAGs de Airflow (AWS y nube privada)
├── mobile/                      # App móvil (Expo SDK 58, React Native)
├── power_bi/                    # Reportes de Power BI (.pbix)
├── terraform/                   # Infraestructura como código de AWS
├── scripts/                     # Demos, Kubernetes, sincronización híbrida y despliegue
├── tests/                       # Pruebas unitarias y de integración
├── docs/                        # Documentación detallada y evidencias
├── requirements-dev.txt         # Dependencias para pruebas y linter
└── .github/workflows/           # CI/CD (GitHub Actions)
```

---

## 🎓 Cobertura del sílabo de Sistemas Distribuidos

Contraste del proyecto con el sílabo del curso (unidades, semanas y laboratorios). Cada tema marcado como cubierto se puede demostrar ejecutando el sistema; el detalle está en [docs/SISTEMAS_DISTRIBUIDOS.md](docs/SISTEMAS_DISTRIBUIDOS.md).

| Sílabo | Tema | Estado | Dónde está |
|:---|:---|:---:|:---|
| U1 · sem. 1-2 | Características, transparencias, arquitectura | ✅ | Mismo código de dominio en AWS y en la nube privada; `minsa_dist/storage.py`, `AWS_ENDPOINT_URL_S3` |
| U1 · sem. 3-5 | Cloud computing (IaaS, PaaS, FaaS, CaaS), nube privada, pública e híbrida | ✅ | `terraform/` (AWS) · `compose.private-cloud.yaml` y `k8s/` (privada) · `scripts/hybrid_sync.sh` |
| U2 · sem. 6 | Comunicación entre procesos | ✅ | REST, SOAP, colas AMQP, pub/sub, RPC sobre AMQP y WebSocket (`minsa_dist/messaging.py`) |
| U2 · sem. 7 | Servicios de nombres: páginas blancas y amarillas, DNS | ✅ | Consul (búsqueda por nombre y por etiquetas, health checks, re-registro), DNS de Docker y CoreDNS |
| U2 · sem. 7 | X.500, LDAP, JNDI | ⚠️ | Solo marco teórico; no hay un directorio LDAP ni JNDI implementado |
| U3 · sem. 9 | Transacciones distribuidas, ACID | ✅ | Commit en dos fases real entre dos PostgreSQL con recuperación (`two_phase.py`), saga, outbox, lock distribuido |
| U3 · sem. 10 | NoSQL y Big Data | ✅ | Redis (clave-valor), SeaweedFS (objetos), scatter-gather/map-reduce de DIGEMID |
| U4 · sem. 11 | Middleware, MOM, servidores MQ | ✅ | RabbitMQ: exchanges de comandos, eventos y dead-letter; reintentos con TTL; confirmaciones |
| U4 · sem. 12 | Web de tiempo real, WebSockets | ✅ | `services/realtime-gateway` (Node.js + `ws` + RxJS) |
| U4 · sem. 13 | Microservicios frente al monolito | ✅ | Lambda `mobile_api` descompuesta en `api-service`, `soap-service`, RPC en `ml-worker` y notificaciones por eventos |
| U5 · sem. 14 | Servicios web SOAP y REST, XML y JSON | ✅ | FastAPI (OpenAPI, XML validado con XSD), SOAP 1.1 + WSDL, contratos JSON Schema (`contracts/`) |
| U5 · sem. 15 | Contenedores: Docker y Kubernetes | ✅ | Imágenes Docker, Kustomize, StatefulSets, HPA; verificado en un clúster real |
| Lab. a | ReactiveX | ✅ | `realtime-gateway/streams.js` (`groupBy`, `bufferTime`, `scan`, `sampleTime`) |
| Lab. b | Aplicación web sobre cloud (Google App Engine y AWS) | ⚠️ | Solo AWS |
| Lab. c | Aplicaciones móviles con React Native | ✅ | `mobile/` (Expo) con alertas push por WebSocket |
| Lab. d | Integración Angular y Spring | ❌ | No cubierto |
| Lab. e | Python para comunicaciones | ✅ | Todos los workers (pika/AMQP, HTTP, SOAP con lxml y zeep) |
| Lab. f | Seguridad basada en Okta | ✅ | OIDC/JWT con Keycloak, intercambiable por Okta; RBAC y OAuth2 client credentials |
| Lab. g | WebSockets en Java y Node.js | ⚠️ | Solo Node.js |
| Lab. h | Aplicación IoT completa en AWS | ❌ | No cubierto |

**Verificación:** 66 pruebas unitarias en Python, 4 en Node.js y 12 de integración contra el sistema levantado; corridas completas de 13 y 16 pasos en Docker Compose y en Kubernetes; caídas reales del coordinador 2PC; autoescalado de 2 a 6 réplicas; pruebas en un navegador real.

### Lo que falta

- **X.500, LDAP y JNDI** (semana 7): el servicio de nombres se implementó con Consul y DNS. Una extensión natural sería un directorio OpenLDAP federado con Keycloak.
- **Java** (labs d y g): todos los servicios están en Python y Node.js; no hay un componente Spring ni un cliente WebSocket en Java.
- **Google App Engine** (lab b) e **IoT en AWS** (lab h): fuera del alcance del caso de estudio.
- **Base NoSQL documental o columnar** (semana 10): se usan Redis y un almacén de objetos, pero no MongoDB, Cassandra ni similares.

### Limitaciones conocidas

- **Modo muestra:** para que una demostración tome minutos, la nube privada descarga un recurso de SIEN y dos periodos por dos regiones de DIGEMID (`SAMPLE_MODE=true`). Con `SAMPLE_MODE=false` descarga el volumen completo (varios GB).
- **Puntos únicos de fallo:** RabbitMQ, Consul, Redis y cada PostgreSQL corren con una sola instancia; Consul en modo desarrollo guarda su estado en memoria.
- **Lock distribuido:** el *fencing token* se emite y se registra, pero el recurso protegido no lo valida.
- **2PC solo en la nube privada:** Redshift no admite `PREPARE TRANSACTION`; en AWS la carga usa commits locales y compensación (saga).
- **Kubernetes:** verificado en un clúster de un solo nodo (Docker Desktop), no en un clúster multinodo ni administrado.
- **Credenciales de demostración** en los archivos de configuración (`minsa/minsa`, `admin/admin`, secreto de la cuenta de servicio de Airflow); no aptas para producción.
- **Sincronización híbrida:** `scripts/hybrid_sync.sh` está implementado, pero no se ejecutó contra la cuenta de AWS para no generar costos.

---

## 📚 Documentación adicional

| Documento | Contenido |
| :--- | :--- |
| 🛰️ **[Sistemas Distribuidos](docs/SISTEMAS_DISTRIBUIDOS.md)** | Diseño completo: nube híbrida, RabbitMQ, Consul, 2PC, scatter-gather, REST/SOAP/WebSocket, Kubernetes, evidencias y guion de exposición |
| 🏛️ **[Arquitectura en AWS](docs/ARQUITECTURA.md)** | Componentes de la nube pública y flujo de datos del pipeline original |
| 🤖 **[Machine Learning](docs/MACHINE_LEARNING.md)** | Modelos, validación y cómo se eliminó la fuga de datos |
| 💻 **[Entorno local de Airflow](docs/LOCAL_SETUP.md)** | Airflow híbrido contra AWS |
| 🚀 **[Configuraci?n AWS con .env](docs/AWS_ENV.md) ? [Despliegue en AWS](docs/DESPLIEGUE.md)** | Terraform paso a paso |
| 🧭 **[Plan de despliegue híbrido](docs/PLAN_DESPLIEGUE.md)** | AWS + nube privada en una VM: costos, credenciales, perfiles IAM, prerrequisitos y apagado |
| 🗺️ **[Diagrama de arquitectura](docs/diagramas/arquitectura.html)** | Diagrama con logos de toda la solución (también en PNG) |
| ⚙️ **[CI/CD](docs/GITHUB_ACTIONS_CONFIG.md)** | Workflows de GitHub Actions y secretos necesarios |
| 📱 **[App móvil — referencia técnica](docs/APP_MOVIL.md)** | Pantallas, contrato de la API y notificaciones |
| 🔧 **[App móvil — compilar el APK](mobile/README.md)** | Generar el APK con EAS |
| 📊 **[Dashboard Streamlit](src/streamlit/README.md)** | Portal analítico con IA (Gemini) |

### CI/CD (GitHub Actions)

| Workflow | Disparador | Acción |
|:---|:---|:---|
| 🧪 `ci.yml` | Push a cualquier rama y pull request hacia `main` | Ruff, pruebas unitarias (pytest y Node), validación del compose y de Kustomize, build de imágenes y `terraform validate` |
| 🏗️ `deploy_infra.yml` | Cambios en `terraform/**` o en las Lambdas | Plan de Terraform, análisis con Checkov y `apply` en `main` (requiere secretos de AWS) |
| 🐘 `deploy_airflow.yml` | Push a `main` con cambios en `src/`, `dags/`, `sql/` o `scripts/` | Imagen hacia Amazon ECR y despliegue en EC2 (requiere secretos de AWS) |

> Los dos workflows de despliegue necesitan los secretos de AWS configurados en el repositorio (ver [docs/GITHUB_ACTIONS_CONFIG.md](docs/GITHUB_ACTIONS_CONFIG.md)). Sin ellos fallan; si no vas a desplegar en AWS, desactívalos en *Actions → (workflow) → ⋯ → Disable workflow*. `ci.yml` funciona sin configurar nada.

---

## 👥 Equipo

Proyecto iniciado en el curso de **Inteligencia de Negocios (Grupo 5)** y extendido como **proyecto final de Sistemas Distribuidos** (UNMSM – FISI, sección 3, 2026-II, docente Rubén Alexander Gil Calvo).

| Integrantes |
|:---|
| Barrera Estrella, Anthony |
| Fernández Díaz, Malco Enrique Junior |
| Gonzales, Adrian |
| Gutiérrez Yachachin, José Emanuel |
| Salas Echenique, Andre |

<div align="center">

---

*Universidad Nacional Mayor de San Marcos — Facultad de Ingeniería de Sistemas e Informática*

</div>
