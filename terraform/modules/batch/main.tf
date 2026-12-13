# AWS Batch + Fargate para la capa Silver (reemplaza Glue Python Shell).
# Reutiliza la MISMA imagen Docker de ECR que Airflow; cada job corre
# python /opt/airflow/src/02_silver/silver_<source>.py.
variable "aws_region" {
  type = string
}
variable "data_bucket" {
  type = string
}
variable "ecr_registry" {
  type = string
}
variable "ecr_repository" {
  type = string
}
variable "batch_job_role_arn" {
  type = string
}
variable "batch_execution_role_arn" {
  type = string
}
variable "digemid_umbral_meses" {
  type    = number
  default = 2
}
variable "anomaly_score_threshold" {
  type    = number
  default = 0.1
}

data "aws_vpc" "default" {
  default = true
}
data "aws_subnets" "default" {
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_security_group" "batch" {
  name        = "minsa-silver-batch-sg"
  description = "Egress para tareas Fargate de Silver (S3, ECR, Secrets, Logs)"
  vpc_id      = data.aws_vpc.default.id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_cloudwatch_log_group" "silver" {
  name              = "/minsa/silver"
  retention_in_days = 30
}

resource "aws_batch_compute_environment" "silver" {
  compute_environment_name = "minsa-silver-fargate"
  type                     = "MANAGED"
  compute_resources {
    type               = "FARGATE"
    max_vcpus          = 16
    subnets            = data.aws_subnets.default.ids
    security_group_ids = [aws_security_group.batch.id]
  }
}

resource "aws_batch_job_queue" "silver" {
  name     = "minsa-silver-queue"
  state    = "ENABLED"
  priority = 1
  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.silver.arn
  }
}

resource "aws_batch_job_definition" "silver" {
  for_each              = toset(["his", "dci", "reni", "digemid", "digemid_detalle"])
  name                  = "minsa-silver-${each.key}"
  type                  = "container"
  platform_capabilities = ["FARGATE"]

  container_properties = jsonencode({
    image            = "${var.ecr_registry}/${var.ecr_repository}:latest"
    command          = ["python", "/opt/airflow/src/02_silver/silver_${each.key}.py"]
    jobRoleArn       = var.batch_job_role_arn
    executionRoleArn = var.batch_execution_role_arn
    resourceRequirements = [
      { type = "VCPU", value = "2" },
      { type = "MEMORY", value = "8192" }
    ]
    networkConfiguration = {
      assignPublicIp = "ENABLED"
    }
    fargatePlatformConfiguration = {
      platformVersion = "LATEST"
    }
    environment = [
      { name = "S3_BUCKET", value = var.data_bucket },
      { name = "AWS_DEFAULT_REGION", value = var.aws_region }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = "/minsa/silver"
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "silver-${each.key}"
      }
    }
  })
}

output "job_queue" {
  value = aws_batch_job_queue.silver.name
}
output "job_definitions" {
  value = [for j in aws_batch_job_definition.silver : j.name]
}

# -------------------------------------------------------------------------
# MACHINE LEARNING JOBS (Entrenamiento e Inferencia)
# -------------------------------------------------------------------------

locals {
  ml_scripts = {
    "train-anemia"      = "train_anemia_model.py"
    "train-anemia-risk" = "train_anemia_risk_model.py"
    "train-digemid"     = "train_digemid_model.py"
    "train-rcf"         = "train_anomaly_model.py"
    "infer-anemia"      = "infer_anemia.py"
    "infer-digemid"     = "infer_digemid.py"
    "infer-rcf"         = "infer_anomaly.py"
  }
}

resource "aws_cloudwatch_log_group" "ml" {
  name              = "/minsa/ml"
  retention_in_days = 30
}

resource "aws_batch_job_definition" "ml" {
  for_each              = local.ml_scripts
  name                  = "minsa-ml-${each.key}"
  type                  = "container"
  platform_capabilities = ["FARGATE"]

  container_properties = jsonencode({
    image            = "${var.ecr_registry}/${var.ecr_repository}:latest"
    command          = ["python", "/opt/airflow/src/ml/${each.value}"]
    jobRoleArn       = var.batch_job_role_arn
    executionRoleArn = var.batch_execution_role_arn
    resourceRequirements = [
      { type = "VCPU", value = "2" },
      { type = "MEMORY", value = "8192" }
    ]
    networkConfiguration = {
      assignPublicIp = "ENABLED"
    }
    fargatePlatformConfiguration = {
      platformVersion = "LATEST"
    }
    environment = [
      { name = "S3_BUCKET", value = var.data_bucket },
      { name = "AWS_DEFAULT_REGION", value = var.aws_region },
      { name = "DIGEMID_UMBRAL_MESES", value = tostring(var.digemid_umbral_meses) },
      { name = "ANOMALY_SCORE_THRESHOLD", value = tostring(var.anomaly_score_threshold) }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = "/minsa/ml"
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "ml-${each.key}"
      }
    }
  })
}


output "security_group_id" {
  value = aws_security_group.batch.id
}
