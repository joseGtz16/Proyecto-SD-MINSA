# Configuración de GitHub Actions

## API móvil y Gemini

En el repositorio abre **Settings → Secrets and variables → Actions**.
Configura los valores confidenciales en **Secrets** y la configuración pública
del proveedor de identidad en **Variables**.

| Valor | Dónde configurarlo | Uso |
|---|---|---|
| `GEMINI_API_KEY` | Repository secret | El flujo Deploy Infra lo pasa como `TF_VAR_gemini_api_key` al secreto `minsa/dw-credentials` y a la Lambda `minsa-mobile-api`. |
| `DIGEMID_UMBRAL_MESES` | Repository secret opcional | Umbral de cobertura, 2 meses por defecto. |
| `ANOMALY_SCORE_THRESHOLD` | Repository secret opcional | Respaldo para artefactos antiguos, 0.1 por defecto. |
| `MOBILE_ALERT_JWT_JSON` | Repository variable | Configuración del autorizador JWT exclusivo para correo. |

La API móvil de AWS no lee el archivo local. Para Streamlit y Docker usa
`GEMINI_API_KEY` en el archivo `.env` de la raíz. Para el mapa usa
`GOOGLE_MAPS_API_KEY` en `mobile/.env` y en el entorno correspondiente de EAS.
Consulta [la guía de la app](../mobile/README.md).

## Acceso al correo

Las cuatro rutas GET permanecen públicas. En ausencia de configuración JWT,
`POST /simular/alerta` exige una solicitud firmada con IAM y permisos de invocación.
La aplicación no firma con IAM. Para habilitar el envío desde el celular, usa
un proveedor OIDC que emita tokens de acceso JWT para los operadores autorizados.

Ejemplo de estructura de `MOBILE_ALERT_JWT_JSON` con valores ficticios

```json
{"issuer":"https://id.example.org/realms/minsa","audience":"minsa-api","scope":"alertas.enviar"}
```

Usa el emisor, la audiencia y el permiso reales. API Gateway comprueba el token y
el permiso. La Lambda exige identidad en el contexto del gateway. El cliente
permite ingresar el token temporal por HTTPS. No lo guardes en GitHub ni en el APK.
No hay una pantalla de inicio de sesión OIDC integrada.

## Despliegue de infraestructura

1. Verifica los secretos AWS, Redshift, SES, ECR, EC2, red y estado remoto
   referenciados en [deploy_infra.yml](../.github/workflows/deploy_infra.yml).
   Faltan valores obligatorios si no están definidos `REDSHIFT_PASSWORD`, `EC2_KEY_NAME`,
   `EC2_AMI_ID`, `SSH_ALLOWED_CIDR` y `ALERT_EMAIL`. Configura `SES_SENDER` y
   `SES_RECIPIENT` para entregar mensajes. Si falta `TF_STATE_BUCKET` se conserva el
   bucket de `terraform/backend.tf`. Confirma que corresponda a la cuenta antes de aplicar.
   Restringe el acceso al estado y los planes.
2. Los pull requests a main que cambian Terraform o las Lambdas generan un plan.
   Para una ejecución manual abre **Actions → Deploy Infra → Run workflow** desde
   `main` y deja desactivada la casilla `apply`. Revisa el plan y los costes.
3. Solo si corresponde, ejecuta el flujo desde main con `apply` activado. El
   trabajo de `prod` regenera y aplica un plan en esa misma ejecución. El plan
   puede diferir de la revisión anterior si cambió el estado o el código.
   Configura revisores del entorno en GitHub para exigir aprobación.
4. Verifica las lecturas y comprueba que un POST sin credenciales se rechaza
   antes de enviar correo. Para probar un token válido sin enviar mensajes usa
   las pruebas locales con SES simulado.

Un push ya no ejecuta Terraform apply. [Deploy Airflow](../.github/workflows/deploy_airflow.yml)
mantiene su disparador independiente, usa OIDC y SSM y conserva la configuración
de EC2. El entrenamiento corre en Batch. Revisa [AWS_ENV.md](AWS_ENV.md) para el
entorno del servidor y [MACHINE_LEARNING.md](MACHINE_LEARNING.md) antes de inferir.
