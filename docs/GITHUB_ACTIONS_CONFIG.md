# ⚙️ Configuración de GitHub Actions

**Última actualización:** 2026-07-01  
**Estado:** Activo

---

## 📌 Resumen

La capa de ML requiere que **4 variables de entorno** estén disponibles en **GitHub Actions** para que los workflows de CI/CD funcionen correctamente:

1. `GEMINI_API_KEY` — API key de Google Gemini (gratis)
2. `DIGEMID_UMBRAL_MESES` — Umbral de alerta de cobertura (default: 2)
3. `ANOMALY_SCORE_THRESHOLD` — Umbral de anomalías RCF (default: 3.0)
4. `SAGEMAKER_ROLE_ARN` — El rol IAM de SageMaker que Airflow usará para lanzar Training Jobs.

Estas variables se usan en **dos workflows**:
- **deploy_infra.yml** — Terraform plan/apply (requiere `TF_VAR_*`)
- **deploy_airflow.yml** — Deploy a EC2 (requiere variables de entorno directas)

---

## 🔧 Paso 1: Agregar Secretos en GitHub

### 1a. Ir a Settings del repositorio

```
1. GitHub → tu repo
2. Settings (pestaña superior)
3. Secrets and variables → Actions
4. Repository secrets (no Codespaces secrets)
```

### 1b. Crear 4 nuevos secretos

Clic en **"New repository secret"** cuatro veces:

#### Secreto 1: GEMINI_API_KEY

```
Name:  GEMINI_API_KEY
Value: AIzaSyD...xxxxx  (la clave que obtuviste en aistudio.google.com)
```

#### Secreto 2: DIGEMID_UMBRAL_MESES

```
Name:  DIGEMID_UMBRAL_MESES
Value: 2
```

#### Secreto 3: ANOMALY_SCORE_THRESHOLD

```
Name:  ANOMALY_SCORE_THRESHOLD
Value: 3.0
```

#### Secreto 4: SAGEMAKER_ROLE_ARN

```
Name:  SAGEMAKER_ROLE_ARN
Value: arn:aws:iam::XXXX:role/minsa-sagemaker-execution-role
```

**Verifica:** Después de agregar, los 4 secretos deben aparecer en la lista sin exponer sus valores.

---

## 📝 Paso 2: Actualizar `deploy_infra.yml`

Abre `.github/workflows/deploy_infra.yml` en tu editor.

### 2a. Localizar la sección `plan` (línea ~38)

Busca:
```yaml
- name: fmt + validate + plan
  env:
    TF_VAR_redshift_admin_password: ${{ secrets.REDSHIFT_PASSWORD }}
    # ... más variables ...
```

**Agrega las 3 nuevas ANTES de `run:`:**

```yaml
- name: fmt + validate + plan
  env:
    TF_VAR_redshift_admin_password:   ${{ secrets.REDSHIFT_PASSWORD }}
    TF_VAR_redshift_admin_username:   ${{ secrets.REDSHIFT_USER }}
    TF_VAR_ecr_registry:              ${{ secrets.ECR_REGISTRY }}
    TF_VAR_ecr_repository:            ${{ secrets.ECR_REPOSITORY }}
    TF_VAR_ec2_key_name:              ${{ secrets.EC2_KEY_NAME }}
    TF_VAR_ec2_ami_id:                ${{ secrets.EC2_AMI_ID }}
    TF_VAR_alert_email:               ${{ secrets.ALERT_EMAIL }}
    # ─── VARIABLES DE MACHINE LEARNING ───
    TF_VAR_gemini_api_key:            ${{ secrets.GEMINI_API_KEY }}
    TF_VAR_digemid_umbral_meses:      ${{ secrets.DIGEMID_UMBRAL_MESES }}
    TF_VAR_anomaly_score_threshold:   ${{ secrets.ANOMALY_SCORE_THRESHOLD }}
  run: |
    cd terraform
    terraform fmt -check -recursive || true
    terraform init
    terraform validate
    terraform plan -no-color
```

### 2b. Localizar la sección `apply` (línea ~78)

Busca la misma estructura en el job `apply`.

**Agrega las 3 nuevas en el bloque `env:` del apply también:**

```yaml
- name: apply
  env:
    TF_VAR_redshift_admin_password:   ${{ secrets.REDSHIFT_PASSWORD }}
    TF_VAR_redshift_admin_username:   ${{ secrets.REDSHIFT_USER }}
    TF_VAR_ecr_registry:              ${{ secrets.ECR_REGISTRY }}
    TF_VAR_ecr_repository:            ${{ secrets.ECR_REPOSITORY }}
    TF_VAR_ec2_key_name:              ${{ secrets.EC2_KEY_NAME }}
    TF_VAR_ec2_ami_id:                ${{ secrets.EC2_AMI_ID }}
    TF_VAR_alert_email:               ${{ secrets.ALERT_EMAIL }}
    # ─── VARIABLES DE MACHINE LEARNING ───
    TF_VAR_gemini_api_key:            ${{ secrets.GEMINI_API_KEY }}
    TF_VAR_digemid_umbral_meses:      ${{ secrets.DIGEMID_UMBRAL_MESES }}
    TF_VAR_anomaly_score_threshold:   ${{ secrets.ANOMALY_SCORE_THRESHOLD }}
  run: |
    cd terraform
    terraform init
    terraform apply -auto-approve
```

**Guarda el archivo.**

---

## 📝 Paso 3: Actualizar `deploy_airflow.yml`

Abre `.github/workflows/deploy_airflow.yml` en tu editor.

### 3a. Localizar la sección "Deploy to EC2" (línea ~62)

Busca:
```yaml
- name: Deploy to EC2 (Airflow) with rollback
  uses: appleboy/ssh-action@v1
  with:
    ...
    script: |
      cd ~/minsa-anemia-data-pipeline
      PREV=$(docker compose images -q airflow-webserver || true)
      cat > .env << ENVEOF
```

### 3b. Agregar las 3 variables nuevas en el `cat > .env`

Localiza el bloque donde se genera `.env` (línea ~71-83) y **agrega las 3 nuevas ANTES de `ENVEOF`:**

```yaml
script: |
  cd ~/minsa-anemia-data-pipeline
  PREV=$(docker compose images -q airflow-webserver || true)
  cat > .env << ENVEOF
  AIRFLOW_UID=50000
  AIRFLOW_SECRET_KEY=${{ secrets.AIRFLOW_SECRET_KEY }}
  AIRFLOW_ADMIN_PASSWORD=${{ secrets.AIRFLOW_ADMIN_PASSWORD }}
  AWS_REGION=${{ secrets.AWS_REGION }}
  S3_BUCKET=${{ secrets.S3_BUCKET }}
  RDS_HOST=${{ secrets.RDS_HOST }}
  RDS_PORT=5432
  RDS_DB=${{ secrets.RDS_DB }}
  RDS_USER=${{ secrets.RDS_USER }}
  RDS_PASSWORD=${{ secrets.RDS_PASSWORD }}
  SAGEMAKER_ROLE_ARN=${{ secrets.SAGEMAKER_ROLE_ARN }}
  # ─── VARIABLES DE MACHINE LEARNING ───
  DIGEMID_UMBRAL_MESES=${{ secrets.DIGEMID_UMBRAL_MESES }}
  ANOMALY_SCORE_THRESHOLD=${{ secrets.ANOMALY_SCORE_THRESHOLD }}
  GEMINI_API_KEY=${{ secrets.GEMINI_API_KEY }}
  ENVEOF
  aws ecr get-login-password --region ${{ secrets.AWS_REGION }} \
    | docker login --username AWS --password-stdin ${{ secrets.ECR_REGISTRY }}
  git pull origin main
  docker compose pull
  docker compose up -d --no-deps airflow-webserver airflow-scheduler nginx
  # ... resto del script ...
```

**Guarda el archivo.**

---

## ✅ Verificación

### Después de los cambios:

1. **Haz commit de los 2 workflows actualizados:**
   ```bash
   git add .github/workflows/deploy_infra.yml .github/workflows/deploy_airflow.yml
   git commit -m "chore: Add ML variables to GitHub Actions workflows"
   git push
   ```

2. **En GitHub**, ve a **Actions** y verifica que los workflows **no muestren errores** de variables. ✅ **Validación:** Ahora, cuando hagas un `git push` a `main`, el workflow de `Deploy Airflow` enviará estas variables a tu máquina de EC2, permitiendo que la inferencia y las consultas de Redshift funcionen perfectamente en el pipeline.

---

## 🛠️ Actualizaciones Recientes (deploy_infra.yml)

El archivo `.github/workflows/deploy_infra.yml` ha sido actualizado para monitorear también la carpeta de Lambdas. Originalmente solo se ejecutaba cuando había cambios en `terraform/**`. Se agregó el siguiente filtro de paths para asegurar que los cambios de código fuente de las Lambdas también disparen el Terraform apply de la infraestructura:

```yaml
    paths: 
      - 'terraform/**'
      - 'src/01_bronze/lambdas/**'
```

---

## 📊 Resumen de cambios

| Archivo | Sección | Variables agregadas |
|---|---|---|
| `deploy_infra.yml` | Job `plan` → bloque `env` | `TF_VAR_gemini_api_key`, `TF_VAR_digemid_umbral_meses`, `TF_VAR_anomaly_score_threshold` |
| `deploy_infra.yml` | Job `apply` → bloque `env` | Mismas 3 variables |
| `deploy_airflow.yml` | Job `deploy` → "Deploy to EC2" → `cat > .env` | `DIGEMID_UMBRAL_MESES`, `ANOMALY_SCORE_THRESHOLD`, `GEMINI_API_KEY` |

---

## 🚀 Flujo completo

1. **Local:** `DESPLIEGUE.md` (manual, sin CI/CD)
   - Exporta variables en terminal
   - Ejecuta Terraform
   - Ejecuta Streamlit

2. **CI/CD automático:** GitHub Actions
   - PR a `main` → workflow `ci.yml` (lint + validación)
   - Merge a `main` → `deploy_infra.yml` (Terraform con las 3 variables)
   - Merge a `main` → `deploy_airflow.yml` (Deploy EC2 con las 3 variables en `.env`)

---

## ⚠️ Notas importantes

- **Los secretos en GitHub son privados:** nadie ve sus valores en los logs
- **Las 3 variables también existen con defaults en `terraform/variables.tf`:** si no se pasan, Terraform usa los defaults (Gemini: "", Umbral: 2, Threshold: 3.0)
- **El `ci.yml` no cambia:** solo lint + validación, no necesita las nuevas variables
- **Después de actualizar los workflows, guarda y pushea:** los cambios toman efecto en el siguiente push/PR

---

**✅ Listo.** Con esto tu CI/CD estará completo y configurado.
