# Auditoría técnica — diagnóstico, cambios y resultados

> Seguimiento de H02, H07, H09, H10, H12 y H13 en la [revisión del 15 de diciembre](REVISION_MOVIL_2026-12-15.md).

> Estado al cierre de esta sesión. Cómo reproducir las validaciones: [VALIDACION.md](VALIDACION.md). Informe por archivo: [validation_report.md](validation_report.md).

## 1. Cómo se hizo

Tres exploraciones de solo lectura (núcleo distribuido; datos y seguridad; tests, CI y dependencias) y, **antes de actuar, verificación manual de cada hallazgo grave en el código**. Después se construyó primero la red de seguridad (validación + CI) y se corrigió con pruebas. Restricciones respetadas: no se ejecutó `terraform apply/plan`, no hubo despliegues ni llamadas a servicios de nube con credenciales, y las pruebas con servicios reales corren en un proyecto Compose aislado (`minsa-audit`) que no toca datos del usuario.

Clasificación usada en este informe:

| Etiqueta | Significado |
|---|---|
| **Implementada** | el cambio está hecho y hay una prueba o validación que lo respalda |
| **Medida** | hay un dato obtenido en este entorno |
| **Estimada** | cálculo con supuestos y fuente citada |
| **Pendiente de validar** | requiere AWS, una API key o un recurso que no estaba disponible |

## 2. Resumen ejecutivo

El proyecto es sólido en su diseño distribuido (2PC con decisión durable, outbox, lock con compare-and-delete, SQL parametrizado, XML sin XXE, ningún secreto real en el repositorio ni en el historial), pero tenía tres clases de riesgo reales: **(a)** el despliegue en EC2 no podía funcionar, **(b)** varias rutas de concurrencia y recuperación podían duplicar trabajo, colgar una corrida o perder datos sin dar error, y **(c)** nada impedía que un cambio roto llegara a producción.

Estado de las cuatro propiedades que debía demostrar la auditoría:

| Propiedad | Estado | Evidencia |
|---|---|---|
| 1. Integridad ante fallos y concurrencia | **Parcial.** Lo central está resuelto y probado contra PostgreSQL real; faltan el flujo de extremo a extremo con RabbitMQ, la carga atómica de Gold y la ingesta de Bronze | 33 pruebas de integración + 224 unitarias; mutación 4/5 |
| 2. Validación automática antes de integrar y desplegar | **Cumplida** | `pr`: 377 resultados, 0 fallos; `selftest` 10/10; deploy depende del CI |
| 3. Uso eficiente de recursos, con ahorros identificables | **No demostrada.** No se ejecutó el arnés de benchmark; solo hay mediciones de imágenes y de la validación | §7 |
| 4. Resultados reproducibles y respaldados | **Cumplida para la validación** (herramientas por digest, informes generados); no aplica aún a benchmarks | VALIDACION.md |

## 3. Correcciones a mis propias afirmaciones

Importan porque la auditoría debe ser verificable:

1. **«`90-minsa.conf` quedó con CRLF» era falso.** Lo afirmé a partir de `grep -c $'\r'`, que en este Git Bash devuelve el número de líneas aunque no haya CR. Con Python, el original tenía 0 CR. No existía ningún riesgo para RabbitMQ. Los otros cuatro archivos montados con CRLF (nginx, `s3.json`, `aws/config`, realm de Keycloak) sí lo tienen, pero sus parsers lo toleran, así que no se tocaron.
2. **Regresión mía detectada por revisión de código:** mi `.dockerignore` excluía `dags/`, que el `Dockerfile` raíz copia. Corregida, y ahora `test_repo_hygiene` lo impide.
3. **`deploy_airflow.yml` no se dispara con «cualquier push»**: está filtrado por rutas (`src/**`, `dags/**`, `scripts/**`…). Lo corregí tras leerlo.
4. **Diseño corregido al implementar:** la verificación del token sobre `dw:dimensions` **no** se aplica a la fase de hechos, porque los cargadores no-`star` sueltan el lock a propósito y cargan hechos en paralelo; allí protege la propiedad del paso dentro de la 2PC.
5. **Defectos de mis propias pruebas y scripts**, hallados al ejecutarlos: `outbox_admin.sh requeue 999` respondía «OK» (psql imprime `UPDATE 0`); una prueba contaba filas ajenas del outbox; dos parches con secuencias de escape rotas. Todos corregidos.

## 4. Inventario de hallazgos

Prioridad según el criterio pedido. «Verificado» = confirmado leyendo o ejecutando.

| ID | Prio. | Hallazgo y evidencia | Estado |
|---|---|---|---|
| H01 | CRÍTICO | `user_data` de la EC2: `apt install docker.io docker-compose-plugin nginx certbot` con `set -e`. **Verificado en Ubuntu 22.04:** sin el repositorio de Docker, `docker-compose-plugin` no tiene candidato → el script aborta y Docker no se instala. Además instalaba un nginx del host que ocupa el :80 del contenedor | **Implementada** (repositorio oficial, huella de clave verificada, versiones fijas y `apt-mark hold`; IMDSv2; disco cifrado). `apt-get install --dry-run` resuelve el conjunto exacto. **No ejecutada en una EC2 real** |
| H02 | CRÍTICO | API móvil pública: sin authorizer, CORS `*`, sin throttling; `POST /simular/alerta` dispara Redshift + Gemini + SES | **Parcial:** validación, escape HTML, `LIKE` seguro y errores genéricos en el handler (19 pruebas). **Pendiente:** throttling/authorizer en Terraform |
| H03 | ALTO | `start_step` aceptaba `running→running` sin dueño: dos workers podían ejecutar y completar el mismo paso | **Implementada** (claim `STARTED/BUSY/DONE`, `owner_token`, `fence`; takeover cerca al dueño anterior) |
| H04 | ALTO | Token de cercado solo en Redis (`INCR` tras `SET NX`, no atómico): retrocede si Redis se reinicia o pierde datos; el DWH no lo validaba; el watchdog moría en silencio | **Implementada:** PostgreSQL como autoridad, validación en el recurso (`dw_fencing`), watchdog tolerante con `lost` |
| H05 | ALTO | `fail_step` sin guarda: degradaba un paso `completed` | **Implementada**, detectada por mutación |
| H06 | ALTO | Reduce de Silver DIGEMID-detalle colgado si la réplica muere (`SET NX 24 h`); partición fallida dejaba el paso `running` | **Implementada** (lock con lease, marca `reduced_done` tras terminar, traspaso colectivo, `fail_step` al agotar reintentos). **Sin prueba de extremo a extremo** (requiere RabbitMQ y datos) |
| H07 | ALTO | `TRUNCATE`+`commit()` de dimensiones/hecho **fuera de la 2PC**; en Redshift `TRUNCATE` confirma implícitamente (verificado en la doc de AWS) | **Pendiente** (`reload_table` con `DELETE` transaccional en Redshift) |
| H08 | ALTO | `load_ml_results._read_csv` devolvía un DataFrame vacío ante cualquier error y luego se purgaban las versiones anteriores → tabla de la app en 0 filas sin error | **Implementada** (14 pruebas) + auto-migración de columnas de anemia |
| H09 | ALTO | Gold DAG: `quality_check` es `ALL_DONE` y solo avisa; llega «COMPLETADO» aunque falle un loader | **Pendiente** (diseño con `on_failure_callback` documentado) |
| H10 | ALTO | Gate de calidad de Silver *fail-open* (expectativa desconocida se omite) | **Pendiente** (`test_expectations.py` ya verifica que todas existen en GE 0.18) |
| H11 | ALTO | `process_key` tragaba excepciones y devolvía `[]`: se sobrescribía Silver con datos parciales | **Implementada** (`process_key_strict`, tolerancia `DIGEMID_MAX_FAILED_FILES`) |
| H12 | ALTO | Bronze: `partial` cuenta como éxito, mes DIGEMID «ingestado» con una sola región, ZIP sin límites | **Pendiente** (SHA-256 en metadatos, manifiesto por corrida, controles anti-ZIP-bomb) |
| H13 | ALTO | `silver_reni`: `drop_duplicates(keep="first")` sobre NDJSON ascendentes → ¿gana el snapshot más antiguo? | **Sin verificar** (hay que leer cómo se concatenan) |
| H14 | ALTO | Outbox: una fila veneno bloqueaba todo el relay; `self._stop` pisa `Thread._stop` | **Implementada:** estado `dead`, fallos del broker no cuentan, `outbox_admin.sh`; 4 pruebas de integración y script verificado |
| H15 | ALTO | Comandos pueden perderse: las colas solo las declara el consumidor | **Pendiente** (`declare_topology()` central) |
| H16 | ALTO | `fail_point` permitía a cualquiera matar un gold-loader con un POST | **Implementada** (`ENABLE_FAULT_INJECTION`: apagado por defecto en código y K8s, encendido en el compose local; 23 pruebas del API) |
| H17 | ALTO | IAM con `secretsmanager`/`ses` sobre `*`; `joblib.load`/`tar.extractall` sin integridad ni autenticidad | **Parcial:** `tar.extractall(filter="data")`. **Pendiente:** IAM acotado y firma Ed25519 del modelo |
| H18 | ALTO | Nube privada con todos los puertos en `0.0.0.0` | **Implementada** (127.0.0.1 salvo el gateway; `BIND_ADDR`/`GATEWAY_BIND`). **Pendiente:** Consul/Keycloak en modo producción, `OIDC_AUDIENCE` |
| H19 | MEDIO | Logs de fallo/reintento/DLQ sin `event_id`/`correlation_id`; `X-Request-ID` sin usar; sin `/metrics` | **Pendiente** |
| H20 | MEDIO | Gemini: modelo fijo `gemini-2.5-flash`, sin medición de tokens ni reintentos; **una fuente indica su retiro el 16-oct-2026 (sin confirmar)** | **Pendiente** |
| H21 | MEDIO | Errores internos al cliente, `float('nan')`, UUID/`limit` sin validar | **Implementada** en API REST y handler móvil. **Pendiente:** SOAP (`async def` bloquea el event loop) y gateway Node |
| H22 | MEDIO | CI: ruff con `|| true`; deploy sin depender del CI; Dockerfile raíz y DAG nunca se construían/cargaban; sin tipos, secretos ni cobertura de validadores | **Implementada** (§6) |
| H23 | MEDIO | 2PC: un `tpc_rollback` que fallaba dejaba a los demás abiertos y enmascaraba el error; `recover()` se cortaba con la primera xid y dos réplicas se pisaban | **Implementada** (+6 pruebas) |
| H24 | MEDIO | nginx del gateway: versión expuesta, sin límites, token del WebSocket escrito en el log, cabeceras perdidas en `/ws` | **Implementada y verificada en ejecución** (§7) |
| H25 | BAJO | `SAGEMAKER_ROLE_ARN` vestigial (ningún código la lee) y sin documentar | Documentada en `.env.example`; no se eliminó |
| H26 | BAJO | README: «Node 20 o superior» para la app móvil; **Expo SDK 58 / RN 0.88 exigen Node ≥ 22.13** (`yarn install` falla con 20) | **Implementada** (documentación) |
| H27 | BAJO | `terraform fmt` fallaba en 3 archivos; 49 avisos de `ruff` (1 llamada bloqueante en `async def`, `tarfile`, `sha1`, 9 `except Exception`) | **Implementada** |
| H28 | — | `ssh_allowed_cidr = 0.0.0.0/0`; Redshift público | **Decisión pendiente** (ver §9) |

## 5. Cambios implementados

**Concurrencia y recuperación** — `services/common/minsa_dist/`
- `leases.py` (nuevo): lease + latido. El lease vive en `step_leases`, **separado** de `pipeline_steps`, porque una transacción 2PC *in-doubt* retiene bloqueos sobre la fila del paso y un latido sobre ella quedaría bloqueado. El latido usa **una conexión dedicada en autocommit** con `lock_timeout` y `statement_timeout` cortos. El mero vencimiento no revoca la propiedad (solo un *takeover* o el reaper); si no se puede renovar durante `LEASE/2`, el proceso se auto-cerca.
- `pipeline.py`: `claim_step`, escrituras cercadas por dueño y `fence`, `handoff_step` (pasos colectivos), `reap_abandoned_steps` (solo lease vencido, re-verificación tras bloquear, mismo orden de bloqueo que el claim), `Idempotency-Key`.
- `locks.py` + `fencing.py` (nuevo) + `sql/ddl/06_dw_fencing.sql`: token de PostgreSQL, validado en el recurso dentro de la transacción de escritura; fila sembrada en el DDL (sin carrera de creación); falla cerrada si falta.
- `outbox.py`, `two_phase.py`, `messaging.py` (`Deferred`: un paso ocupado se reencola **sin consumir reintentos**), `events.py`, `service.py`; `mypy` pasó de 30 errores a **0** y es bloqueante.
- `gold-loader`, `silver-worker`: integración del cercado, del lease y del traspaso colectivo.

**Datos:** `load_ml_results.py` (error real propaga; purga solo tablas con datos nuevos; una transacción), `silver_digemid_detalle.py`, `sql/catalog/01_catalog.sql` (migración idempotente, probada desde el esquema anterior con datos).

**Seguridad e infraestructura:** `terraform/modules/compute` (Docker, IMDSv2, disco cifrado), `api-service` (`fail_point`, validación, 429/503/504, errores genéricos), handler móvil, `nginx/private-cloud.conf`, `compose.private-cloud.yaml` (puertos), `k8s/base/config.yaml`, `scripts/setup_ssl.sh`, `scripts/outbox_admin.sh`, `scripts/validate_env.py`.

**Calidad:** `pyproject.toml` (ruff con reglas elegidas por su valor para detectar defectos; las cosméticas —227 de modernización de anotaciones y 113 de espacios— se excluyeron a propósito: 431 avisos medidos), `.gitattributes`, `.editorconfig`, `.pre-commit-config.yaml`, `.gitleaks.toml`, `.github/dependabot.yml`, `tools/`, `scripts/validate.py`, tres workflows.

## 6. Resultados de validación

| Comando | Resultado |
|---|---|
| `python scripts/validate.py pr --skip-builds` | **377 resultados, 0 fallos, 0 avisos** (4 min 21 s) |
| `python scripts/validate.py integration` | **pasa** — 33 pruebas contra PostgreSQL real (lease, cercado, outbox, migración) |
| `python scripts/validate.py selftest` | **10/10** defectos sembrados detectados |
| `pytest tests/unit` (en `python:3.11-slim` con las dependencias de producción) | **224 pasan** (línea base: 66) |
| `python scripts/validate.py builds` | **3 imágenes construidas** (521 s); *no repetido tras los últimos cambios de código; los Dockerfile no cambiaron* |
| Prueba de mutación (5 defectos reintroducidos) | **4 detectados**; 1 mutante equivalente |
| `tsc --noEmit` de la app móvil, carga de DAG con `DagBag` | **pasan** |

## 7. Mediciones, estimaciones y lo que falta medir

**Medido** (este entorno):

| Dato | Valor |
|---|---|
| Imagen `minsa-python` / `minsa-realtime` / Airflow (Dockerfile raíz) / herramientas Python | **1.38 GB / 213 MB / 2.54 GB / 1.49 GB** (mi estimación previa de la primera era 0.9–1.2 GB: subestimada) |
| Construcción de las 3 imágenes | 521 s |
| `bash -n` en Linux sobre el árbol de Windows | **7 de 8 scripts fallan por CRLF**; con contenido normalizado, 8/8 pasan |
| `nginx` del gateway: 80 peticiones rápidas a `/api/` | **38 devolvieron 429** (ráfaga 40 + 20 req/s); el token de `?token=` **no aparece** en el log; cabeceras `Server: nginx` (sin versión), `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` presentes y `X-Served-By` conservado |
| Lint | 431 avisos con el conjunto del plan; 227 de modernización y 113 de espacios → excluidos; 49 de defectos → corregidos |
| `yarn install --frozen-lockfile` de la app móvil | 108 s |

**Estimado** (supuestos y fuentes en [PLAN_DESPLIEGUE.md](PLAN_DESPLIEGUE.md)): Redshift Serverless a 4 RPU ≈ $1.50 por hora de consulta activa (tarifa de $0.375/RPU-hora, AWS Big Data Blog); IPv4 pública $0.005/h; demo completa de 3 días ≈ $12 (≈ $9 si el crédito de $300 de Redshift aplica). Los `mem_limit` del compose y las réplicas por defecto de la sesión anterior son **estimaciones no medidas**.

**Pendiente de validar** (no ejecutado en esta sesión):
- **Benchmarks antes/después (Fase 6 del plan):** el arnés `scripts/bench/` **no se construyó**. No hay mediciones periódicas de CPU/memoria por etapa, ni pruebas de carga, ni comparación de `INSERT` frente a `COPY`. **No se afirma ningún ahorro porcentual.**
- Redshift real: `COPY`, `DISTSTYLE ALL` en las tablas `pred_*`, `SYS_SERVERLESS_USAGE.charged_seconds` (retención de 7 días).
- Gemini: tokens reales, precio vigente (los $0.30/$2.50 por millón vistos vienen de agregadores, no de Google) y disponibilidad del modelo.
- El `user_data` en una EC2 real; el flujo completo del pipeline sobre RabbitMQ; copia de seguridad y restauración; reinicios con datos representativos.

## 8. Cobertura del plan aprobado

| Fase | Estado |
|---|---|
| 0. Respaldo, rama, `.gitattributes` | **Hecha** (respaldo del trabajo previo; rama `audit/hardening`; sin commits) |
| 1. Sistema de validación y CI | **Hecha** |
| 2. Concurrencia, lease, fencing | **Hecha en lo central**; **pendientes** `declare_topology()`, apagado limpio de consumidores, reconexión ante `RuntimeError`, `/health` real, `db.py` con `lock_timeout`, correcciones de SOAP y del gateway Node |
| 3. Idempotencia y observabilidad | **Parcial:** `Idempotency-Key` implementado (sin prueba de integración propia); **pendientes** contexto de log y `/metrics` |
| 4. Integridad de datos | **Parcial:** H08, H11 hechos; **pendientes** H07, H09, H10, H12, H13 y la firma de modelos |
| 5. Seguridad e infraestructura | **Parcial:** H01, H16, H18 (puertos), nginx, handler móvil; **pendientes** API Gateway y IAM en Terraform, `securityContext` de K8s |
| 6. Rendimiento y costos medidos | **No iniciada** (§7) |
| 7. Backups, restauración y recuperación | **No iniciada** |
| 8. Contratos, ML y migraciones | **Parcial:** validez de los esquemas y migración del catálogo; pendientes fixtures de eventos y reproducibilidad de ML |

## 9. Decisiones que requieren al usuario

- **Redshift público.** Mantenerlo público con SG restringido y usuarios `readonly`/`loader`, o VPC con endpoints (la Lambda en VPC necesita NAT, ≈ $32/mes). Contradice el bajo costo, por eso no se cambió.
- **SSH abierto.** `deploy_airflow.yml` entra por SSH desde runners de GitHub, que no tienen IP fija. Alternativa: SSM Session Manager + OIDC de GitHub.
- **Authorizer de la API móvil.** HTTP API no admite API keys: JWT (Cognito/Okta) o un secreto en cabecera validado en la Lambda.

## 10. Riesgos residuales

1. Los efectos en S3, correo y APIs externas no se pueden cercar: un worker que pierde el lease puede completar una subida o un envío antes de enterarse (ventana documentada; mitigaciones: claves deterministas, `ensure_owner()` antes de promover). Las escrituras condicionales de S3 no cubren sobrescritura y el soporte de SeaweedFS no está verificado.
2. Restaurar un backup puede hacer retroceder `fencing_tokens`; falla de forma segura (el DWH recuerda el mayor y rechaza al nuevo titular) pero bloquea las cargas hasta un `fencing_bump` que aún no existe como script.
3. Los workflows de despliegue no se ejecutaron (sin secretos); `needs: ci` y `plan -out` están validados por `actionlint`, no probados.
4. `Required reviewers` del entorno `prod` de GitHub: no se pudo comprobar (`gh` no instalado).
5. Airflow 2.9.1, `postgres:13` y `node:20` están al final de su soporte.

## 11. Roadmap priorizado

1. **H07 + H09 + H10** (integridad de Gold y de las notificaciones): son los que pueden dejar datos incorrectos sin error.
2. **Prueba de extremo a extremo** del pipeline sobre el stack (RabbitMQ + workers) con `scripts/demo_private_cloud.sh run`, `2pc after_prepare`, `dlq`: valida lo no cubierto de H06 y del cercado en el cargador Gold.
3. **H02** (throttling y authorizer) antes de exponer la API móvil.
4. **H12** (Bronze: SHA-256, manifiesto, ZIP) y **H13** (verificar `silver_reni`).
5. Arnés de benchmark y backups con restauración verificada (Fases 6 y 7).
6. Observabilidad (contexto de log, `/metrics`), `declare_topology()`, SOAP y gateway Node.
7. Añadir `integration` y `builds` completos a los workflows de despliegue.
