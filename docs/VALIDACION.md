# Validación automática del proyecto

Un único orquestador, [`scripts/validate.py`](../scripts/validate.py) (solo biblioteca estándar de Python), ejecuta **la misma batería en tu PC y en CI**. Cada herramienta corre en su propio contenedor, **fijado por digest** ([`tools/docker-compose.tools.yml`](../tools/docker-compose.tools.yml)), y el repositorio se monta de **solo lectura**: las herramientas nunca modifican tu árbol de trabajo.

```bash
python scripts/validate.py fast                          # segundos: lo que debe pasar antes de cada commit
python scripts/validate.py pr --skip-builds              # + tipos, pruebas, IaC, manifiestos, DAG, app móvil (~4 min)
python scripts/validate.py builds                        # construye las 3 imágenes Docker (~9 min la primera vez)
python scripts/validate.py integration                   # PostgreSQL + Redis reales en un proyecto aislado (~30 s)
python scripts/validate.py selftest                      # siembra defectos conocidos y exige que cada puerta los detecte
python scripts/validate.py pr --report docs/validation_report.md   # informe por archivo
```

Requisitos en el host: Docker y Python ≥ 3.9. `scripts/validate.sh` es un envoltorio que prueba cada candidato (`python3`, `python`, `py`) porque en Windows `python3` suele ser un alias de la Microsoft Store que existe pero no ejecuta nada.

## Qué corre en cada nivel y dónde

| Nivel | Qué comprueba | Dónde corre |
|---|---|---|
| **fast** | EOL del **índice** de git (sin CRLF) · imágenes de herramientas fijadas por digest · sintaxis **por archivo** (`ast`, JSON, YAML, TOML, XML, INI, `bash -n`) · `ruff` · `node --check` · `gitleaks` · cobertura de validadores | Local y CI (`ci.yml`, job *Fast*) |
| **pr** | todo `fast` + `shellcheck` · `hadolint` · `mypy` (bloqueante) · `pytest tests/unit` · pruebas de Node · Terraform `fmt` y `validate` · `docker compose config` · `kustomize` + `kubeconform` · `nginx -t` · `actionlint` · carga de DAG con `DagBag` en la imagen de Airflow · `yarn --frozen-lockfile` + `tsc` de la app móvil | Local y CI (job *PR*) |
| **builds** | construye `minsa-python`, `minsa-realtime` y la imagen de Airflow del `Dockerfile` raíz (la única que antes nunca se validaba) | CI (job *Build de imágenes*) |
| **integration** | `tests/integration/db` contra **PostgreSQL y Redis reales**: lease, cercado, outbox, migración del esquema | Local; CI por añadir (ver riesgos) |
| **selftest** | 10 defectos sembrados; cada puerta debe rechazarlos | CI (job *Autoprueba*) |

Los workflows de despliegue (`deploy_infra.yml`, `deploy_airflow.yml`) invocan `ci.yml` como workflow reutilizable y dependen de él (`needs: ci`): **no se despliega nada con el CI en rojo**. `deploy_infra` aplica el plan generado en el mismo job (`plan -out=tfplan` + `apply tfplan`) en lugar de `apply -auto-approve`, y `deploy_airflow` etiqueta la imagen con el SHA del commit además de `:latest`.

## Validación individual de cada archivo

`FILE_RULES` y `ALLOWLIST` de `scripts/validate.py` son la **única** fuente de verdad de «qué valida a cada tipo de archivo». El paso `cobertura` y `tests/unit/test_validation_coverage.py` fallan si un archivo rastreado (o recién creado) no tiene validador **ni una excepción documentada con su motivo**. Ya cazó un archivo mío sin cubrir. `--report` genera una tabla archivo → validador → resultado ([`validation_report.md`](validation_report.md), generado, no se edita a mano).

## Las puertas funcionan: `selftest` y prueba de mutación

Un validador que nunca falla no demuestra nada.

- **`selftest`** siembra 10 defectos (`cd` sin control de error, `WORKDIR` relativo, `except:` desnudo, cierre en bucle, manifiesto K8s inválido, `;` ausente en nginx, HCL inválido, un token con formato real de GitHub, un workflow inválido, YAML inválido) y exige que `shellcheck`, `hadolint`, `ruff`, `kubeconform`, `nginx -t`, `terraform validate`, `gitleaks`, `actionlint` y el parser YAML los rechacen. Resultado actual: **10/10**.
- **Prueba de mutación** (puntual, no automatizada): se reintroduce un defecto en una copia de `services/common` y se comprueba que la prueba de integración correspondiente falla. De 5 mutaciones, **4 se detectan**; la quinta (el reaper selecciona candidatos sin mirar el lease) es un *mutante equivalente*, porque la re-verificación posterior ya filtra. La primera ronda detectó solo 3 de 4 reales: faltaba una prueba de la carrera «el dueño reanuda el latido justo antes de que el reaper bloquee la corrida», que se añadió (`test_el_reaper_reverifica_el_lease_tras_bloquear_la_corrida`).

## Pruebas de integración aisladas

`validate.py integration` levanta **PostgreSQL ×2 y Redis** con `docker compose -p minsa-audit` y un override ([`tests/compose.audit.yaml`](../tests/compose.audit.yaml)) que **no publica ningún puerto** (`ports: !reset []`). Sus volúmenes (`minsa-audit_*`) son distintos de los de tu stack. El orquestador solo puede ejecutar `down -v` sobre ese proyecto (constante `AUDIT_PROJECT`), y las pruebas se **saltan por completo** salvo que el arnés fije `MINSA_AUDIT_ISOLATED=1`, porque una hace `DROP SCHEMA` y otra reinicia filas de cercado: contra un stack real serían destructivas.

## Herramientas fijadas y su actualización

Cada herramienta lleva `imagen:tag@sha256:…`. Dependabot (`.github/dependabot.yml`, ecosistema `docker-compose`, directorio `/tools`) propone tag y digest nuevos; `scripts/check_tool_digests.py` (paso `digests` de `fast`) **falla si alguna imagen pierde su digest**, de modo que la reproducibilidad no depende de que Dependabot se adelante. Para añadir una herramienta: `docker buildx imagetools inspect <imagen:tag> --format '{{.Manifest.Digest}}'` y añadirla al compose.

## Notas para Windows / Git Bash

- El árbol de trabajo tiene CRLF (`core.autocrlf=true`) pero el **índice** de git guarda LF. Lo que reciben CI, EC2 y cualquier `git clone` es el índice. Por eso `bash -n`, `shellcheck` y `hadolint` se alimentan con el contenido **normalizado a LF**, y el paso `eol` vigila que el índice nunca contenga CRLF. Con `text=True`, Python en Windows traduce `\n` a `\r\n` al escribir en un pipe: el orquestador pasa **bytes**.
- `.gitattributes` fija `eol=lf` en scripts, Dockerfiles, YAML, JSON y configuraciones (un patrón por línea; `*.sh|*.yml` no es sintaxis válida). Verificado: un clon con `core.autocrlf=true` deja CRLF **sin** el archivo y LF **con** él.
- **No uses `grep -c $'\r'` como evidencia de CR**: en este Git Bash devuelve el número de líneas aunque no haya ninguno. Usa Python o `git ls-files --eol`.
- Docker Hub limita las descargas anónimas (me bloqueó tras ~7 consultas): haz `docker login` antes de la primera ejecución.
- Espacio: las imágenes de herramientas ocupan unos 4 GB. La del entorno Python (`minsa-tools-python:dev`) se construye una vez (~5 min, 1.49 GB). Para liberar: `docker image rm minsa-tools-python:dev` y las de `tools/docker-compose.tools.yml`.

## Qué no valida (todavía)

- `terraform plan/apply` (sin credenciales; prohibido durante la auditoría): en CI lo hace `deploy_infra.yml`.
- Ejecución real del `user_data` en una EC2: se valida su sintaxis, sus propiedades y que las versiones fijadas **sean instalables** (`apt-get install --dry-run` en Ubuntu 22.04).
- Redshift y las Lambdas reales; el flujo completo del pipeline sobre el stack (RabbitMQ + workers + datos públicos): las pruebas de `tests/integration/test_private_cloud.py` existen pero requieren el stack completo y no se ejecutaron en esta auditoría.
- La carga real de DAG sí se hace, pero con `DagBag` y sin servicios; no ejecuta tareas.
