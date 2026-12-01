# Informe de validacion (nivel `pr`)

> GENERADO por `scripts/validate.py`. No editar a mano.

Archivos considerados: 272. Fecha: 2026-11-29 21:27:02

## Pasos de proyecto

| Validador | Alcance | Resultado | Detalle |
|---|---|---|---|
| eol | <proyecto> | PASS | ningun archivo del indice tiene CRLF |
| tool-digests | <proyecto> | PASS | todas las imagenes de herramientas fijadas por digest |
| gitleaks | <proyecto> | PASS | sin secretos fuera de la lista permitida (.gitleaks.toml) |
| cobertura | <proyecto> | PASS | 272 archivos cubiertos por un validador o una excepcion documentada |
| mypy | <proyecto> | PASS | services/common/minsa_dist sin errores de tipos |
| pytest | <proyecto> | PASS | =============================== warnings summary =============================== / ../usr/local/lib/python3.11/site-packages/starlette/testclient.py:40 /   /usr/local/lib/python3.11/site-packages/starlette/testclient.py:40: DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated, use anyio.from_thread.BlockingPortal instead. /     _PortalFactoryType = typing.Callable[[], typing.ContextManager[anyio.abc.BlockingPortal]] / -- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html / 224 passed, 1 warning in 12.09s |
| node-test | services/realtime-gateway | PASS | # duration_ms 370.488905 / npm notice / npm notice New major version of npm available! 10.8.2 -> 12.2.3 / npm notice Changelog: https://github.com/npm/cli/releases/tag/v12.2.3 / npm notice To update run: npm install -g npm@12.2.3 / npm notice |
| terraform-validate | terraform | PASS | Success! The configuration is valid. |
| terraform-validate | terraform/bootstrap | PASS | Success! The configuration is valid. |
| kustomize | k8s/overlays/dev | PASS |  |
| dagbag | dags/ | PASS | [[34m2026-11-30T02:25:37.310+0000[0m] {[34mdagbag.py:[0m545} INFO[0m - Filling up the DagBag from /work/dags[0m / DAGS minsa_bronze_dag,minsa_event_pipeline_dag,minsa_gold_dag,minsa_ml_infer_dag,minsa_ml_train_dag,minsa_silver_dag |

## Por archivo

| Archivo | Validador | Resultado | Detalle |
|---|---|---|---|
| `.dockerignore` | — | SKIP | higiene del repositorio |
| `.editorconfig` | — | SKIP | higiene del repositorio |
| `.env.example` | validate-env | SKIP | validador de otro nivel |
| `.gitattributes` | — | SKIP | higiene del repositorio (la valida test_repo_hygiene) |
| `.github/dependabot.yml` | yaml | PASS |  |
| `.github/workflows/ci.yml` | yaml | PASS |  |
| `.github/workflows/ci.yml` | actionlint | PASS |  |
| `.github/workflows/deploy_airflow.yml` | yaml | PASS |  |
| `.github/workflows/deploy_airflow.yml` | actionlint | PASS |  |
| `.github/workflows/deploy_infra.yml` | yaml | PASS |  |
| `.github/workflows/deploy_infra.yml` | actionlint | PASS |  |
| `.gitignore` | — | SKIP | higiene del repositorio |
| `.gitleaks.toml` | toml | PASS |  |
| `.pre-commit-config.yaml` | yaml | PASS |  |
| `Dockerfile` | hadolint | PASS |  (+2 avisos no bloqueantes) |
| `README.md` | — | SKIP | documentacion (texto) |
| `compose.private-cloud.yaml` | yaml | PASS |  |
| `compose.private-cloud.yaml` | compose-config | PASS |  |
| `compose.yaml` | yaml | PASS |  |
| `compose.yaml` | compose-config | PASS | time="2026-11-29T21:25:00-05:00" level=warning msg="The \"AWS_SECRET_ACCESS_KEY\" variable is not set. Defaulting to a blank string." / time="2026-11-29T21:25:00-05:00" level=warning msg="The \"S3_BUCKET\" variable is not set. Defaulting to a blank string." / time="2026-11-29T21:25:00-05:00" level=warning msg="The \"RDS_HOST\" variable is not set. Defaulting to a blank string." / time="2026-11-29T21:25:00-05:00" level=warning msg="The \"RDS_USER\" variable is not set. Defaulting to a blank string." / time="2026-11-29T21:25:00-05:00" level=warning msg="The \"RDS_PASSWORD\" variable is not set.  |
| `contracts/events/envelope.schema.json` | json | PASS |  |
| `contracts/events/pipeline.run.schema.json` | json | PASS |  |
| `contracts/events/silver.partition.schema.json` | json | PASS |  |
| `contracts/events/step.request.schema.json` | json | PASS |  |
| `contracts/events/step.status.schema.json` | json | PASS |  |
| `contracts/events/tx.schema.json` | json | PASS |  |
| `contracts/soap/minsa.wsdl` | xml | PASS |  |
| `contracts/xml/alertas.xsd` | xml | PASS |  |
| `dags/minsa_bronze_dag.py` | ast | PASS |  |
| `dags/minsa_bronze_dag.py` | ruff | PASS |  |
| `dags/minsa_event_pipeline_dag.py` | ast | PASS |  |
| `dags/minsa_event_pipeline_dag.py` | ruff | PASS |  |
| `dags/minsa_gold_dag.py` | ast | PASS |  |
| `dags/minsa_gold_dag.py` | ruff | PASS |  |
| `dags/minsa_ml_infer_dag.py` | ast | PASS |  |
| `dags/minsa_ml_infer_dag.py` | ruff | PASS |  |
| `dags/minsa_ml_train_dag.py` | ast | PASS |  |
| `dags/minsa_ml_train_dag.py` | ruff | PASS |  |
| `dags/minsa_silver_dag.py` | ast | PASS |  |
| `dags/minsa_silver_dag.py` | ruff | PASS |  |
| `dags/ml_config.py` | ast | PASS |  |
| `dags/ml_config.py` | ruff | PASS |  |
| `dags/sensors/__init__.py` | ast | PASS |  |
| `dags/sensors/__init__.py` | ruff | PASS |  |
| `dags/sensors/pipeline_run_sensor.py` | ast | PASS |  |
| `dags/sensors/pipeline_run_sensor.py` | ruff | PASS |  |
| `deploy/private-cloud/aws/config` | ini | PASS |  |
| `deploy/private-cloud/keycloak/minsa-realm.json` | json | PASS |  |
| `deploy/private-cloud/rabbitmq/90-minsa.conf` | integration | SKIP | validador de otro nivel |
| `deploy/private-cloud/seaweedfs/s3.json` | json | PASS |  |
| `docs/APP_MOVIL.md` | — | SKIP | documentacion (texto) |
| `docs/ARQUITECTURA.md` | — | SKIP | documentacion (texto) |
| `docs/DESPLIEGUE.md` | — | SKIP | documentacion (texto) |
| `docs/GITHUB_ACTIONS_CONFIG.md` | — | SKIP | documentacion (texto) |
| `docs/LOCAL_SETUP.md` | — | SKIP | documentacion (texto) |
| `docs/MACHINE_LEARNING.md` | — | SKIP | documentacion (texto) |
| `docs/PLAN_DESPLIEGUE.md` | — | SKIP | documentacion (texto) |
| `docs/SISTEMAS_DISTRIBUIDOS.md` | — | SKIP | documentacion (texto) |
| `docs/diagramas/arquitectura-dark.png` | — | SKIP | imagen |
| `docs/diagramas/arquitectura.html` | — | SKIP | recurso estatico |
| `docs/diagramas/arquitectura.png` | — | SKIP | imagen |
| `docs/evidencias/ws-demo-alerta-push.png` | — | SKIP | imagen |
| `docs/evidencias/ws-demo-corrida-completa.png` | — | SKIP | imagen |
| `k8s/addons/metrics-server.yaml` | yaml | PASS |  |
| `k8s/addons/metrics-server.yaml` | kubeconform | PASS | Summary: 9 resources found in 1 file - Valid: 9, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/apis.yaml` | yaml | PASS |  |
| `k8s/base/apis.yaml` | kubeconform | PASS | Summary: 6 resources found in 1 file - Valid: 6, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/config.yaml` | yaml | PASS |  |
| `k8s/base/config.yaml` | kubeconform | PASS | Summary: 2 resources found in 1 file - Valid: 2, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/hpa.yaml` | yaml | PASS |  |
| `k8s/base/hpa.yaml` | kubeconform | PASS | Summary: 1 resource found in 1 file - Valid: 1, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/infra-messaging.yaml` | yaml | PASS |  |
| `k8s/base/infra-messaging.yaml` | kubeconform | PASS | Summary: 6 resources found in 1 file - Valid: 6, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/infra-postgres.yaml` | yaml | PASS |  |
| `k8s/base/infra-postgres.yaml` | kubeconform | PASS | Summary: 4 resources found in 1 file - Valid: 4, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/infra-storage.yaml` | yaml | PASS |  |
| `k8s/base/infra-storage.yaml` | kubeconform | PASS | Summary: 4 resources found in 1 file - Valid: 4, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/ingress.yaml` | yaml | PASS |  |
| `k8s/base/ingress.yaml` | kubeconform | PASS | Summary: 1 resource found in 1 file - Valid: 1, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/kustomization.yaml` | yaml | PASS |  |
| `k8s/base/namespace.yaml` | yaml | PASS |  |
| `k8s/base/namespace.yaml` | kubeconform | PASS | Summary: 1 resource found in 1 file - Valid: 1, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/base/workers.yaml` | yaml | PASS |  |
| `k8s/base/workers.yaml` | kubeconform | PASS | Summary: 4 resources found in 1 file - Valid: 4, Invalid: 0, Errors: 0, Skipped: 0 |
| `k8s/overlays/dev/kustomization.yaml` | yaml | PASS |  |
| `mobile/.env.example` | validate-env | SKIP | validador de otro nivel |
| `mobile/App.tsx` | tsc | PASS |  |
| `mobile/README.md` | — | SKIP | documentacion (texto) |
| `mobile/app.config.js` | node-check | PASS |  |
| `mobile/app.json` | json | PASS |  |
| `mobile/assets/adaptive-icon.png` | — | SKIP | imagen |
| `mobile/assets/favicon.png` | — | SKIP | imagen |
| `mobile/assets/generate_assets.py` | ast | PASS |  |
| `mobile/assets/generate_assets.py` | ruff | PASS |  |
| `mobile/assets/icon.png` | — | SKIP | imagen |
| `mobile/assets/notification-icon.png` | — | SKIP | imagen |
| `mobile/assets/splash.png` | — | SKIP | imagen |
| `mobile/babel.config.js` | node-check | PASS |  |
| `mobile/components/Markdown.tsx` | tsc | PASS |  |
| `mobile/eas.json` | json | PASS |  |
| `mobile/lib/api.ts` | tsc | PASS |  |
| `mobile/lib/departamentos.ts` | tsc | PASS |  |
| `mobile/lib/markdown.ts` | tsc | PASS |  |
| `mobile/lib/notifications.ts` | tsc | PASS |  |
| `mobile/lib/realtime.ts` | tsc | PASS |  |
| `mobile/lib/types.ts` | tsc | PASS |  |
| `mobile/package.json` | json | PASS |  |
| `mobile/screens/AlertasScreen.tsx` | tsc | PASS |  |
| `mobile/screens/PrediccionesScreen.tsx` | tsc | PASS |  |
| `mobile/screens/SimuladorScreen.tsx` | tsc | PASS |  |
| `mobile/tsconfig.json` | json | PASS |  |
| `mobile/yarn.lock` | yarn-frozen | PASS |  |
| `nginx/airflow.conf` | nginx-t | PASS | nginx: the configuration file /tmp/nginx.conf syntax is ok / nginx: configuration file /tmp/nginx.conf test is successful |
| `nginx/private-cloud.conf` | nginx-t | PASS | nginx: the configuration file /tmp/nginx.conf syntax is ok / nginx: configuration file /tmp/nginx.conf test is successful |
| `power_bi/BI_Dashboards_Grupo_5.pbix` | — | SKIP | binario de Power BI |
| `power_bi/BI_Dashboards_Grupo_5_up.pbix` | — | SKIP | binario de Power BI |
| `power_bi/BI_Dashboards_Grupo_5_update_up.pbix` | — | SKIP | binario de Power BI |
| `power_bi/BI_Dashboards_Grupo_5_update_up_up.pbix` | — | SKIP | binario de Power BI |
| `pyproject.toml` | toml | PASS |  |
| `pytest.ini` | ini | PASS |  |
| `requirements-dev.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `requirements.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `scripts/check_syntax.py` | ast | PASS |  |
| `scripts/check_syntax.py` | ruff | PASS |  |
| `scripts/check_tool_digests.py` | ast | PASS |  |
| `scripts/check_tool_digests.py` | ruff | PASS |  |
| `scripts/demo_private_cloud.sh` | bash-n | PASS |  |
| `scripts/demo_private_cloud.sh` | shellcheck | PASS |  |
| `scripts/deploy_lambdas.sh` | bash-n | PASS |  |
| `scripts/deploy_lambdas.sh` | shellcheck | PASS |  |
| `scripts/deploy_mobile_api.sh` | bash-n | PASS |  |
| `scripts/deploy_mobile_api.sh` | shellcheck | PASS |  |
| `scripts/hybrid_sync.sh` | bash-n | PASS |  |
| `scripts/hybrid_sync.sh` | shellcheck | PASS |  |
| `scripts/k8s_up.sh` | bash-n | PASS |  |
| `scripts/k8s_up.sh` | shellcheck | PASS |  |
| `scripts/outbox_admin.sh` | bash-n | PASS |  |
| `scripts/outbox_admin.sh` | shellcheck | PASS |  |
| `scripts/setup_local.sh` | bash-n | PASS |  |
| `scripts/setup_local.sh` | shellcheck | PASS |  |
| `scripts/setup_ssl.sh` | bash-n | PASS |  |
| `scripts/setup_ssl.sh` | shellcheck | PASS |  |
| `scripts/soap_client_demo.py` | ast | PASS |  |
| `scripts/soap_client_demo.py` | ruff | PASS |  |
| `scripts/validate.py` | ast | PASS |  |
| `scripts/validate.py` | ruff | PASS |  |
| `scripts/validate.sh` | bash-n | PASS |  |
| `scripts/validate.sh` | shellcheck | PASS |  |
| `scripts/validate_env.py` | ast | PASS |  |
| `scripts/validate_env.py` | ruff | PASS |  |
| `services/api-service/main.py` | ast | PASS |  |
| `services/api-service/main.py` | ruff | PASS |  |
| `services/common/minsa_dist/__init__.py` | ast | PASS |  |
| `services/common/minsa_dist/__init__.py` | ruff | PASS |  |
| `services/common/minsa_dist/auth.py` | ast | PASS |  |
| `services/common/minsa_dist/auth.py` | ruff | PASS |  |
| `services/common/minsa_dist/db.py` | ast | PASS |  |
| `services/common/minsa_dist/db.py` | ruff | PASS |  |
| `services/common/minsa_dist/ddl.py` | ast | PASS |  |
| `services/common/minsa_dist/ddl.py` | ruff | PASS |  |
| `services/common/minsa_dist/discovery.py` | ast | PASS |  |
| `services/common/minsa_dist/discovery.py` | ruff | PASS |  |
| `services/common/minsa_dist/events.py` | ast | PASS |  |
| `services/common/minsa_dist/events.py` | ruff | PASS |  |
| `services/common/minsa_dist/fencing.py` | ast | PASS |  |
| `services/common/minsa_dist/fencing.py` | ruff | PASS |  |
| `services/common/minsa_dist/leases.py` | ast | PASS |  |
| `services/common/minsa_dist/leases.py` | ruff | PASS |  |
| `services/common/minsa_dist/locks.py` | ast | PASS |  |
| `services/common/minsa_dist/locks.py` | ruff | PASS |  |
| `services/common/minsa_dist/logs.py` | ast | PASS |  |
| `services/common/minsa_dist/logs.py` | ruff | PASS |  |
| `services/common/minsa_dist/messaging.py` | ast | PASS |  |
| `services/common/minsa_dist/messaging.py` | ruff | PASS |  |
| `services/common/minsa_dist/outbox.py` | ast | PASS |  |
| `services/common/minsa_dist/outbox.py` | ruff | PASS |  |
| `services/common/minsa_dist/pipeline.py` | ast | PASS |  |
| `services/common/minsa_dist/pipeline.py` | ruff | PASS |  |
| `services/common/minsa_dist/service.py` | ast | PASS |  |
| `services/common/minsa_dist/service.py` | ruff | PASS |  |
| `services/common/minsa_dist/storage.py` | ast | PASS |  |
| `services/common/minsa_dist/storage.py` | ruff | PASS |  |
| `services/common/minsa_dist/two_phase.py` | ast | PASS |  |
| `services/common/minsa_dist/two_phase.py` | ruff | PASS |  |
| `services/common/minsa_dist/xmlcodec.py` | ast | PASS |  |
| `services/common/minsa_dist/xmlcodec.py` | ruff | PASS |  |
| `services/gold-loader/main.py` | ast | PASS |  |
| `services/gold-loader/main.py` | ruff | PASS |  |
| `services/ingest-worker/main.py` | ast | PASS |  |
| `services/ingest-worker/main.py` | ruff | PASS |  |
| `services/ml-worker/main.py` | ast | PASS |  |
| `services/ml-worker/main.py` | ruff | PASS |  |
| `services/python.Dockerfile` | hadolint | PASS |  (+2 avisos no bloqueantes) |
| `services/realtime-gateway/.dockerignore` | — | SKIP | higiene del repositorio |
| `services/realtime-gateway/Dockerfile` | hadolint | PASS |  |
| `services/realtime-gateway/package-lock.json` | json | PASS |  |
| `services/realtime-gateway/package.json` | json | PASS |  |
| `services/realtime-gateway/public/index.html` | — | SKIP | recurso estatico |
| `services/realtime-gateway/server.js` | node-check | PASS |  |
| `services/realtime-gateway/streams.js` | node-check | PASS |  |
| `services/realtime-gateway/test/streams.test.js` | node-check | PASS |  |
| `services/requirements.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `services/silver-worker/main.py` | ast | PASS |  |
| `services/silver-worker/main.py` | ruff | PASS |  |
| `services/soap-service/main.py` | ast | PASS |  |
| `services/soap-service/main.py` | ruff | PASS |  |
| `sql/catalog/01_catalog.sql` | integration | SKIP | validador de otro nivel |
| `sql/ddl/01_dimensiones.sql` | pytest | SKIP | validador de otro nivel |
| `sql/ddl/02_hechos.sql` | pytest | SKIP | validador de otro nivel |
| `sql/ddl/03_ml_normalized.sql` | pytest | SKIP | validador de otro nivel |
| `sql/ddl/04_ml_anemia_risk.sql` | pytest | SKIP | validador de otro nivel |
| `sql/ddl/05_pred_cobertura_medicamento.sql` | pytest | SKIP | validador de otro nivel |
| `sql/ddl/06_dw_fencing.sql` | pytest | SKIP | validador de otro nivel |
| `src/01_bronze/common/__init__.py` | ast | PASS |  |
| `src/01_bronze/common/__init__.py` | ruff | PASS |  |
| `src/01_bronze/common/audit/__init__.py` | ast | PASS |  |
| `src/01_bronze/common/audit/__init__.py` | ruff | PASS |  |
| `src/01_bronze/common/audit/audit_logger.py` | ast | PASS |  |
| `src/01_bronze/common/audit/audit_logger.py` | ruff | PASS |  |
| `src/01_bronze/common/config.py` | ast | PASS |  |
| `src/01_bronze/common/config.py` | ruff | PASS |  |
| `src/01_bronze/common/sources/__init__.py` | ast | PASS |  |
| `src/01_bronze/common/sources/__init__.py` | ruff | PASS |  |
| `src/01_bronze/common/sources/cie10_source.py` | ast | PASS |  |
| `src/01_bronze/common/sources/cie10_source.py` | ruff | PASS |  |
| `src/01_bronze/common/sources/digemid_source.py` | ast | PASS |  |
| `src/01_bronze/common/sources/digemid_source.py` | ruff | PASS |  |
| `src/01_bronze/common/sources/renipress_source.py` | ast | PASS |  |
| `src/01_bronze/common/sources/renipress_source.py` | ruff | PASS |  |
| `src/01_bronze/common/sources/sien_his_source.py` | ast | PASS |  |
| `src/01_bronze/common/sources/sien_his_source.py` | ruff | PASS |  |
| `src/01_bronze/common/storage/__init__.py` | ast | PASS |  |
| `src/01_bronze/common/storage/__init__.py` | ruff | PASS |  |
| `src/01_bronze/common/storage/s3_client.py` | ast | PASS |  |
| `src/01_bronze/common/storage/s3_client.py` | ruff | PASS |  |
| `src/01_bronze/common/utils/__init__.py` | ast | PASS |  |
| `src/01_bronze/common/utils/__init__.py` | ruff | PASS |  |
| `src/01_bronze/common/utils/logger.py` | ast | PASS |  |
| `src/01_bronze/common/utils/logger.py` | ruff | PASS |  |
| `src/01_bronze/common/utils/temp_manager.py` | ast | PASS |  |
| `src/01_bronze/common/utils/temp_manager.py` | ruff | PASS |  |
| `src/01_bronze/lambdas/cie10/handler.py` | ast | PASS |  |
| `src/01_bronze/lambdas/cie10/handler.py` | ruff | PASS |  |
| `src/01_bronze/lambdas/digemid/handler.py` | ast | PASS |  |
| `src/01_bronze/lambdas/digemid/handler.py` | ruff | PASS |  |
| `src/01_bronze/lambdas/mobile_api/handler.py` | ast | PASS |  |
| `src/01_bronze/lambdas/mobile_api/handler.py` | ruff | PASS |  |
| `src/01_bronze/lambdas/mobile_api/requirements.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `src/01_bronze/lambdas/renipress/handler.py` | ast | PASS |  |
| `src/01_bronze/lambdas/renipress/handler.py` | ruff | PASS |  |
| `src/01_bronze/lambdas/sien_his/handler.py` | ast | PASS |  |
| `src/01_bronze/lambdas/sien_his/handler.py` | ruff | PASS |  |
| `src/01_bronze/layer/requirements.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `src/02_silver/expectations/atenciones_anemia.json` | json | PASS |  |
| `src/02_silver/expectations/disponibilidad_eess.json` | json | PASS |  |
| `src/02_silver/expectations/establecimientos.json` | json | PASS |  |
| `src/02_silver/expectations/evaluaciones_dci.json` | json | PASS |  |
| `src/02_silver/expectations/stock_medicamentos.json` | json | PASS |  |
| `src/02_silver/silver_common.py` | ast | PASS |  |
| `src/02_silver/silver_common.py` | ruff | PASS |  |
| `src/02_silver/silver_dci.py` | ast | PASS |  |
| `src/02_silver/silver_dci.py` | ruff | PASS |  |
| `src/02_silver/silver_digemid.py` | ast | PASS |  |
| `src/02_silver/silver_digemid.py` | ruff | PASS |  |
| `src/02_silver/silver_digemid_detalle.py` | ast | PASS |  |
| `src/02_silver/silver_digemid_detalle.py` | ruff | PASS |  |
| `src/02_silver/silver_his.py` | ast | PASS |  |
| `src/02_silver/silver_his.py` | ruff | PASS |  |
| `src/02_silver/silver_reni.py` | ast | PASS |  |
| `src/02_silver/silver_reni.py` | ruff | PASS |  |
| `src/03_gold/gold_common.py` | ast | PASS |  |
| `src/03_gold/gold_common.py` | ruff | PASS |  |
| `src/03_gold/load_dci.py` | ast | PASS |  |
| `src/03_gold/load_dci.py` | ruff | PASS |  |
| `src/03_gold/load_digemid.py` | ast | PASS |  |
| `src/03_gold/load_digemid.py` | ruff | PASS |  |
| `src/03_gold/load_digemid_detalle.py` | ast | PASS |  |
| `src/03_gold/load_digemid_detalle.py` | ruff | PASS |  |
| `src/03_gold/load_ml_results.py` | ast | PASS |  |
| `src/03_gold/load_ml_results.py` | ruff | PASS |  |
| `src/03_gold/load_to_rds.py` | ast | PASS |  |
| `src/03_gold/load_to_rds.py` | ruff | PASS |  |
| `src/alerts/__init__.py` | ast | PASS |  |
| `src/alerts/__init__.py` | ruff | PASS |  |
| `src/alerts/email_alerts.py` | ast | PASS |  |
| `src/alerts/email_alerts.py` | ruff | PASS |  |
| `src/ml/_ml_common.py` | ast | PASS |  |
| `src/ml/_ml_common.py` | ruff | PASS |  |
| `src/ml/infer_anemia.py` | ast | PASS |  |
| `src/ml/infer_anemia.py` | ruff | PASS |  |
| `src/ml/infer_anomaly.py` | ast | PASS |  |
| `src/ml/infer_anomaly.py` | ruff | PASS |  |
| `src/ml/infer_digemid.py` | ast | PASS |  |
| `src/ml/infer_digemid.py` | ruff | PASS |  |
| `src/ml/train_anemia_model.py` | ast | PASS |  |
| `src/ml/train_anemia_model.py` | ruff | PASS |  |
| `src/ml/train_anemia_risk_model.py` | ast | PASS |  |
| `src/ml/train_anemia_risk_model.py` | ruff | PASS |  |
| `src/ml/train_anomaly_model.py` | ast | PASS |  |
| `src/ml/train_anomaly_model.py` | ruff | PASS |  |
| `src/ml/train_digemid_model.py` | ast | PASS |  |
| `src/ml/train_digemid_model.py` | ruff | PASS |  |
| `src/streamlit/.streamlit/config.toml` | toml | PASS |  |
| `src/streamlit/README.md` | — | SKIP | documentacion (texto) |
| `src/streamlit/app.py` | ast | PASS |  |
| `src/streamlit/app.py` | ruff | PASS |  |
| `src/streamlit/lib/__init__.py` | ast | PASS |  |
| `src/streamlit/lib/__init__.py` | ruff | PASS |  |
| `src/streamlit/lib/gemini.py` | ast | PASS |  |
| `src/streamlit/lib/gemini.py` | ruff | PASS |  |
| `src/streamlit/lib/pdf_report.py` | ast | PASS |  |
| `src/streamlit/lib/pdf_report.py` | ruff | PASS |  |
| `src/streamlit/lib/redshift.py` | ast | PASS |  |
| `src/streamlit/lib/redshift.py` | ruff | PASS |  |
| `src/streamlit/lib/simulador.py` | ast | PASS |  |
| `src/streamlit/lib/simulador.py` | ruff | PASS |  |
| `src/streamlit/requirements.txt` | pip-audit | SKIP | lista de dependencias o texto plano |
| `src/streamlit/styles.py` | ast | PASS |  |
| `src/streamlit/styles.py` | ruff | PASS |  |
| `src/streamlit/views/__init__.py` | ast | PASS |  |
| `src/streamlit/views/__init__.py` | ruff | PASS |  |
| `src/streamlit/views/dashboard.py` | ast | PASS |  |
| `src/streamlit/views/dashboard.py` | ruff | PASS |  |
| `src/streamlit/views/pipeline.py` | ast | PASS |  |
| `src/streamlit/views/pipeline.py` | ruff | PASS |  |
| `src/streamlit/views/predicciones.py` | ast | PASS |  |
| `src/streamlit/views/predicciones.py` | ruff | PASS |  |
| `src/streamlit/views/simulador.py` | ast | PASS |  |
| `src/streamlit/views/simulador.py` | ruff | PASS |  |
| `src/streamlit/views/stock.py` | ast | PASS |  |
| `src/streamlit/views/stock.py` | ruff | PASS |  |
| `terraform/.terraform.lock.hcl` | terraform | SKIP | validador de otro nivel |
| `terraform/backend.tf` | terraform-fmt | PASS |  |
| `terraform/bootstrap/.terraform.lock.hcl` | terraform | SKIP | validador de otro nivel |
| `terraform/bootstrap/main.tf` | terraform-fmt | PASS |  |
| `terraform/bootstrap/outputs.tf` | terraform-fmt | PASS |  |
| `terraform/bootstrap/variables.tf` | terraform-fmt | PASS |  |
| `terraform/bootstrap/versions.tf` | terraform-fmt | PASS |  |
| `terraform/build/.gitkeep` | — | SKIP | marcador de directorio vacio |
| `terraform/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/api_gateway/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/batch/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/cloudwatch/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/compute/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/iam/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/lambda/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/redshift/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/s3/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/sagemaker/main.tf` | terraform-fmt | PASS |  |
| `terraform/modules/secrets/main.tf` | terraform-fmt | PASS |  |
| `terraform/outputs.tf` | terraform-fmt | PASS |  |
| `terraform/terraform.tfvars.example` | terraform | SKIP | validador de otro nivel |
| `terraform/variables.tf` | terraform-fmt | PASS |  |
| `terraform/versions.tf` | terraform-fmt | PASS |  |
| `tests/compose.audit.yaml` | yaml | PASS |  |
| `tests/conftest.py` | ast | PASS |  |
| `tests/conftest.py` | ruff | PASS |  |
| `tests/fixtures/catalog_schema_v1.sql` | integration | SKIP | validador de otro nivel |
| `tests/integration/db/conftest.py` | ast | PASS |  |
| `tests/integration/db/conftest.py` | ruff | PASS |  |
| `tests/integration/db/dbhelpers.py` | ast | PASS |  |
| `tests/integration/db/dbhelpers.py` | ruff | PASS |  |
| `tests/integration/db/test_catalog_migration.py` | ast | PASS |  |
| `tests/integration/db/test_catalog_migration.py` | ruff | PASS |  |
| `tests/integration/db/test_fencing.py` | ast | PASS |  |
| `tests/integration/db/test_fencing.py` | ruff | PASS |  |
| `tests/integration/db/test_outbox_dead.py` | ast | PASS |  |
| `tests/integration/db/test_outbox_dead.py` | ruff | PASS |  |
| `tests/integration/db/test_step_leases.py` | ast | PASS |  |
| `tests/integration/db/test_step_leases.py` | ruff | PASS |  |
| `tests/integration/test_private_cloud.py` | ast | PASS |  |
| `tests/integration/test_private_cloud.py` | ruff | PASS |  |
| `tests/unit/test_api_service.py` | ast | PASS |  |
| `tests/unit/test_api_service.py` | ruff | PASS |  |
| `tests/unit/test_auth.py` | ast | PASS |  |
| `tests/unit/test_auth.py` | ruff | PASS |  |
| `tests/unit/test_contracts_schemas.py` | ast | PASS |  |
| `tests/unit/test_contracts_schemas.py` | ruff | PASS |  |
| `tests/unit/test_dags_static.py` | ast | PASS |  |
| `tests/unit/test_dags_static.py` | ruff | PASS |  |
| `tests/unit/test_ddl.py` | ast | PASS |  |
| `tests/unit/test_ddl.py` | ruff | PASS |  |
| `tests/unit/test_discovery.py` | ast | PASS |  |
| `tests/unit/test_discovery.py` | ruff | PASS |  |
| `tests/unit/test_env_consistency.py` | ast | PASS |  |
| `tests/unit/test_env_consistency.py` | ruff | PASS |  |
| `tests/unit/test_events.py` | ast | PASS |  |
| `tests/unit/test_events.py` | ruff | PASS |  |
| `tests/unit/test_expectations.py` | ast | PASS |  |
| `tests/unit/test_expectations.py` | ruff | PASS |  |
| `tests/unit/test_load_ml_results.py` | ast | PASS |  |
| `tests/unit/test_load_ml_results.py` | ruff | PASS |  |
| `tests/unit/test_locks.py` | ast | PASS |  |
| `tests/unit/test_locks.py` | ruff | PASS |  |
| `tests/unit/test_messaging.py` | ast | PASS |  |
| `tests/unit/test_messaging.py` | ruff | PASS |  |
| `tests/unit/test_mobile_api_handler.py` | ast | PASS |  |
| `tests/unit/test_mobile_api_handler.py` | ruff | PASS |  |
| `tests/unit/test_pipeline_graph.py` | ast | PASS |  |
| `tests/unit/test_pipeline_graph.py` | ruff | PASS |  |
| `tests/unit/test_repo_hygiene.py` | ast | PASS |  |
| `tests/unit/test_repo_hygiene.py` | ruff | PASS |  |
| `tests/unit/test_scatter_periodos.py` | ast | PASS |  |
| `tests/unit/test_scatter_periodos.py` | ruff | PASS |  |
| `tests/unit/test_soap.py` | ast | PASS |  |
| `tests/unit/test_soap.py` | ruff | PASS |  |
| `tests/unit/test_two_phase.py` | ast | PASS |  |
| `tests/unit/test_two_phase.py` | ruff | PASS |  |
| `tests/unit/test_user_data.py` | ast | PASS |  |
| `tests/unit/test_user_data.py` | ruff | PASS |  |
| `tests/unit/test_validate_env.py` | ast | PASS |  |
| `tests/unit/test_validate_env.py` | ruff | PASS |  |
| `tests/unit/test_validation_coverage.py` | ast | PASS |  |
| `tests/unit/test_validation_coverage.py` | ruff | PASS |  |
| `tests/unit/test_xmlcodec.py` | ast | PASS |  |
| `tests/unit/test_xmlcodec.py` | ruff | PASS |  |
| `tools/docker-compose.tools.yml` | yaml | PASS |  |
| `tools/python/Dockerfile` | hadolint | PASS |  (+1 avisos no bloqueantes) |
