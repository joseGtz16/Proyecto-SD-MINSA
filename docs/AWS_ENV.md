# Primer despliegue de MINSA en AWS

## Operación del entorno de pruebas ya desplegado

Conserva el perfil de AWS CLI, el archivo local `.env`, la clave privada de usuario `.ssh/minsa-keypair` y el estado de bootstrap. Para consultar las direcciones ejecuta `python scripts/aws_deploy.py outputs`. Para actualizar los ZIP desde Windows usa `python scripts/build_aws.py`.

GitHub Actions usa OIDC y SSM para actualizar Airflow. El script consulta las etiquetas de Compose del servicio `airflow-scheduler`, incluso si está detenido. Si no hay contenedores de ese servicio, busca la instalación en `~/minsa-anemia-data-pipeline`. Deben existir `compose.yaml`, `dags/minsa_bronze_dag.py` y el archivo `.env` del servidor. Si falta el historial Git, el script lo inicializa y descarga el commit solicitado desde el repositorio del workflow. Guarda cualquier cambio local antes de desplegar porque el checkout reemplaza archivos versionados.

Para verificar el directorio y el proyecto en EC2 sin mostrar secretos, ejecuta

```bash
docker ps -a --filter label=com.docker.compose.service=airflow-scheduler \
  --format '{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.project"}}'
```

El entorno usa `CREATE_MOBILE_NAT=true` y subred privada administrada por Terraform. Mantén ese ajuste también en la variable CREATE_MOBILE_NAT de GitHub si habilitas despliegues automáticos. El NAT sigue facturando aunque EC2 esté detenida. El grupo de Airflow permite los puertos 22, 80 y 443 desde SSH_ALLOWED_CIDR. Si cambia tu IP revisa ese valor y el plan antes de aplicar. La API móvil está expuesta sin autenticación. Usa únicamente datos de prueba.

## Retirar el entorno al finalizar las pruebas

1. Conserva los datos que necesites de Redshift y EC2. El retiro puede eliminarlos. Desde la raíz del proyecto, con Terraform en PATH, ejecuta `python scripts/aws_deploy.py plan-destroy` y revisa el inventario de la cuenta.
2. Solo cuando quieras eliminar la infraestructura ejecuta `python scripts/aws_deploy.py destroy`. Terraform vuelve a calcular el plan y solicita confirmación. Comprueba que NAT, las IP elásticas, Redshift y EC2 se hayan retirado.
3. El bucket de datos, el repositorio ECR con sus imágenes y el par de claves se crearon fuera del estado principal. El bucket de estado y la tabla de bloqueo pertenecen a bootstrap. Revisa también los registros, las instantáneas y el almacenamiento residual antes de dar por cerrados los costos. Conserva el backend mientras existan recursos administrados.

Usa la raíz del proyecto en Linux o WSL con Python 3.11, pip en un entorno virtual, zip, Bash, AWS CLI y Terraform >= 1.5. Usa el mismo entorno para generar los ZIP y ejecutar Terraform. Los comandos siguientes usan el perfil activo de AWS CLI. Comprueba la identidad con `aws sts get-caller-identity`.

## Completar .env

En una copia nueva usa `cp .env.example .env` y genera valores aleatorios distintos para AIRFLOW_SECRET_KEY, AIRFLOW_ADMIN_PASSWORD y RDS_PASSWORD. En el espacio de trabajo inicial ya están generados. Si reutilizas Redshift, conserva su contraseña real. No publiques archivos .env, planes ni estados.

| Campo | Valor |
| --- | --- |
| AWS_ACCOUNT_ID | Los 12 dígitos de la cuenta de destino |
| AWS_REGION | Se propone us-east-1 con VPC predeterminada y subredes en varias zonas |
| S3_BUCKET | Bucket de datos existente de la cuenta y región |
| TF_STATE_BUCKET | Nombre único para el estado, separado de los datos |
| EC2_AMI_ID | AMI Ubuntu 22.04 x86_64 de la región |
| EC2_KEY_NAME | Nombre de un par de claves existente cuya clave privada conserves |
| SSH_ALLOWED_CIDR | IP pública de administración seguida de /32 o red autorizada |
| SES_SENDER, SES_RECIPIENT | Correos verificados en SES para pruebas |
| ALERT_EMAIL | Correo que confirmará la suscripción SNS |
| MOBILE_SUBNET_IDS | Para consultar Redshift desde la API móvil, indica subredes privadas de la VPC predeterminada con salida NAT, separadas por comas. Vacío deja la Lambda sin acceso al almacén |

Deja vacías las claves AWS en EC2 para usar el rol de instancia. El script calcula ECR_REGISTRY. Verifica que el repositorio privado ECR minsa-airflow exista antes de publicar la imagen. GEMINI_API_KEY habilita las funciones que usan Gemini.

## Preparación y revisión

```bash
python scripts/aws_deploy.py check
bash scripts/deploy_lambdas.sh
bash scripts/deploy_mobile_api.sh
# Solo para un backend nuevo. Crea recursos y requiere confirmación.
python scripts/aws_deploy.py bootstrap
python scripts/aws_deploy.py plan
```

Conserva el estado local de bootstrap. Si ya tienes backend, omite bootstrap y confirma que usa la tabla minsa-tf-locks y la clave minsa/terraform.tfstate. Evita mezclar terraform.tfvars con este flujo. Revisa los cambios de red en instalaciones existentes. El grupo de Redshift admite Airflow, Batch y la Lambda conectada a la VPC. Las conexiones directas desde tu PC quedan fuera. Usa un túnel SSH para administración.

## Aprovisionar y arrancar

Tras revisar costos y recursos, `python scripts/aws_deploy.py apply` genera un nuevo plan y solicita confirmación. Consulta `python scripts/aws_deploy.py outputs`. Copia redshift_endpoint en RDS_HOST y api_gateway_url en EXPO_PUBLIC_API_URL de mobile/.env.

En EC2 espera a que finalice cloud-init, clona el proyecto en ~/minsa-anemia-data-pipeline y crea allí un .env con permisos 600, sin credenciales AWS. Desde esa carpeta ejecuta lo siguiente con la IP de airflow_public_ip.

```bash
sudo bash scripts/setup_ssl.sh IP_PUBLICA
mkdir -p logs plugins
sudo chown 50000:0 logs plugins
docker compose up -d --build
docker compose ps -a
curl -fk https://localhost/health
REGISTRY="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.us-east-1.amazonaws.com"
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin "$REGISTRY"
docker tag "$(docker compose images -q airflow-scheduler)" "$REGISTRY/minsa-airflow:latest"
docker push "$REGISTRY/minsa-airflow:latest"
```

Los comandos ECR asumen la región y repositorio predeterminados. El certificado es autofirmado para pruebas. Antes de usar datos reales, revisa la autenticación del API Gateway y configura TLS de confianza. Continúa con las tablas, DAG y pruebas de [Despliegue](DESPLIEGUE.md).

## GitHub Actions

Los workflows no leen el .env local. Sigue [la guía de secretos](GITHUB_ACTIONS_CONFIG.md) y configura también TF_STATE_BUCKET, SSH_ALLOWED_CIDR, SES_SENDER, SES_RECIPIENT y, para móvil, MOBILE_SUBNET_IDS_JSON como arreglo JSON de identificadores. Usa la misma cuenta, región y contraseñas. El runner de despliegue necesita salida desde una IP autorizada para SSH. Si no la tiene, usa el flujo manual. El despliegue automático de Airflow presupone que el primer arranque ya terminó.
