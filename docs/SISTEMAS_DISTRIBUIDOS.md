# MINSA Anemia como sistema distribuido

Proyecto final del curso **Sistemas Distribuidos (201230803, plan 2023), UNMSM – FISI, sección 3, 2026-II**.

Este documento explica cómo el pipeline de datos de anemia y desnutrición crónica infantil (MINSA, SUSALUD, DIGEMID) se convirtió en un **sistema distribuido híbrido**. Cada tema del sílabo corresponde a un componente que se puede demostrar con un comando.

- [1. Visión general](#1-visión-general)
- [2. Mapa sílabo → componente → demostración](#2-mapa-sílabo--componente--demostración)
- [3. Arquitectura](#3-arquitectura)
- [4. Mecanismos distribuidos en detalle](#4-mecanismos-distribuidos-en-detalle)
- [5. Decisiones y trade-offs](#5-decisiones-y-trade-offs)
- [6. Cómo ejecutarlo](#6-cómo-ejecutarlo)
- [7. Guion de la exposición](#7-guion-de-la-exposición)
- [8. Pruebas](#8-pruebas)
- [9. Estructura del repositorio](#9-estructura-del-repositorio)

---

## 1. Visión general

| | Nube pública (AWS) | Nube privada (contenedores) |
|---|---|---|
| Almacenamiento de objetos | Amazon S3 | SeaweedFS (API S3) |
| Data warehouse | Redshift Serverless | PostgreSQL 16 |
| Ingesta | 4 AWS Lambda | `ingest-worker` |
| Transformación | AWS Batch / Fargate | `silver-worker` × N (scatter-gather) |
| Carga Gold | Airflow en EC2 (secuencial) | `gold-loader` × N (lock distribuido + 2PC) |
| Coordinación | Airflow, que **orquesta** | Eventos en RabbitMQ (**coreografía**) |
| API | API Gateway + Lambda monolítica | `api-service` (REST), `soap-service` (SOAP), `realtime-gateway` (WebSocket) |
| Nombres | DNS de AWS | Consul + DNS de Docker/Kubernetes |
| Infraestructura como código | Terraform | `compose.private-cloud.yaml` y `k8s/` (Kustomize) |

**El código de dominio de `src/` es el mismo en las dos nubes.** Los scripts Bronze, Silver, Gold y ML no saben si escriben en S3 o en SeaweedFS, ni si cargan en Redshift o en PostgreSQL. La diferencia está solo en la configuración:

- `AWS_ENDPOINT_URL_S3` apunta a SeaweedFS.
- `AWS_CONFIG_FILE` fija `addressing_style = path`.
- `DW_*` apunta a PostgreSQL.
- `DEPLOY_TARGET=private` omite Secrets Manager.

Esto es **transparencia de acceso y de ubicación** en la práctica.

`scripts/hybrid_sync.sh` conecta las dos nubes y forma la **nube híbrida**: siembra la nube privada con datos de AWS y publica hacia AWS los resultados locales. Funciona con un solo cliente porque los dos extremos hablan la misma API S3.

---

## 2. Mapa sílabo → componente → demostración

| Sem. | Tema del sílabo | Dónde está | Cómo se demuestra |
|---|---|---|---|
| 1-2 | Características y **transparencias** | `services/common/minsa_dist/storage.py`, `deploy/private-cloud/aws/config`, `gold_common.py` (`DEPLOY_TARGET`) | El mismo `silver_his.py` corre contra S3 (AWS Batch) y contra SeaweedFS sin cambios. Ver §4.1 |
| 3-4 | Cloud computing: IaaS, PaaS, FaaS, CaaS | `terraform/` (EC2 = IaaS, Lambda = FaaS, Fargate = CaaS, Redshift = PaaS) frente a `compose.private-cloud.yaml` | Comparar `terraform/modules/*` con los servicios del compose |
| 5 | Nube privada, pública e **híbrida** | `compose.private-cloud.yaml`, `k8s/`, `scripts/hybrid_sync.sh` | `./scripts/hybrid_sync.sh pull silver` |
| 6 | **Comunicación entre procesos** | `minsa_dist/messaging.py` | Request-reply (REST/SOAP), work queues, pub/sub, **RPC sobre AMQP** (`/api/v1/simular`), push por WebSocket |
| 7 | **Servicios de nombres** (páginas blancas y amarillas, DNS) | `minsa_dist/discovery.py`, Consul, `realtime-gateway/server.js` | `./scripts/demo_private_cloud.sh naming` |
| 9 | **Transacciones distribuidas**, ACID | `minsa_dist/two_phase.py`, `services/gold-loader/main.py`, `minsa_dist/outbox.py`, `minsa_dist/locks.py` | `./scripts/demo_private_cloud.sh 2pc after_decision` |
| 10 | **NoSQL, Big Data** | SeaweedFS (data lake Parquet), Redis (clave-valor), scatter-gather de DIGEMID (~9 GB, 160 archivos) | `./scripts/demo_private_cloud.sh scale 4` y luego `run` |
| 11 | **Middleware, MOM, servidores MQ** | RabbitMQ: `minsa.commands`, `minsa.events`, `minsa.dlx`; colas `*.retry` y `*.dead` | UI en `:15672`; `./scripts/demo_private_cloud.sh dlq` |
| 12 | **Web en tiempo real, WebSockets** | `services/realtime-gateway` (Node.js + `ws` + RxJS) | `http://localhost/ws-demo/` |
| 13 | **Microservicios** frente al monolito | La Lambda `mobile_api` (579 líneas, 5 rutas) se reparte entre `api-service`, `soap-service`, la simulación por RPC en `ml-worker` y las notificaciones por WebSocket | §4.7 |
| 14 | **Web services SOAP y REST**, XML/JSON | `api-service` (OpenAPI, JSON o XML validado con XSD), `soap-service` (WSDL), `contracts/` | `./scripts/demo_private_cloud.sh formats`, `python scripts/soap_client_demo.py` |
| 15 | **Docker y Kubernetes** | `services/python.Dockerfile`, `services/realtime-gateway/Dockerfile`, `k8s/base` (StatefulSets, Deployments, Services, HPA, Ingress) | `./scripts/k8s_up.sh` |
| Lab a | ReactiveX | `services/realtime-gateway/streams.js` (`groupBy`, `bufferTime`, `scan`, `sampleTime`) | Panel "Métricas del flujo" de `/ws-demo/` |
| Lab b | Aplicación web sobre AWS | El pipeline original (`terraform/`, `dags/`) | `docs/DESPLIEGUE.md` |
| Lab c | React Native | `mobile/` + `mobile/lib/realtime.ts` (alertas empujadas por WebSocket) | `EXPO_PUBLIC_WS_URL=ws://<ip>/ws` |
| Lab e | Python para comunicaciones | Todos los workers (pika/AMQP, HTTP, SOAP con lxml/zeep) | — |
| Lab f | Seguridad basada en OKTA | `minsa_dist/auth.py` (OIDC/JWT con JWKS), perfil `auth` (Keycloak) | §4.9 |
| Lab g | WebSockets en Node.js | `services/realtime-gateway/server.js` | — |

---

## 3. Arquitectura

### 3.1 Componentes de la nube privada

```mermaid
flowchart LR
    subgraph Clientes
        WEB[Navegador /ws-demo]
        APP[App Expo]
        ST[Streamlit]
        PBI[Power BI]
        LEG[Cliente SOAP heredado]
    end

    GW[nginx gateway :80]
    WEB & APP & ST --> GW
    LEG --> GW

    subgraph Servicios
        API[api-service<br/>FastAPI REST]
        SOAP[soap-service<br/>SOAP 1.1 + WSDL]
        RT[realtime-gateway<br/>Node.js + RxJS]
        ING[ingest-worker]
        SIL[silver-worker ×N]
        GOLD[gold-loader ×N]
        ML[ml-worker]
    end
    GW --> API & SOAP & RT

    MQ[(RabbitMQ<br/>minsa.commands / minsa.events / minsa.dlx)]
    API -- outbox --> MQ
    API -- RPC --> MQ
    MQ --> ING & SIL & GOLD & ML
    MQ -- "#" --> RT

    S3[(SeaweedFS<br/>bronze / silver / gold)]
    DW[(PostgreSQL DWH)]
    CAT[(PostgreSQL catálogo<br/>saga, outbox, 2PC log)]
    R[(Redis<br/>locks · caché · contadores)]
    C[(Consul<br/>nombres)]

    ING & SIL & ML --> S3
    GOLD -- 2PC --> DW
    GOLD -- 2PC --> CAT
    API & SOAP --> DW
    PBI --> DW
    SIL & GOLD & API --> R
    API & SOAP & RT & ING & SIL & GOLD & ML -. registro .-> C
```

### 3.2 Flujo coreografiado (saga) de una corrida

No hay orquestador central. Cada servicio, al terminar su paso, registra el estado en el catálogo y **en la misma transacción local** encola en el outbox los comandos de los pasos que quedaron listos. El relay los publica en RabbitMQ.

```mermaid
sequenceDiagram
    autonumber
    participant C as Cliente
    participant A as api-service
    participant K as Catálogo (outbox)
    participant Q as RabbitMQ
    participant I as ingest-worker
    participant S as silver-worker ×N
    participant G as gold-loader ×N
    C->>A: POST /api/v1/pipeline/runs
    A->>K: INSERT run + outbox(bronze.request.*)  [1 tx]
    A-->>C: 202 Accepted {run_id}
    K->>Q: relay publica bronze.request.{sien_his,renipress,digemid,cie10}
    Q->>I: bronze.request.sien_his (competing consumers)
    I->>K: step completed + outbox(bronze.completed, silver.request.his, silver.request.dci)
    K->>Q: relay
    Q->>S: silver.request.his / silver.request.dci (en paralelo, réplicas distintas)
    S->>K: completed + outbox(...) — cuando his y reni terminan: gold.request.star
    Q->>G: gold.request.star
    G->>G: lock Redis → dimensiones → 2PC(DWH + catálogo)
    G->>K: (dentro de la 2PC) completed + outbox(gold.completed.star, gold.request.dci, ...)
    K->>Q: relay → … → pipeline.run.completed
```

El grafo de dependencias está en `minsa_dist/pipeline.py` (`GRAPH`):

```
bronze.sien_his ─┬─> silver.his ─┐
                 └─> silver.dci ─┼──────────────┐
bronze.renipress ──> silver.reni ┴─> gold.star ─┼─> gold.dci
bronze.digemid ──┬─> silver.digemid ────────────┼─> gold.digemid
                 └─> silver.digemid_detalle ────┴─> gold.digemid_detalle
(con ML)  silver.his -> ml.anemia ─┐
          silver.digemid_detalle -> ml.digemid ─┴─> gold.ml_results
```

---

## 4. Mecanismos distribuidos en detalle

### 4.1 Transparencia de acceso y ubicación (S3 ↔ SeaweedFS)

- `boto3` (≥ 1.28) lee `AWS_ENDPOINT_URL_S3` del entorno. Con eso, los ~20 `boto3.client("s3")` de `src/` apuntan a SeaweedFS sin tocar código.
- SeaweedFS necesita direccionamiento por ruta (`http://seaweedfs:8333/<bucket>/<key>`), que se fija en `deploy/private-cloud/aws/config` mediante `AWS_CONFIG_FILE`.
- Para Gold, `src/03_gold/gold_common.py` añade `DEPLOY_TARGET` (omite Secrets Manager), `DW_SSLMODE` y `DW_DIALECT`.
- El DDL de Redshift (`sql/ddl/*.sql`) sigue siendo la **única** fuente de verdad. `minsa_dist/ddl.py` lo traduce a PostgreSQL al vuelo:
  - `IDENTITY` → `GENERATED BY DEFAULT AS IDENTITY`.
  - Se eliminan `DISTKEY`/`SORTKEY`.
  - Se eliminan las FK, para conservar la semántica *informativa* de Redshift.

### 4.2 Middleware orientado a mensajes (RabbitMQ)

| Elemento | Tipo | Uso |
|---|---|---|
| `minsa.commands` | exchange topic | Comandos punto a punto: `<capa>.request.<paso>`, `silver.partition.*`, `ml.rpc.simulate` |
| `minsa.events` | exchange topic | Hechos publicados: `<capa>.<started\|completed\|failed\|skipped>.<paso>`, `pipeline.run.*`, `tx.2pc.*`, `alert.*` |
| `minsa.dlx` | exchange topic | Dead-letter: los mensajes envenenados o con reintentos agotados van a `<cola>.dead` |
| `q.bronze`, `q.silver`, `q.silver.partitions`, `q.gold`, `q.ml` | colas durables | **Competing consumers**: N réplicas comparten la carga |
| `<cola>.retry` | cola con TTL | Reintento con *backoff*: al expirar, el mensaje vuelve a `<cola>` |

Garantías y detalles (`minsa_dist/messaging.py`):

- **Entrega at-least-once**: ack manual, mensajes persistentes y *publisher confirms*.
- **Long-running jobs sin perder la conexión**: el hilo dueño de la conexión pika procesa I/O y heartbeats. El trabajo corre en otro hilo, y el ack se reprograma con `add_callback_threadsafe`.
- **Clasificación de errores**:
  - `InvalidMessage` (no cumple el contrato JSON Schema) y `PermanentError` van directo a `.dead`.
  - Cualquier otra excepción va a `.retry` con el header `x-retries` incrementado.
- **`prefetch=1` con `global_qos`**: cada réplica procesa un mensaje a la vez entre todas sus colas.

### 4.3 Comunicación entre procesos: los cinco estilos del sistema

| Estilo | Síncrono | Acoplamiento | Ejemplo |
|---|---|---|---|
| Request-reply HTTP (REST) | Sí | Temporal y de ubicación (resuelto por el gateway) | `GET /api/v1/alertas` |
| Request-reply SOAP/XML | Sí | Contrato formal (WSDL) | `ConsultarAlertas` |
| Work queue (AMQP) | No | Solo al nombre de la cola | `silver.request.his` |
| Publish/subscribe (AMQP topic) | No | Ninguno entre productor y consumidores | `gold.completed.*` invalida la caché; `#` alimenta el WebSocket |
| **RPC sobre AMQP** | Sí, sobre transporte asíncrono | `reply_to` + `correlation_id`; el cliente no sabe qué réplica responde | `GET /api/v1/simular` → `ml-worker` |
| Push (WebSocket) | No (servidor → cliente) | Conexión persistente | `realtime-gateway` |

### 4.4 Servicio de nombres (Consul)

- **Registro.** Cada instancia se registra al arrancar (`minsa_dist/service.py`, `realtime-gateway/server.js`) con:
  - nombre, IP y puerto;
  - **tags** que describen sus capacidades (`protocol:amqp`, `protocol:soap`, `layer:silver`, `tx:2pc`, `runtime:nodejs`, …);
  - un **health check HTTP** (`/health`).
- **Páginas blancas.** `GET /api/v1/services/{nombre}` resuelve por nombre y devuelve solo las instancias sanas.
- **Páginas amarillas.** `GET /api/v1/services?tag=protocol:amqp` busca por capacidad.
- **Uso real.** `GET /api/v1/soap-demo/alertas`: el `api-service` **resuelve `soap-service` por nombre en Consul** y lo consume como cliente SOAP (zeep).
- **DNS.** Consul responde `<servicio>.service.consul` (puerto 8600). Docker y Kubernetes (CoreDNS) dan DNS por nombre de servicio, y eso es lo que usan las conexiones a infraestructura (`rabbitmq`, `postgres-dw`).
- **Fallos.** Si una instancia cae, su check queda en *critical*, deja de resolverse y se desregistra al minuto. Ante `SIGTERM`, el servicio se desregistra limpiamente.
- **Anti-entropía.** El registro no se hace una sola vez: cada instancia reafirma su registro cada 30 s (`CONSUL_REREGISTER_S`), y cada 3 s mientras Consul no responde. El `PUT` es idempotente. Así el registro converge aunque Consul arranque después que los servicios o se reinicie y pierda su estado (ver §5.1).

### 4.5 Transacciones distribuidas: 2PC entre dos servidores PostgreSQL

`services/gold-loader/main.py` y `minsa_dist/two_phase.py`.

Cada carga Gold debe dejar **atómicamente** en dos servidores distintos:

- **DWH (`postgres-dw`)**: las tablas de hechos.
- **Catálogo (`postgres-catalog`)**: el paso marcado como `completed`, el registro `gold_loads`, el evento `gold.completed.*` y los comandos de los pasos siguientes (outbox), y las alertas de stock crítico.

```mermaid
sequenceDiagram
    autonumber
    participant G as gold-loader (coordinador)
    participant DW as postgres-dw
    participant CAT as postgres-catalog
    participant LOG as tx_decisions (log durable)
    G->>DW: tpc_begin(xid gtrid=minsa:…, bqual=dw)
    G->>CAT: tpc_begin(xid gtrid=minsa:…, bqual=catalog)
    G->>DW: TRUNCATE + INSERT hechos
    G->>CAT: UPDATE step, INSERT gold_loads, INSERT outbox
    Note over G: FASE 1 — votación
    G->>DW: PREPARE TRANSACTION
    G->>CAT: PREPARE TRANSACTION
    Note over G: fail_point=after_prepare → caída aquí
    G->>LOG: INSERT decision='commit'  (punto de no retorno)
    Note over G: fail_point=after_decision → caída aquí
    Note over G: FASE 2
    G->>DW: COMMIT PREPARED
    G->>CAT: COMMIT PREPARED
```

**Recuperación.** `recover()` corre cada 15 s en cada réplica. Recorre `pg_prepared_xacts` de ambos participantes:

- Si hay decisión `commit` registrada, ejecuta `COMMIT PREPARED`.
- Si no hay decisión, aplica **presunción de aborto** (`ROLLBACK PREPARED`) y la deja registrada.

Solo toca transacciones de más de 20 s, para no interferir con un coordinador vivo.

**La fila de `tx_decisions` es el punto de serialización.** Un coordinador vivo pero pausado más de 20 s (GC, swap, VM congelada) compite con la recuperación por escribir la decisión del mismo `gid`. Ambos hacen `INSERT … ON CONFLICT DO NOTHING` y **releen** la decisión que quedó escrita, y actúan sobre esa: gana quien escribió primero. Si la recuperación registró `abort`, el coordinador cede (`CoordinatorPreempted`), revierte y el mensaje se reintenta con un `gid` nuevo.

**Lo que muestra la demo** (`./scripts/demo_private_cloud.sh 2pc after_decision`):

1. El coordinador "muere" (`os._exit(137)`, equivalente a `kill -9`) con ambas transacciones preparadas.
2. Las transacciones **in-doubt bloquean** filas, la debilidad clásica de 2PC: el avance de esa corrida queda detenido.
3. RabbitMQ re-entrega el comando no confirmado a la otra réplica, que espera el lock.
4. La recuperación lee la decisión y confirma ambas transacciones. La re-entrega encuentra el paso `completed` y lo ignora (**idempotencia**).
5. Con `after_prepare` ocurre lo contrario: se aborta y la re-entrega **re-ejecuta** la carga.

**Nube pública.** Redshift no soporta `PREPARE TRANSACTION`. Con `DW_DIALECT=redshift` el loader usa commits locales y compensación (estilo Saga), igual que el pipeline original.

### 4.6 Exclusión mutua distribuida, outbox e idempotencia

- **Lock distribuido** (`minsa_dist/locks.py`):
  - `SET NX PX` con token propio, watchdog que renueva el *lease*, y liberación con un script Lua que compara el token.
  - Cada adquisición entrega un **fencing token** monótono (`INCR`), que queda registrado en el `detail` del paso.
  - **Reemplaza la serialización forzada** del DAG original (`dags/minsa_gold_dag.py`: "secuencial para evitar deadlocks").
  - Ahora N réplicas del gold-loader se coordinan solas. `gold.star` retiene el lock toda su carga porque trunca dimensiones compartidas; los demás loaders lo liberan tras sus dimensiones.
- **Transactional Outbox** (`minsa_dist/outbox.py`):
  - Elimina la *escritura dual* BD + broker.
  - Varias réplicas del relay trabajan a la vez gracias a `FOR UPDATE SKIP LOCKED`.
- **Idempotencia ante at-least-once**:
  - Máquina de estados por paso: un paso `completed` no se re-ejecuta.
  - `INSERT … ON CONFLICT DO NOTHING RETURNING` al encolar, de modo que **un paso se encola una sola vez**.
  - `SADD` en Redis en el scatter-gather.
  - `SET NX` para que el *reduce* sea único.
- **"Despertar perdido"**: si `silver.his` y `silver.reni` terminan a la vez, ninguno vería el commit del otro y nadie encolaría `gold.star`. Se evita serializando el avance de cada corrida con `SELECT … FOR UPDATE` sobre `pipeline_runs`.

### 4.7 Del monolito a microservicios

La Lambda `src/01_bronze/lambdas/mobile_api/handler.py` concentraba cinco responsabilidades: consultas, predicciones, simulación, IA y correo. En la nube privada se repartieron **sin reescribir el dominio**: los servicios importan sus funciones con `load_mobile_api()`.

| Responsabilidad | Antes (monolito) | Ahora (microservicio) | Comunicación |
|---|---|---|---|
| Alertas, periodos, predicciones | `GET /alertas` … | `api-service` (+ caché Redis invalidada por eventos) | REST/JSON o XML |
| Integración con sistemas heredados | — | `soap-service` | SOAP 1.1 + WSDL |
| Simulación de escenarios | `GET /simular` | `ml-worker` (servidor RPC, escalable) | RPC sobre AMQP |
| Notificación | email SES dentro del request | evento `alert.*` → `realtime-gateway` | pub/sub + WebSocket |
| Ingesta, transformación, carga | Lambdas, Batch, DAG | `ingest-worker`, `silver-worker`, `gold-loader` | work queues + eventos |

La Lambda sigue intacta y en uso en la nube pública.

### 4.8 Big Data: scatter-gather distribuido de DIGEMID

Antes, `silver_digemid_detalle.py` paralelizaba con `multiprocessing.Pool` **en una sola máquina** (~9 GB, 160 Excel). Ahora:

1. **Scatter.** Una réplica lista los Excel y encola una partición por archivo (outbox).
2. **Map.** Cualquier réplica ejecuta `process_key(key)`, la **misma función** del script original, y escribe `silver/digemid/_parts/<run>/<i>.parquet`.
3. **Gather.** `SADD` del índice en Redis. La réplica que observa `SCARD == total` y gana `SET NX` ejecuta `finalize()`: el mismo reduce y quality gate del script.

Con `--scale silver-worker=4`, o con el HPA en Kubernetes, el *map* se reparte entre más nodos sin cambiar código (**transparencia de replicación y escalabilidad horizontal**). El progreso (`silver.progress.*`) se ve en vivo con el `worker` que procesó cada partición.

### 4.9 Seguridad OIDC (laboratorio OKTA)

`minsa_dist/auth.py` valida tokens JWT RS256 con las claves públicas del **JWKS** del emisor (OIDC discovery). El servicio no conoce al proveedor de identidad, de modo que **Keycloak** (perfil `auth`) y un tenant de **Okta** son intercambiables cambiando `OIDC_ISSUER` (y `OIDC_ROLES_CLAIM`: `realm_access.roles` en Keycloak, `groups` en Okta).

- **Autenticación (401) y autorización (403) por separado.** Las lecturas son públicas. Las operaciones que modifican estado exigen token **y rol** (RBAC): `POST /pipeline/runs` requiere `operador` y `POST /simular/alerta` requiere `analista`. El usuario `analista` puede simular pero no lanzar corridas.
- **WebSocket.** El gateway valida el token en el *handshake* (`?token=`) y cierra con el código **4401** si falta o es inválido. La página `/ws-demo/` consulta `/ws-demo/config`, muestra el formulario de inicio de sesión solo si hace falta y reutiliza el token en el WebSocket y en la API. La app móvil recibe un `obtenerToken` que se consulta en cada reconexión.
- **Máquina a máquina.** Airflow no usa la contraseña de una persona: usa la cuenta de servicio `minsa-airflow` (cliente confidencial, rol `operador`) con **OAuth2 client credentials**.

```bash
docker compose -f compose.private-cloud.yaml --profile auth up -d
AUTH_ENABLED=true docker compose -f compose.private-cloud.yaml up -d api-service realtime-gateway
TOKEN=$(curl -s -d grant_type=password -d client_id=minsa-api -d username=operador -d password=operador \
  http://localhost:8081/realms/minsa/protocol/openid-connect/token | python -c "import json,sys;print(json.load(sys.stdin)['access_token'])")
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{}' http://localhost/api/v1/pipeline/runs
# Con username=analista la misma llamada devuelve 403 ("Se requiere el rol 'operador'")
# Airflow con autenticación: AUTH_ENABLED=true docker compose ... --profile auth --profile airflow up -d
```

### 4.10 Intercambio de datos en entornos heterogéneos

| Contrato | Formato | Consumidores |
|---|---|---|
| `contracts/events/*.schema.json` | JSON Schema | Productores y consumidores Python, gateway Node.js |
| `contracts/xml/alertas.xsd` | XSD | `GET /api/v1/alertas` con `Accept: application/xml` (validado antes de responder) |
| `contracts/soap/minsa.wsdl` | WSDL 1.1 + XSD embebido | `soap-service` (valida cada request), clientes zeep, SoapUI o .NET |
| OpenAPI 3 | JSON | `/api/docs` (generado por FastAPI) |

---

## 5. Decisiones y trade-offs

- **Coreografía frente a orquestación.**
  - La coreografía no tiene punto único de fallo ni acoplamiento al orquestador, y escala por réplicas.
  - El costo es la visibilidad: el flujo está repartido. Se compensa con el catálogo (estado consolidado), los eventos `*.started/completed` y la línea de tiempo en vivo.
  - Airflow sigue siendo útil como orquestador **por encima** (`dags/minsa_event_pipeline_dag.py` + `PipelineRunSensor`).
- **CAP.**
  - RabbitMQ y los workers favorecen la **disponibilidad** (AP): si Gold está caído, los mensajes esperan en la cola.
  - La carga Gold favorece la **consistencia** (CP): 2PC bloquea antes que dejar el DWH y el catálogo divergentes.
- **2PC frente a Saga.**
  - 2PC da atomicidad fuerte, pero bloquea ante la caída del coordinador y exige `PREPARE` en todos los participantes.
  - La saga de la corrida usa compensación semántica (`skipped` en cascada) y consistencia eventual.
  - Se usan ambas, cada una donde corresponde.
- **At-least-once + idempotencia** en lugar de exactly-once: es más simple y robusto; el "exactamente una vez" se logra a nivel lógico (estado del paso).
- **Locks con lease.**
  - Una pausa larga (GC, swap) puede romper la exclusión. Por eso existe el fencing token.
  - En producción, el recurso protegido debería verificarlo; queda documentado como limitación.
- **Una imagen Python para seis servicios.** El artefacto es inmutable y el build es único; el comando elige el servicio. La imagen es más grande (pandas, scikit-learn, Great Expectations), pero el despliegue es más simple.
- **SeaweedFS en lugar de MinIO.** MinIO retiró sus imágenes públicas de Docker Hub y quay.io. SeaweedFS ofrece la misma API S3 y además es un sistema de archivos distribuido (master, volume servers, filer). Cambiar de almacenamiento no exigió tocar código: solo `AWS_ENDPOINT_URL_S3`. Es una prueba práctica de la transparencia de acceso.

### 5.1 Problemas distribuidos encontrados durante la verificación

Los siete primeros aparecieron al ejecutar el sistema real, no en las pruebas unitarias (del 3 al 5, solo al pasar de Docker Compose a Kubernetes); el octavo surgió en una revisión de código. Todos se corrigieron:

1. **Estado compartido mutado por un solo componente (integridad referencial).**
   - `load_to_rds.py` (`gold.star`) hacía `TRUNCATE` de las dimensiones compartidas (`dim_tiempo`, `dim_establecimiento`…) y las renumeraba.
   - En AWS no se notaba, porque el DAG recarga todos los hechos en cada corrida.
   - En la nube privada, una corrida parcial (p. ej. solo `sien_his` + `renipress`) dejaba los hechos de DIGEMID apuntando a `id_tiempo` inexistentes.
   - Corrección: las dimensiones ya se insertan de forma idempotente (`LEFT JOIN … WHERE NULL`), así que se mantienen sus identificadores tanto en la nube privada como en AWS. La recarga de hechos usa `DELETE` transaccional.
   - Lección: en un sistema distribuido, el estado compartido debe evolucionar con operaciones idempotentes y no destructivas.
2. **Resolución de nombres en caché en el gateway.**
   - nginx resolvía `api-service` una sola vez, al arrancar. Al recrearse los contenedores con IPs nuevas, el gateway respondía 502.
   - Corrección: `resolver 127.0.0.11 valid=10s` y nombre en variable, de modo que cada request se resuelve de nuevo con el DNS de Docker (que además reparte entre réplicas).
   - Es el problema clásico de *binding* temprano frente a tardío en servicios de nombres (semana 7).
3. **Nombre de servicio ≠ dirección del proceso (Kubernetes).**
   - SeaweedFS anunciaba y escuchaba en `-ip=seaweedfs`. En Compose ese nombre resuelve a la IP del contenedor. En Kubernetes resuelve a la **ClusterIP** del Service, una IP virtual que kube-proxy implementa con reglas de red y sobre la que ningún proceso puede hacer `bind` (`cannot assign requested address`).
   - Corrección: separar la dirección anunciada de la de escucha (`-ip.bind=0.0.0.0`).
4. **Interbloqueo de arranque (Kubernetes).**
   - Los roles internos de SeaweedFS (master, volume, filer) se buscaban a través del Service. Pero un Service solo enruta a pods *Ready*, y el pod no llegaba a *Ready* sin que esos roles se encontraran. Era una espera circular, una condición clásica de deadlock.
   - Corrección: un **Service headless** (`seaweedfs-hl`, `clusterIP: None`) con `publishNotReadyAddresses: true`, que da al pod la identidad DNS estable `seaweedfs-0.seaweedfs-hl` desde que nace. Es el patrón de identidad de los StatefulSets.
5. **Registro único en el servicio de nombres (Kubernetes).**
   - Cada servicio se registraba en Consul una sola vez, al arrancar. Compose lo ocultaba con `depends_on`, pero Kubernetes arranca todos los pods a la vez. El `realtime-gateway` intentó registrarse antes de que Consul estuviera listo, falló y nunca reintentó; además, su log decía "Registrado" aunque el `fetch` hubiera fallado.
   - Al reiniciar Consul (modo dev = estado en memoria) se perdieron 5 de los 9 registros.
   - Corrección: re-registro periódico idempotente (anti-entropía, §4.4) en Python y en Node.js, registrando solo las transiciones de estado. Tras un reinicio de Consul, las 9 instancias reaparecieron solas sin reiniciar ningún servicio.
   - Lección: en un sistema distribuido no se puede suponer un orden de arranque. El estado blando (*soft state*) debe refrescarse continuamente en vez de escribirse una sola vez.
6. **Trabajo que crece con cada corrida (scatter sin cota).**
   - Cada corrida en modo muestra trae meses nuevos de DIGEMID a Bronze, y el detalle procesa *todos* los archivos acumulados (`DIGEMID_DETALLE_PERIODOS=all`, igual que en AWS). Las particiones pasaron de 8 a 16 y luego a 20, a unos 2-3 min cada una, y dos corridas concurrentes se repartían las mismas réplicas.
   - Corrección: en modo muestra, el *scatter* del `silver-worker` se limita a los N periodos más recientes (`DIGEMID_DETALLE_MAX_PERIODOS=4`; el modelo t+1 necesita al menos 3). Con `SAMPLE_MODE=false` no se acota.
7. **Clientes que no acompañaron a la seguridad.**
   - Al activar OIDC, la página `/ws-demo/`, la app móvil, Streamlit y el DAG de Airflow seguían llamando sin token: 401 en las escrituras y cierre 4401 del WebSocket. El botón de Streamlit incluso mostraba "creada (401)" como si hubiera funcionado.
   - Además, el realm declaraba roles (`operador`, `analista`) que la API no aplicaba.
   - Corrección: inicio de sesión en la página demo, `obtenerToken` en la app, client credentials en Airflow, errores 401/403 explícitos y RBAC en la API.
8. **Carrera entre un coordinador 2PC lento y la recuperación** (hallado en la revisión de código, no en ejecución).
   - El coordinador registraba `commit` con `ON CONFLICT DO NOTHING` sin verificar que su escritura hubiera ganado, y la recuperación decidía con un `SELECT` hecho antes de su propio `INSERT`.
   - Si el coordinador se pausaba más de 20 s entre `PREPARE` y la decisión, la recuperación podía registrar `abort` y revertir mientras el coordinador, al despertar, confirmaba: un participante confirmado y el otro revertido, la violación de atomicidad que 2PC debe impedir.
   - Corrección: ambos insertan y **releen** la decisión registrada y actúan sobre ella; el coordinador que pierde la carrera cede y revierte. Dos pruebas unitarias reproducen ambas carreras y fallan con la lógica anterior.
   - Lección: en un protocolo de consenso, la decisión la fija un único punto de serialización; nadie debe actuar sobre una decisión que no confirmó que quedó registrada.

---

## 6. Cómo ejecutarlo

Requisitos: Docker Desktop (≥ 8 GB de RAM asignados). Para Kubernetes: Docker Desktop con Kubernetes activado, o kind.

```bash
# Nube privada completa (modo muestra: minutos, no horas)
docker compose -f compose.private-cloud.yaml up -d --build

# Interfaces
#   http://localhost/ws-demo/      línea de tiempo en vivo (WebSocket)
#   http://localhost/api/docs      OpenAPI
#   http://localhost/soap?wsdl     WSDL
#   http://localhost:15672         RabbitMQ (minsa/minsa)
#   http://localhost:8500          Consul
#   http://localhost:9333          SeaweedFS master (volúmenes)  ·  :8888 filer (explorador)
#   localhost:5434                 PostgreSQL DWH (Power BI / DBeaver; minsa/minsa)

# Perfiles opcionales
docker compose -f compose.private-cloud.yaml --profile bi up -d        # Streamlit :8501
docker compose -f compose.private-cloud.yaml --profile airflow up -d   # Airflow :8082
docker compose -f compose.private-cloud.yaml --profile auth up -d      # Keycloak :8081

# Kubernetes (Docker Desktop: Settings → Kubernetes → Enable, modo kubeadm)
docker compose -f compose.private-cloud.yaml stop   # libera RAM; los datos se conservan
./scripts/k8s_up.sh                                 # instala metrics-server si falta
kubectl -n minsa port-forward svc/api-service 8000:8000 &
API=http://localhost:8000 ./scripts/demo_private_cloud.sh run
kubectl -n minsa get hpa -w                         # ver el autoescalado durante la corrida
./scripts/k8s_up.sh down                            # elimina el namespace minsa
```

Variables útiles:

- `SAMPLE_MODE=false` descarga el volumen completo.
- `DIGEMID_DETALLE_MAX_PERIODOS` (por defecto 4, solo en modo muestra) acota las particiones del scatter-gather.
- `AUTH_ENABLED=true` (con `--profile auth`) activa OIDC + RBAC en la API, el WebSocket y Airflow.
- `GE_THRESHOLD` fija el umbral del quality gate.
- `GEMINI_API_KEY` activa las recomendaciones de IA.
- `GATEWAY_PORT` cambia el puerto 80 si está ocupado.

---

## 7. Guion de la exposición

| Min. | Paso | Comando / pantalla | Concepto |
|---|---|---|---|
| 0-2 | Arquitectura híbrida | §1 y §3.1 | Transparencias, nube híbrida |
| 2-5 | Lanzar una corrida | `/ws-demo/` → **Iniciar corrida** | Coreografía, MOM, outbox, WebSocket |
| 5-7 | Escalar Silver | `./scripts/demo_private_cloud.sh scale 4` y nueva corrida | Competing consumers, scatter-gather |
| 7-10 | Caída del coordinador 2PC | `./scripts/demo_private_cloud.sh 2pc after_decision` | 2PC, in-doubt, recuperación, idempotencia |
| 10-11 | Mensaje envenenado | `./scripts/demo_private_cloud.sh dlq` | Dead-letter, contratos |
| 11-13 | Nombres y formatos | `naming`, `formats`, `python scripts/soap_client_demo.py` | Páginas blancas/amarillas, REST/XML/SOAP |
| 13-15 | Kubernetes | `kubectl -n minsa get pods,hpa -w` durante una corrida: el HPA sube `silver-worker` de 2 a 6 | Contenedores, autoescalado, self-healing |

---

## 8. Pruebas

```bash
pip install -r services/requirements.txt pytest "fakeredis[lua]" httpx websockets==13.1
pytest tests/unit -q                                # 66 pruebas: contratos, DDL, grafo, XML/XSD, 2PC (incl. carreras coordinador-recuperación), locks, reintentos/DLQ, SOAP, Consul, RBAC, scatter
(cd services/realtime-gateway && npm install && npm test)   # streams RxJS
pytest tests/integration -q -m integration          # contra el compose levantado
```

Las pruebas unitarias de 2PC usan participantes simulados que registran el orden de las llamadas TPC. Verifican que:

- todos preparan antes de la decisión;
- la decisión se registra antes de cualquier commit;
- un voto "no" aborta en todos;
- la recuperación aplica la decisión registrada o la presunción de aborto.

### 8.1 Resultados de la verificación (31-10-2026)

Entorno: Docker Desktop 29.4 (8 CPU, 16 GB), `SAMPLE_MODE=true`, datos reales descargados de las fuentes públicas.

| Prueba | Resultado |
|---|---|
| Pruebas unitarias Python | **66 / 66** |
| Pruebas Node.js (streams RxJS) | **4 / 4** |
| Pruebas de integración contra el stack | **12 / 12** con `AUTH_ENABLED=true`; con `false`, 11 / 11 más la de OIDC omitida a propósito (necesita la autenticación activa): 2PC con caída real de proceso (2 casos), dead-letter (2), nombres, XML/XSD, caché, SOAP, SOAP vía Consul, saga mínima, **WebSocket de punta a punta** y **OIDC + RBAC** |
| Arranque | 13 servicios; todos registrados en Consul con health check; DDL Redshift traducido y aplicado |
| Corrida completa (todas las fuentes) | 13/13 pasos `completed` en ~8 min. 137 143 atenciones, 181 423 evaluaciones DCI, 762 registros de disponibilidad, 22 983 de stock; 2 alertas de stock crítico |
| Competing consumers | Al escalar `ingest-worker` a 3 en plena corrida, las réplicas nuevas tomaron `bronze.digemid` y `bronze.cie10` de la cola sin reiniciar nada |
| Scatter-gather | 8 particiones DIGEMID en 4 réplicas de `silver-worker`: **2 por réplica**; reduce único |
| Ejecución paralela | `silver.his` y `silver.dci` en réplicas distintas a la vez; `gold.star` y `gold.dci` en réplicas distintas del `gold-loader` |
| Lock distribuido | Fencing tokens 1, 2, 3… estrictamente crecientes entre réplicas |
| 2PC `after_decision` | Caída a las 06:47:37 con ambas transacciones preparadas; la otra réplica hizo `COMMIT PREPARED` en ambos servidores a las 06:48:07; la re-entrega se ignoró por idempotencia; `gold.star` con 1 intento |
| 2PC `after_prepare` | Presunción de aborto (`abort`, coordinador `(recovery)`); la re-entrega re-ejecutó la carga con un gid nuevo (`commit`, 2 intentos); el DWH conservó 137 143 hechos, sin duplicados |
| Fallo de un paso | `silver.digemid` falló (error de configuración, ver abajo) y la saga marcó `gold.digemid` como `skipped` en cascada; la corrida terminó `partial`, sin bloquearse |
| Integridad tras corrida parcial (regresión de §5.1) | Corrida completa y luego una parcial (`sien_his` + `renipress`): 34 519 hechos de stock, **0 huérfanos** |
| RPC sobre AMQP | `GET /api/v1/simular?departamento=AMAZONAS&reduccion_stock=50` respondido por `ml-worker` (campo `atendido_por`): 484 EESS evaluados, 160 en zona crítica |
| REST / XML / SOAP | JSON, XML válido contra `alertas.xsd`, WSDL con 3 operaciones, `soap:Fault` ante errores de cliente, cliente zeep independiente |
| Caché distribuida | `X-Cache: MISS` y luego `HIT`; se invalida con los eventos `gold.completed.*` |

Error de configuración detectado en la primera corrida: `DIGEMID_PERIODOS=all` estaba definido globalmente, pero en AWS solo se pasa al job de detalle (`ENV_EXTRA` en `dags/minsa_silver_dag.py`). Se reemplazó por `DIGEMID_DETALLE_PERIODOS`, que el `silver-worker` aplica solo durante el scatter.

### 8.2 Verificación en Kubernetes (31-10-2026)

Entorno: Kubernetes v1.34.1 de Docker Desktop (kubeadm, 1 nodo), `./scripts/k8s_up.sh`, metrics-server v0.7.2 (`k8s/addons/`). El clúster arrancó vacío: SeaweedFS, DWH y catálogo nuevos, y los datos se descargaron otra vez de las fuentes públicas. El mismo guion de demo se apuntó al clúster con `API=http://localhost:18000` (port-forward).

| Prueba | Resultado |
|---|---|
| Despliegue | 29 recursos (9 Deployments, 4 StatefulSets, 10 Services incluido el headless de SeaweedFS, HPA, Ingress, 2 ConfigMaps, Secret, Namespace); **15/15 pods Ready**; `kubectl diff` vacío tras aplicar (manifiestos idempotentes) |
| Problemas propios de k8s | 3 detectados y corregidos (§5.1, puntos 3 a 5): `bind` sobre la ClusterIP, interbloqueo de arranque y registro único en Consul |
| Servicio de nombres | Al reiniciarse Consul se perdieron 5 de los 9 registros; las **9 instancias** reaparecieron solas por anti-entropía, sin reiniciar servicios |
| Corrida completa | **13/13 pasos `completed`** en 10 min 23 s (unos 6 de ellos descargando datos). 137 143 atenciones, 181 423 evaluaciones DCI, 762 registros de disponibilidad, 11 503 de stock; 2 alertas de stock crítico; 0 hechos huérfanos; 0 transacciones preparadas pendientes |
| Distribución del trabajo | `silver.his` y `silver.dci` en pods distintos; `gold.star`/`gold.dci` y `gold.digemid`/`gold.digemid_detalle` alternados entre las 2 réplicas del `gold-loader`; fencing tokens 1→4 |
| **HPA (autoescalado)** | El *map* de DIGEMID llevó la CPU de `silver-worker` a **256 %** de lo solicitado (umbral 70 %). El HPA escaló de **2 a 6 réplicas**. Las 4 particiones se procesaron en 4 pods distintos, 2 de ellos creados por el HPA, y el *reduce* también corrió en un pod nuevo. Pasada la ventana de estabilización (5 min), el HPA bajó a **2 réplicas** ("All metrics below target") |
| 2PC `after_decision` en k8s | El pod `gold-loader-…8tvz4` murió a las 16:25:41 (`os._exit(137)`) tras registrar `commit`. kubelet lo reinició (`restarts=1`). La otra réplica (`…tn2lg`) resolvió la transacción in-doubt a las 16:26:10 (~29 s; `pg_prepared_xacts` 1 → 0) e ignoró la re-entrega por idempotencia (`attempts=1`). El DWH conservó 137 143 hechos, sin duplicados |

El stock tiene 11 503 filas y no 22 983 como en §8.1 porque el SeaweedFS del clúster empezó vacío. El modo muestra trae 2 periodos × 2 regiones = **4 archivos**; en Compose se habían acumulado 8 archivos de corridas anteriores.

### 8.3 Verificación de clientes, seguridad y ML (31-10-2026)

Nube privada en Docker Compose con los perfiles `auth`, `airflow` y `bi`, probada con `AUTH_ENABLED=true` y con `false`.

| Prueba | Resultado |
|---|---|
| **WebSocket de punta a punta** | Un cliente sin filtro recibió los 11 eventos de una corrida en orden causal (`pipeline.run.requested` … `pipeline.run.completed`), agrupados en 9 lotes por RxJS. Un cliente con `?types=pipeline.` recibió solo sus 2 eventos. Es prueba automática (`test_websocket_transmite_la_saga_en_vivo`) |
| **Navegador real** (Edge headless con Playwright, y además el navegador integrado de VS Code) | Sin sesión, "Iniciar corrida" pide iniciar sesión y no envía el POST. Tras iniciar sesión como `operador`, el clic envió `Authorization: Bearer`, recibió 202 y la página siguió la corrida en vivo hasta `pipeline.run.completed` (581 s): 13 pasos con su réplica, scatter-gather **8/8 particiones (2 por réplica en 4 réplicas)**, las 4 transacciones 2PC completas y 2 alertas de stock crítico. La sesión sobrevive a una recarga. **0 errores de JavaScript**. Sin autenticación, la página se conecta directo. Capturas: `docs/evidencias/ws-demo-corrida-completa.png` y `ws-demo-alerta-push.png` |
| **OIDC + RBAC** | Sin token, con un token mal formado o con firma alterada → 401. `analista` → 403 al lanzar corridas (falta el rol `operador`), pero sí puede simular. `operador` → 202. WebSocket sin token → cierre 4401; con token → `hello`. Es prueba automática (`test_oidc_protege_escrituras_y_websocket`) |
| **Airflow** (`minsa_event_pipeline_dag`) | Con la autenticación activa, el DAG obtuvo su token con **client credentials** (cuenta de servicio `minsa-airflow`, rol `operador`) y creó la corrida. El `PipelineRunSensor` en modo *reschedule* liberó su slot (`UP_FOR_RESCHEDULE`) y luego vio `completed`. DAG en `success` |
| **Streamlit** (5 vistas, `AppTest` dentro del contenedor contra el DWH) | 0 excepciones en dashboard, stock, predicciones, simulador y pipeline. Con ML cargado, predicciones muestra 7 tablas y 7 métricas (13 715 pacientes en alto riesgo, 700 establecimientos en riesgo). Con la autenticación activa, el botón de corrida muestra el 401 real |
| **App móvil** | `tsc --noEmit` sin errores, con las dependencias exactas de `yarn.lock`. Además se **ejecutó** el código real de `mobile/lib/realtime.ts` en Node 22 contra el gateway: pidió el token, abrió el WebSocket autenticado, recibió por push `alert.simulacion.critical` (AMAZONAS, 160 establecimientos críticos) y disparó la notificación local |
| **Pasos de ML** (`with_ml=true`, 16 pasos) | Dos corridas completas con ML **concurrentes**, una desde la API y otra desde el navegador: 16/16 pasos en ambas. `ml.anemia` (entrenamiento de riesgo y anemia + inferencia), `ml.digemid` (pronóstico t+1 + anomalías) y `gold.ml_results` por 2PC (189 047 y 200 616 filas) |
| **Redespliegue en plena corrida** | Las imágenes se reconstruyeron y los workers se recrearon con 22 particiones pendientes. Los mensajes sin *ack* volvieron a la cola y ambas corridas terminaron sin intervención (*at-least-once* + idempotencia) |

---

## 9. Estructura del repositorio

```
services/
  common/minsa_dist/   plomería distribuida compartida (events, messaging, discovery, storage,
                       db, pipeline, outbox, locks, two_phase, ddl, xmlcodec, auth, service)
  ingest-worker/       Bronze  (reutiliza src/01_bronze/common/sources)
  silver-worker/       Silver  (reutiliza src/02_silver/*.py; scatter-gather)
  gold-loader/         Gold    (reutiliza src/03_gold/load_*.py; lock + 2PC)
  ml-worker/           ML      (reutiliza src/ml/*.py; servidor RPC de simulación)
  api-service/         REST (FastAPI)
  soap-service/        SOAP 1.1 (lxml)
  realtime-gateway/    WebSocket (Node.js + RxJS)
  python.Dockerfile    imagen única de los servicios Python
contracts/             JSON Schema (eventos), XSD (XML), WSDL (SOAP)
sql/catalog/           esquema del catálogo (saga, outbox, log 2PC)
k8s/                   Kustomize: base + overlays/dev
compose.private-cloud.yaml
scripts/               demo_private_cloud.sh, hybrid_sync.sh, k8s_up.sh, soap_client_demo.py
tests/                 unit/ (pytest) · integration/ (contra el compose)
src/, dags/, terraform/, sql/ddl/   ← nube pública original (sin cambios de lógica)
```
