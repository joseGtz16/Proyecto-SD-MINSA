variable "mobile_subnet_ids" {
  type    = list(string)
  default = []
}

variable "aws_region" {
  type    = string
  default = "us-east-1"
}
variable "project_name" {
  type    = string
  default = "minsa-anemia"
}
variable "tags" {
  type = map(string)
  default = {
    Project   = "minsa-anemia-data-pipeline"
    ManagedBy = "terraform"
  }
}

# ── Bucket de datos EXISTENTE (data source; NUNCA se recrea) ──
variable "existing_data_bucket" {
  type        = string
  default     = "minsa-anemia-data-project-2026"
  description = "Bucket existente con prefijos bronze/ silver/ gold/ models/."
}

# ── Gold: Redshift Serverless ──
variable "redshift_db_name" {
  type    = string
  default = "minsa_dw"
}
variable "redshift_admin_username" {
  type    = string
  default = "minsa_admin"
}
variable "redshift_admin_password" {
  type        = string
  sensitive   = true
  description = "Password admin de Redshift (pásalo por TF_VAR_redshift_admin_password)."
}
variable "redshift_base_capacity" {
  type        = number
  default     = 4
  description = "RPU base de Redshift Serverless (mínimo 4 en us-east-1; ~$1.50/h de consulta activa)."
}
variable "redshift_max_capacity" {
  type        = number
  default     = 8
  description = "Tope de RPU del autoescalado (múltiplo de 8); acota el costo máximo por hora."
}

# ── Silver: AWS Batch + Fargate (job definitions usan la imagen de ECR) ──
variable "ecr_registry" {
  type        = string
  description = "Registro ECR: <ACCOUNT_ID>.dkr.ecr.<region>.amazonaws.com"
}
variable "ecr_repository" {
  type        = string
  default     = "minsa-airflow"
  description = "Repositorio ECR con la imagen (la misma que usa Airflow)."
}

# ── SageMaker ──
variable "create_studio_domain" {
  type    = bool
  default = false
}

# ── EC2 Airflow ──
# Docker en la EC2 de Airflow: versiones verificadas con `apt-cache madison` en Ubuntu 22.04 (jammy).
variable "docker_ce_version" {
  type    = string
  default = "5:29.9.3-1~ubuntu.22.04~jammy"
}
variable "containerd_version" {
  type    = string
  default = "2.4.2-4~ubuntu.22.04~jammy"
}
variable "docker_compose_plugin_version" {
  type    = string
  default = "5.8.1-1~ubuntu.22.04~jammy"
}
variable "ec2_instance_type" {
  type    = string
  default = "t3.medium"
}
variable "ec2_key_name" {
  type        = string
  description = "Nombre del key pair EC2 para SSH."
}
variable "ec2_ami_id" {
  type        = string
  description = "AMI Ubuntu 22.04 LTS de la región."
}
variable "airflow_guest_cidr" {
  type    = string
  default = ""
  validation {
    condition     = var.airflow_guest_cidr == "" || (can(cidrnetmask(var.airflow_guest_cidr)) && endswith(var.airflow_guest_cidr, "/32"))
    error_message = "Use a single IPv4 address with /32 for guest HTTPS."
  }
}

variable "ssh_allowed_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.ssh_allowed_cidr)) && !endswith(var.ssh_allowed_cidr, "/0")
    error_message = "Indica un CIDR IPv4 restringido para SSH."
  }
}

# ── ML / App móvil (v4) ──
variable "gemini_api_key" {
  type        = string
  sensitive   = true
  default     = ""
  description = "API key de Gemini (aistudio.google.com). Pásala por TF_VAR_gemini_api_key."
}
variable "digemid_umbral_meses" {
  type        = number
  default     = 2
  description = "Umbral de alerta: meses de cobertura DIGEMID por debajo del cual se alerta."
}
variable "anomaly_score_threshold" {
  type        = number
  default     = 0.1
  description = "Umbral de anomaly_score (IsolationForest) para marcar anomalía. El score es -decision_function() y vive en ~[-0.5, 0.5]: con el 3.0 anterior nunca se marcaba nada."
}

# ── Alertas / SES ──
variable "alert_email" {
  type        = string
  description = "Correo para alarmas CloudWatch->SNS."
}
variable "ses_sender_email" {
  type    = string
  default = "remitente-verificado@example.com"
}
variable "ses_recipient_email" {
  type    = string
  default = "destinatario@example.com"
}

variable "mobile_alert_jwt" {
  description = "Configuración OIDC opcional para POST /simular/alerta."
  type        = object({ issuer = string, audience = string, scope = string })
  default     = null
  validation {
    condition = var.mobile_alert_jwt == null ? true : (
      startswith(var.mobile_alert_jwt.issuer, "https://") &&
      length(trimspace(var.mobile_alert_jwt.audience)) > 0 &&
      length(trimspace(var.mobile_alert_jwt.scope)) > 0
    )
    error_message = "Se requiere issuer HTTPS, audience y scope para enviar alertas."
  }
}
