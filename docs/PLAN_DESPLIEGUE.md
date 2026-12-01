# 🚀 Plan de despliegue híbrido — MINSA

Guía para desplegar el sistema completo en la nube: la **nube pública** (AWS, con Terraform) y la **nube privada** (los contenedores de `compose.private-cloud.yaml`) en una máquina virtual, conectadas con `scripts/hybrid_sync.sh`. Complementa a [DESPLIEGUE.md](DESPLIEGUE.md), que detalla Gemini, Redshift, Streamlit y la app paso a paso; este documento cubre lo que falta: **costos, credenciales, IAM, prerrequisitos manuales, orden de despliegue y apagado**.

![Arquitectura](diagramas/arquitectura.png)

> ⚠️ **Todo lo de este documento genera costos en AWS.** Crea la alerta de presupuesto (paso 0) antes de cualquier otra cosa y apaga los recursos al terminar la demo (paso 12).

---

## Contenido

1. [Qué se despliega](#1-qué-se-despliega)
2. [Qué esperar](#2-qué-esperar)
3. [Costos estimados](#3-costos-estimados)
4. [Credenciales y secretos](#4-credenciales-y-secretos)
5. [Perfiles IAM](#5-perfiles-iam)
6. [Prerrequisitos que Terraform no crea](#6-prerrequisitos-que-terraform-no-crea)
7. [Paso a paso](#7-paso-a-paso)
8. [Riesgos y endurecimiento](#8-riesgos-y-endurecimiento)
9. [Checklist final](#9-checklist-final)

---

## 1. Qué se despliega

| Nube | Componente | Dónde está definido |
|---|---|---|
| **AWS** | 4 Lambdas Bronze (`cie10`, `renipress`, `sien_his`, `digemid`) + Layer común | `terraform/modules/lambda`, `scripts/deploy_lambdas.sh` |
| AWS | Lambda `mobile_api` + API Gateway HTTP (para la app móvil) | `terraform/modules/lambda`, `terraform/modules/api_gateway`, `scripts/deploy_mobile_api.sh` |
| AWS | AWS Batch sobre Fargate (Silver y ML), máx. 16 vCPU | `terraform/modules/batch` |
| AWS | Redshift Serverless (Gold / DWH), base 4 RPU (tope de autoescalado 8), **acceso público** | `terraform/modules/redshift` |
| AWS | EC2 `t3.medium` con Airflow + nginx + IP elástica | `terraform/modules/compute`, `compose.yaml`, `nginx/airflow.conf` |
| AWS | Secrets Manager, CloudWatch + SNS (alarmas), roles IAM, SageMaker (rol; Studio opcional) | `terraform/modules/{secrets,cloudwatch,iam,sagemaker}` |
| AWS | Estado remoto de Terraform: bucket S3 + tabla DynamoDB | `terraform/bootstrap` |
| **Nube privada** | 14 servicios (gateway nginx, API, SOAP, WebSocket, RabbitMQ, Consul, Redis, 2× PostgreSQL, SeaweedFS, workers) + perfiles `bi`, `airflow`, `auth` | `compose.private-cloud.yaml` |
| Nube privada | VM recomendada: EC2 `t3.large` (2 vCPU, 8 GB) con Ubuntu 22.04 y Docker | se crea a mano (no está en Terraform) |
| **Puente** | Sincronización S3 ↔ SeaweedFS con rclone | `scripts/hybrid_sync.sh` |
| CI/CD | `ci.yml`, `deploy_infra.yml` (Terraform), `deploy_airflow.yml` (EC2 + ECR) | `.github/workflows/` |

> **¿Por qué una VM aparte para la nube privada?** La nube privada necesita unos 8 GB de RAM, y la EC2 de Airflow (`t3.medium`, 4 GB) ya va justa con Airflow. Juntarlas provoca caídas por falta de memoria.

---

## 2. Qué esperar

| Etapa | Tiempo aproximado | Señal de que terminó bien |
|---|---|---|
| Bootstrap del estado (`terraform/bootstrap`) | 1-2 min | `terraform output` muestra `state_bucket` y `lock_table` |
| Build de los ZIP de Lambda | 2-5 min | `terraform/build/` tiene `layer.zip`, 4 ZIP bronze, `mobile_api.zip`, `mobile_api_layer.zip` |
| `terraform apply` | 10-20 min (Redshift es lo más lento) | Outputs: `redshift_endpoint`, `api_gateway_url`, `airflow_public_ip`, `airflow_url`, `secret_arn` |
| Arranque de la EC2 de Airflow + primer build | 10-15 min | `https://<airflow_public_ip>` muestra el login de Airflow (con advertencia del certificado autofirmado) |
| Nube privada en la VM (primer `up --build`) | 5-10 min | `http://<IP-VM>/api/docs` carga y Consul muestra los servicios en verde |
| Primera corrida del pipeline (modo muestra) | unos minutos | `estado: completed` (13 pasos, o 16 con ML) |

Outputs de Terraform que vas a usar después (`cd terraform && terraform output`):

- `redshift_endpoint`, `redshift_port`, `redshift_database` → `.env` (`RDS_HOST`, `RDS_PORT`, `RDS_DB`) y secretos de GitHub.
- `api_gateway_url` → `mobile/.env` (`EXPO_PUBLIC_API_URL`) para la app en modo AWS.
- `airflow_public_ip` → secreto `EC2_HOST` y acceso SSH.
- `sns_alerts_topic` → confirma la suscripción en el correo de `alert_email`.

---

## 3. Costos estimados

Precios de lista aproximados de **us-east-1**; **valídalos en la [AWS Pricing Calculator](https://calculator.aws/)** antes de desplegar, porque cambian.

| Servicio | Configuración del repo | Precio aproximado | Comentario |
|---|---|---|---|
| **Redshift Serverless** | base 4 RPU, tope 8 | ~$0.375 por RPU-hora → **~$1.50 por hora de actividad** (hasta ~$3 si autoescala a 8) | Cobra solo mientras ejecuta consultas, pero cada consulta factura como mínimo 60 s. **Es el mayor riesgo de costo**: Streamlit o Power BI abiertos y refrescando lo mantienen activo |
| EC2 Airflow | `t3.medium` 24/7 | ~$0.042/h → **~$30/mes** | Detenida no cobra cómputo |
| EC2 nube privada | `t3.large` 24/7 | ~$0.083/h → **~$61/mes** | Spot reduce ~60-70 % si aceptas interrupciones |
| EBS gp3 | 16 GB (Airflow) + ~40 GB (VM privada) | ~$0.08/GB-mes → **~$4.5/mes** | Se cobra aunque la instancia esté detenida |
| IPv4 públicas | IP elástica de Airflow + IP de la VM | ~$0.005/h c/u → **~$3.6/mes cada una** | La IP elástica se cobra aunque la instancia esté detenida |
| AWS Batch / Fargate | por corrida | ~$0.04 por vCPU-h + ~$0.0045 por GB-h | Centavos por corrida en modo muestra |
| Lambda + API Gateway | uso de demo | ~$0 (capa gratuita) | |
| S3 | bucket de datos (DIGEMID completo ≈ 9 GB) | ~$0.023/GB-mes → **< $1/mes** | Más transferencia de salida si sincronizas mucho hacia la VM |
| ECR | 1 imagen de Airflow (~2-3 GB) | ~$0.10/GB-mes → **< $0.5/mes** | |
| Secrets Manager | 1 secreto | **$0.40/mes** | |
| CloudWatch Logs, SNS, DynamoDB (locks) | uso de demo | **< $1/mes** | Retención de logs de Batch: 30 días |
| SageMaker | `create_studio_domain = false` | **$0** | Los modelos se entrenan con scikit-learn en Airflow/Batch |

**Escenarios:**

| Escenario | Supuestos | Total aproximado |
|---|---|---|
| **Demo de una semana** | Todo encendido 24/7, ~10 h de consultas en Redshift | **~$35-45** |
| **Un mes encendido** | Todo 24/7, ~1 h/día de consultas en Redshift | **~$145-175** |
| **Apagado entre demos** | Ambas EC2 detenidas, Redshift sin consultas | **~$10/mes** (EBS, IP elástica, S3, ECR, secreto) |
| **Destruido** (`terraform destroy`) | Solo quedan el bucket de datos, el estado de Terraform y ECR | **~$1-2/mes** |

**Cómo mantenerlo bajo control:**

1. **AWS Budgets** con alertas al 50 %, 80 % y 100 % de un presupuesto mensual (por ejemplo, $50).
2. Cerrar Streamlit y Power BI cuando no se usen; no dejar dashboards con auto-refresco contra Redshift.
3. Detener las dos EC2 fuera de las demos (`aws ec2 stop-instances --instance-ids ...`).
4. Si una cuenta tiene créditos de AWS Educate/Academy, comprobar qué servicios cubren: Redshift Serverless y Batch suelen estar restringidos en cuentas de laboratorio.
5. `terraform destroy` al terminar el curso (paso 12).

---

## 4. Credenciales y secretos

### Inventario

| Credencial | Para qué | Dónde se obtiene | Dónde se usa |
|---|---|---|---|
| Llaves del usuario IAM `minsa-deployer` | Terraform desde tu PC | IAM → Users → Security credentials | `aws configure --profile minsa` |
| Llaves del usuario IAM `minsa-ci` (o rol OIDC) | GitHub Actions | IAM | Secretos `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` |
| Contraseña admin de Redshift | Namespace de Redshift Serverless | La eliges tú (≥ 8 caracteres, mayúscula, minúscula y número) | `TF_VAR_redshift_admin_password`, `.env` (`RDS_PASSWORD`), secreto `REDSHIFT_PASSWORD` |
| API key de Gemini | Simulador de Streamlit y Lambda `mobile_api` | [aistudio.google.com](https://aistudio.google.com) → *Get API key* | `TF_VAR_gemini_api_key`, `.env`, secreto `GEMINI_API_KEY` |
| Par de llaves EC2 (`.pem`) | SSH a Airflow y despliegue desde CI | EC2 → Key pairs | `ec2_key_name` en tfvars, secreto `EC2_SSH_KEY` (contenido del `.pem`) |
| Correos verificados en SES | Alertas por correo | SES → Verified identities | `ses_sender_email`, `ses_recipient_email`, `.env` (`SES_SENDER`, `SES_RECIPIENT`) |
| `AIRFLOW_SECRET_KEY` y `AIRFLOW_ADMIN_PASSWORD` | Sesión y usuario admin de Airflow en EC2 | Genéralas: `python -c "import secrets; print(secrets.token_hex(32))"` | `.env` en la EC2, secretos de GitHub |
| Contraseñas de la nube privada | PostgreSQL, RabbitMQ, Keycloak, cliente OIDC de Airflow | Las eliges tú | `.env` de la VM: `PG_PASSWORD`, `RABBITMQ_PASSWORD`, `KEYCLOAK_ADMIN_PASSWORD`, `AIRFLOW_OIDC_CLIENT_SECRET` |

> Los valores por defecto de la nube privada (`minsa/minsa`, `admin/admin`, `minsa-airflow-secret`, y la clave `minsa-secret` de SeaweedFS en `deploy/private-cloud/seaweedfs/s3.json`) son **solo para la demo local**. En una VM con IP pública hay que cambiarlos o, como mínimo, no exponer esos puertos (ver [sección 8](#8-riesgos-y-endurecimiento)).

**Reglas:** nunca subas `.env`, `terraform.tfvars` ni el `.pem` al repo (ya están en `.gitignore`); pasa las contraseñas a Terraform por variables `TF_VAR_*`, no por el tfvars; rota las llaves de acceso al terminar el curso.

### Secretos de GitHub Actions

Se configuran en *Settings → Secrets and variables → Actions*. `deploy_airflow.yml` además usa el *environment* **`prod`** (*Settings → Environments → New environment*), que pide aprobación manual.

| Secreto | Lo usa | Valor |
|---|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` | ambos workflows de despliegue | llaves de `minsa-ci`, `us-east-1` |
| `REDSHIFT_USER`, `REDSHIFT_PASSWORD` | `deploy_infra.yml` | `minsa_admin` y la contraseña |
| `ECR_REGISTRY`, `ECR_REPOSITORY` | ambos | `<ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com`, `minsa-airflow` |
| `EC2_KEY_NAME`, `EC2_AMI_ID` | `deploy_infra.yml` | nombre del key pair, AMI de Ubuntu 22.04 |
| `ALERT_EMAIL` | `deploy_infra.yml` | correo para alarmas de CloudWatch |
| `GEMINI_API_KEY`, `DIGEMID_UMBRAL_MESES`, `ANOMALY_SCORE_THRESHOLD` | ambos | key de Gemini, `2`, `0.1` |
| `EC2_HOST`, `EC2_SSH_KEY` | `deploy_airflow.yml` | `airflow_public_ip`, contenido del `.pem` |
| `AIRFLOW_SECRET_KEY`, `AIRFLOW_ADMIN_PASSWORD` | `deploy_airflow.yml` | generadas |
| `S3_BUCKET`, `RDS_HOST`, `RDS_DB`, `RDS_USER`, `RDS_PASSWORD` | `deploy_airflow.yml` | bucket de datos y outputs de Redshift |
| `SAGEMAKER_ROLE_ARN` | `deploy_airflow.yml` | output `sagemaker_role` |

El detalle está en [GITHUB_ACTIONS_CONFIG.md](GITHUB_ACTIONS_CONFIG.md).

---

## 5. Perfiles IAM

### Cuenta

- Activa **MFA en el usuario raíz** y no lo uses para nada más que facturación.
- Crea los usuarios (o roles con IAM Identity Center) que siguen.

### `minsa-deployer`: quien ejecuta Terraform

Necesita crear y borrar todo lo de la [sección 1](#1-qué-se-despliega). Política de partida, con alcance por servicio y `iam:PassRole` limitado a los roles del proyecto:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ServiciosDelProyecto",
      "Effect": "Allow",
      "Action": [
        "s3:*", "dynamodb:*",
        "lambda:*", "apigateway:*",
        "batch:*", "ecs:*", "ecr:*",
        "ec2:*",
        "redshift-serverless:*", "redshift:*",
        "secretsmanager:*",
        "logs:*", "cloudwatch:*", "sns:*", "ses:*",
        "sagemaker:*",
        "sts:GetCallerIdentity"
      ],
      "Resource": "*",
      "Condition": { "StringEquals": { "aws:RequestedRegion": "us-east-1" } }
    },
    {
      "Sid": "RolesDelProyecto",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:TagRole", "iam:UntagRole",
        "iam:PutRolePolicy", "iam:GetRolePolicy", "iam:DeleteRolePolicy",
        "iam:AttachRolePolicy", "iam:DetachRolePolicy",
        "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole",
        "iam:CreateInstanceProfile", "iam:DeleteInstanceProfile", "iam:GetInstanceProfile",
        "iam:AddRoleToInstanceProfile", "iam:RemoveRoleFromInstanceProfile",
        "iam:PassRole"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/minsa-*",
        "arn:aws:iam::<ACCOUNT_ID>:instance-profile/minsa-*"
      ]
    },
    {
      "Sid": "RolesVinculadosAServicios",
      "Effect": "Allow",
      "Action": ["iam:CreateServiceLinkedRole", "iam:GetPolicy", "iam:GetPolicyVersion", "iam:ListRoles"],
      "Resource": "*"
    }
  ]
}
```

> Todos los roles e *instance profiles* que crea Terraform empiezan por `minsa-` (`minsa-bronze-lambda-role`, `minsa-airflow-ec2-profile`, `minsa-sagemaker-exec-role`, etc.), así que el filtro `minsa-*` los cubre. Si `terraform apply` falla con `AccessDenied`, el mensaje indica la acción que falta: agrégala a esta política en lugar de dar `AdministratorAccess`.
>
> Si el equipo prefiere simplicidad para una demo corta, puede usar temporalmente `PowerUserAccess` + la sentencia `RolesDelProyecto`, y borrar el usuario al terminar.

### `minsa-ci`: GitHub Actions

Necesita lo mismo que `minsa-deployer` para `deploy_infra.yml` (ejecuta `terraform apply` en `main`), más subir imágenes a ECR y actualizar el código de las Lambdas (`deploy_airflow.yml` ejecuta `deploy_lambdas.sh --update`).

**Recomendado:** en lugar de llaves estáticas, usa **OIDC de GitHub** (proveedor `token.actions.githubusercontent.com` + un rol con *trust policy* limitada a `repo:<org>/Proyecto-SD-MINSA:ref:refs/heads/main`) y cambia `aws-actions/configure-aws-credentials` a `role-to-assume`. Así no hay llaves que se filtren ni que rotar.

### Roles de ejecución que crea Terraform (no los crees a mano)

| Rol (`terraform/modules/iam/main.tf`) | Lo asume | Permisos principales |
|---|---|---|
| `lambda` | Lambdas Bronze | logs básicos, S3 del bucket de datos, lectura del secreto |
| `mobile_api` | Lambda `mobile_api` | logs básicos, lectura del secreto y de los datos que sirve |
| `batch_job` | contenedores de Batch | S3 del bucket de datos, lectura del secreto |
| `batch_execution` | agente de ECS/Fargate | descargar la imagen de ECR y escribir logs |
| `redshift` | Redshift Serverless | `COPY` desde el bucket de datos |
| `airflow_ec2` (+ *instance profile*) | EC2 de Airflow | S3, invocar Lambdas, enviar trabajos a Batch, SageMaker, secretos, SNS/SES, logs, ECR |
| `sagemaker` (`terraform/modules/sagemaker`) | SageMaker | acceso al bucket de datos |

La EC2 de la **nube privada** no necesita rol IAM, salvo que ejecutes `hybrid_sync.sh` desde ella: en ese caso dale un *instance profile* con solo `s3:ListBucket`, `s3:GetObject` y `s3:PutObject` sobre el bucket de datos, en vez de copiar llaves a la VM (rclone las toma del perfil de la instancia si quitas `ACCESS_KEY_ID`/`SECRET_ACCESS_KEY` del script y usas `RCLONE_CONFIG_AWS_ENV_AUTH=true`).

---

## 6. Prerrequisitos que Terraform no crea

Revisando el código, estas piezas deben existir **antes** de `terraform apply`, o el despliegue falla:

| Pieza | Por qué | Cómo |
|---|---|---|
| **Bucket de datos** | `terraform/modules/s3` lo lee como `data "aws_s3_bucket"` (nunca lo crea) | `aws s3 mb s3://<tu-bucket-de-datos>` y ponlo en `existing_data_bucket` |
| **Nombres de bucket propios** | Los nombres de S3 son globales: `minsa-anemia-data-project-2026` y `minsa-tfstate-2026` ya pertenecen a otra cuenta | Usa nombres únicos (por ejemplo, con tu ID de cuenta) en `terraform.tfvars`, en `terraform/backend.tf` y en `S3_BUCKET` |
| **Repositorio ECR** `minsa-airflow` | Batch usa `ecr_registry/ecr_repository`, pero ningún módulo crea el repositorio | `aws ecr create-repository --repository-name minsa-airflow` |
| **Par de llaves EC2** | `ec2_key_name` | `aws ec2 create-key-pair --key-name minsa-keypair --query KeyMaterial --output text > minsa-keypair.pem` |
| **AMI de Ubuntu 22.04** | `ec2_ami_id` no tiene valor por defecto | `aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/22.04/stable/current/amd64/hvm/ebs-gp2/ami-id --query Parameter.Value --output text` |
| **Identidades SES verificadas** | SES empieza en *sandbox*: solo envía entre correos verificados | SES → *Create identity* para remitente y destinatario; confirma el correo |
| **ZIP de las Lambdas** | `filebase64sha256()` en `terraform/modules/lambda` falla si no existen | `./scripts/deploy_lambdas.sh` y `./scripts/deploy_mobile_api.sh` |
| **Repo clonado en la EC2 de Airflow** | `deploy_airflow.yml` hace `cd ~/minsa-anemia-data-pipeline && git pull` | Clonarlo una vez por SSH en esa ruta |
| **Environment `prod` en GitHub** | `deploy_airflow.yml` lo exige | *Settings → Environments* |

---

## 7. Paso a paso

Comandos para **Git Bash** (Windows) o una terminal Linux/macOS, desde la raíz del repo. Herramientas: AWS CLI v2, Terraform ≥ 1.5, Python 3.11, Docker, Git, `zip`.

### Paso 0 — Cuenta, IAM y presupuesto

1. MFA en el usuario raíz.
2. Crear `minsa-deployer` con la política de la [sección 5](#5-perfiles-iam) y configurar el perfil:
   ```bash
   aws configure --profile minsa        # región us-east-1
   export AWS_PROFILE=minsa
   aws sts get-caller-identity          # comprueba la cuenta
   ```
3. **Billing → Budgets → Create budget** (mensual, p. ej. $50, alertas al 50/80/100 %).

### Paso 1 — Estado remoto de Terraform

```bash
cd terraform/bootstrap
terraform init
terraform apply -var="state_bucket_name=minsa-tfstate-<ACCOUNT_ID>"
terraform output
cd ../..
```

Copia `state_bucket` y `lock_table` en `terraform/backend.tf` (campos `bucket` y `dynamodb_table`).

### Paso 2 — Prerrequisitos manuales

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws s3 mb s3://minsa-anemia-data-$ACCOUNT_ID
aws ecr create-repository --repository-name minsa-airflow
aws ec2 create-key-pair --key-name minsa-keypair --query KeyMaterial --output text > ~/.ssh/minsa-keypair.pem
chmod 400 ~/.ssh/minsa-keypair.pem
aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/22.04/stable/current/amd64/hvm/ebs-gp2/ami-id \
  --query Parameter.Value --output text      # anota la AMI
```

Verifica en SES los correos de remitente y destinatario.

### Paso 3 — Empaquetar las Lambdas

```bash
./scripts/deploy_lambdas.sh
bash scripts/deploy_mobile_api.sh
ls terraform/build/*.zip
```

### Paso 4 — Infraestructura con Terraform

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edita: existing_data_bucket, ec2_key_name, ec2_ami_id, ssh_allowed_cidr (TU IP/32), alert_email, ses_*
export TF_VAR_redshift_admin_password='<contraseña-segura>'
export TF_VAR_gemini_api_key='<api-key>'
export TF_VAR_ecr_registry="$ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com"
terraform init
terraform plan -out=tfplan        # revisa qué se crea
terraform apply tfplan
terraform output
cd ..
```

Confirma la suscripción de SNS que llega a `alert_email`.

### Paso 5 — Tablas en Redshift

Conéctate al `redshift_endpoint` (puerto 5439, base `minsa_dw`, usuario `minsa_admin`) con DBeaver o el *Query Editor v2* de la consola, y ejecuta en orden los archivos de `sql/ddl/` (`01_dimensiones.sql` → `05_pred_cobertura_medicamento.sql`). Detalle en [DESPLIEGUE.md](DESPLIEGUE.md), sección *Base de datos — Redshift*.

### Paso 6 — Airflow en la EC2

1. Espera unos minutos a que termine el `user_data` y entra por SSH:
   ```bash
   ssh -i ~/.ssh/minsa-keypair.pem ubuntu@<airflow_public_ip>
   docker compose version        # si falla, ver la nota de abajo
   ```
   > El `user_data` de `terraform/modules/compute` instala `docker-compose-plugin`, que en Ubuntu 22.04 viene del repositorio oficial de Docker y no del de Ubuntu. Si `docker compose` no existe, instálalo con `curl -fsSL https://get.docker.com | sudo sh`.
2. Clona el repo en la ruta que espera el workflow y crea el `.env` a partir de `.env.example` (con los outputs de Redshift y el bucket):
   ```bash
   git clone https://github.com/joseGtz16/Proyecto-SD-MINSA.git ~/minsa-anemia-data-pipeline
   cd ~/minsa-anemia-data-pipeline && cp .env.example .env && nano .env
   sudo ./scripts/setup_ssl.sh            # certificado autofirmado para la IP
   docker compose up -d --build
   ```
3. Abre `https://<airflow_public_ip>` (acepta la advertencia del certificado).
4. Sube la imagen a ECR para que Batch la use (o deja que lo haga `deploy_airflow.yml`):
   ```bash
   aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin $ECR_REGISTRY
   docker tag minsa-anemia-data-pipeline-airflow-scheduler:latest $ECR_REGISTRY/minsa-airflow:latest
   docker push $ECR_REGISTRY/minsa-airflow:latest
   ```

### Paso 7 — Nube privada en una VM

1. Lanza una EC2 `t3.large`, Ubuntu 22.04, 40 GB gp3, con el mismo key pair. **Security group:** 22 solo desde tu IP; 80 y 443 desde `0.0.0.0/0`; **nada más** (no abras 5434, 5435, 5672, 15672, 8500, 8333 ni 8888).
2. Instala Docker y levanta la nube privada con contraseñas propias:
   ```bash
   ssh -i ~/.ssh/minsa-keypair.pem ubuntu@<IP-VM>
   curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu && exit
   ssh -i ~/.ssh/minsa-keypair.pem ubuntu@<IP-VM>
   git clone https://github.com/joseGtz16/Proyecto-SD-MINSA.git && cd Proyecto-SD-MINSA
   cat > .env <<'EOF'
   PG_PASSWORD=<cambia-esto>
   RABBITMQ_PASSWORD=<cambia-esto>
   KEYCLOAK_ADMIN_PASSWORD=<cambia-esto>
   AIRFLOW_OIDC_CLIENT_SECRET=<cambia-esto>
   AUTH_ENABLED=true
   S3_BUCKET=minsa-anemia-data-<ACCOUNT_ID>
   EOF
   docker compose -f compose.private-cloud.yaml --profile auth up -d --build
   docker compose -f compose.private-cloud.yaml ps
   ```
   > Con `AUTH_ENABLED=true`, Keycloak emite tokens para `http://localhost:8081` (`OIDC_ISSUER` en el compose). Para usarlo desde fuera de la VM hay que cambiar ese issuer a la IP o dominio público; si no, deja `AUTH_ENABLED=false` y protege el acceso con el security group.
3. Para HTTPS, lo más simple es un dominio (o uno gratuito tipo DuckDNS) + Caddy o certbot delante del gateway (`GATEWAY_PORT=8080` y el proxy en 443). Sin dominio, solo cabe un certificado autofirmado.
4. Lanza una corrida: `curl -X POST http://<IP-VM>/api/v1/pipeline/runs -H 'Content-Type: application/json' -d '{"with_ml": true}'` y síguela en `http://<IP-VM>/ws-demo/`.

### Paso 8 — Sincronización híbrida

Desde la VM (o tu PC con la nube privada levantada):

```bash
export S3_BUCKET=minsa-anemia-data-<ACCOUNT_ID>
export PRIVATE_S3=http://localhost:8333
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # o el instance profile, ver sección 5
./scripts/hybrid_sync.sh pull silver      # AWS → nube privada
./scripts/hybrid_sync.sh push gold/ml     # nube privada → AWS
```

### Paso 9 — CI/CD

1. Crea los secretos de la [sección 4](#secretos-de-github-actions) y el environment `prod`.
2. `ci.yml` funciona sin configurar nada. `deploy_infra.yml` hace `plan` en cada PR que toque `terraform/**` y `apply` al hacer merge en `main`; `deploy_airflow.yml` reconstruye Airflow en la EC2 y publica la imagen en ECR.
3. Si no vas a usarlos, desactívalos en *Actions → (workflow) → ⋯ → Disable workflow*.

### Paso 10 — App móvil y clientes

- **Modo AWS:** `mobile/.env` → `EXPO_PUBLIC_API_URL=<api_gateway_url>`.
- **Modo nube privada:** `EXPO_PUBLIC_API_URL=http://<IP-VM>/api/v1` y `EXPO_PUBLIC_WS_URL=ws://<IP-VM>/ws`.
- Power BI y DBeaver: conéctalos a Redshift (endpoint público) o, para la nube privada, por túnel SSH (`ssh -L 5434:localhost:5434 ubuntu@<IP-VM>`) en lugar de abrir el puerto.

### Paso 11 — Verificación de punta a punta

- [ ] Airflow: los DAG `minsa_bronze_dag` → `minsa_silver_dag` → `minsa_gold_dag` → `minsa_ml_train_dag` / `minsa_ml_infer_dag` terminan en verde.
- [ ] `aws s3 ls s3://<bucket>/bronze/ --recursive | head` muestra archivos.
- [ ] En Redshift, `select count(*)` sobre las tablas de hechos devuelve filas.
- [ ] `curl <api_gateway_url>/periodos` responde JSON.
- [ ] Nube privada: la corrida termina con `completed` y `ws-demo` muestra los eventos.
- [ ] `hybrid_sync.sh pull silver` copia objetos (verlos en `http://localhost:8888` vía túnel SSH).
- [ ] La alarma de CloudWatch tiene la suscripción de SNS confirmada.

### Paso 12 — Apagado y limpieza

**Entre demos:**

```bash
aws ec2 stop-instances --instance-ids <id-airflow> <id-vm-privada>
```

**Al terminar el proyecto:**

```bash
# 1. Nube privada
ssh ubuntu@<IP-VM> 'cd Proyecto-SD-MINSA && docker compose -f compose.private-cloud.yaml --profile auth down -v'
aws ec2 terminate-instances --instance-ids <id-vm-privada>

# 2. Infraestructura AWS (vacía antes la cola de Batch si tiene trabajos)
cd terraform && terraform destroy && cd ..

# 3. Lo que Terraform no gestiona (solo si ya no lo necesitas)
aws ecr delete-repository --repository-name minsa-airflow --force
aws s3 rb s3://minsa-anemia-data-<ACCOUNT_ID> --force
aws ec2 delete-key-pair --key-name minsa-keypair

# 4. Al final, el estado remoto
cd terraform/bootstrap && terraform destroy   # el bucket debe estar vacío (tiene versionado)
```

Por último, desactiva o borra las llaves de `minsa-deployer` y `minsa-ci`, y revisa en *Billing → Bills* que no queden cargos activos (IP elásticas sueltas, volúmenes EBS, snapshots).

---

## 8. Riesgos y endurecimiento

| Riesgo | Dónde | Recomendación |
|---|---|---|
| SSH abierto a internet | `ssh_allowed_cidr = "0.0.0.0/0"` (por defecto) | Usa `<tu-IP>/32` |
| Redshift accesible públicamente | `publicly_accessible = true` en `terraform/modules/redshift` | Restringe su security group a tu IP y a la EC2, o pásalo a privado |
| Costo de Redshift fuera de control | consultas frecuentes desde Streamlit/Power BI | Budgets + cerrar dashboards; opcional: un *usage limit* en el workgroup |
| Credenciales de demo en la VM pública | `compose.private-cloud.yaml`, `deploy/private-cloud/` | `.env` con contraseñas propias; solo 80/443 abiertos |
| Puntos únicos de fallo | RabbitMQ, Consul (modo dev, estado en memoria), Redis y cada PostgreSQL con una instancia | Aceptable para demo; para producción, clúster o servicios gestionados (Amazon MQ, ElastiCache, RDS) |
| Llaves estáticas en GitHub | ambos workflows | Migrar a OIDC (sección 5) |
| `plan` fallaba en los PR | `deploy_infra.yml` no generaba los ZIP de `mobile_api` en el job `plan` | **Corregido**: el job ahora también ejecuta `deploy_mobile_api.sh` |
| `user_data` de la EC2 | instala `docker-compose-plugin`, que no está en los repositorios de Ubuntu | Revisa `/var/log/cloud-init-output.log`; si falló, instala Docker con `get.docker.com` |

---

## 9. Checklist final

- [ ] MFA en la raíz, usuario `minsa-deployer`, presupuesto con alertas
- [ ] Bootstrap aplicado y `backend.tf` actualizado con **nombres propios**
- [ ] Bucket de datos, repo ECR, key pair, AMI e identidades SES listos
- [ ] ZIP de Lambdas generados
- [ ] `terraform apply` sin errores y outputs anotados
- [ ] DDL ejecutado en Redshift
- [ ] Airflow accesible por HTTPS y la imagen en ECR
- [ ] VM de la nube privada con contraseñas propias y solo 80/443 abiertos
- [ ] `hybrid_sync.sh` probado en ambas direcciones
- [ ] Secretos de GitHub y environment `prod` configurados
- [ ] Verificación de punta a punta completa
- [ ] Plan de apagado acordado con el equipo (quién detiene qué y cuándo)
