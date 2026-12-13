# 4 Lambdas Bronze (Python 3.11) + Layer común. Los ZIP los produce
# scripts/deploy_lambdas.sh en terraform/build/ (aplana common/ + handler).
variable "role_arn" {
  type = string
}
variable "data_bucket" {
  type = string
}
variable "build_dir" {
  type = string
}
variable "layer_zip" {
  type = string
}

# ── mobile_api (API para la app móvil; ZIPs de scripts/deploy_mobile_api.sh) ──
variable "mobile_api_role_arn" {
  type        = string
  description = "Rol IAM de la Lambda mobile_api (secretsmanager + ses)."
}
variable "secret_arn" {
  type        = string
  description = "ARN del secret minsa/dw-credentials (Redshift + SES + Gemini)."
}
variable "gemini_api_key" {
  type        = string
  sensitive   = true
  default     = ""
  description = "API key de Gemini (fallback si no está en el secret)."
}
variable "digemid_umbral_meses" {
  type    = number
  default = 2
}
variable "anomaly_score_threshold" {
  type    = number
  default = 0.1
}

locals {
  sources = {
    cie10     = "cie10"
    renipress = "renipress"
    sien_his  = "sien_his"
    digemid   = "digemid"
  }
  mem = {
    cie10     = 512
    renipress = 1024
    sien_his  = 2048
    digemid   = 1024
  }
}

data "aws_region" "current" {}

resource "aws_lambda_layer_version" "common" {
  layer_name          = "minsa-bronze-common"
  filename            = "${var.build_dir}/${var.layer_zip}"
  source_code_hash    = filebase64sha256("${var.build_dir}/${var.layer_zip}")
  compatible_runtimes = ["python3.11"]
}

resource "aws_lambda_function" "bronze" {
  for_each         = local.sources
  function_name    = "minsa-bronze-${each.key}"
  role             = var.role_arn
  runtime          = "python3.11"
  handler          = "handler.lambda_handler"
  timeout          = 900
  memory_size      = lookup(local.mem, each.key, 512)
  filename         = "${var.build_dir}/${each.key}.zip"
  source_code_hash = filebase64sha256("${var.build_dir}/${each.key}.zip")
  layers           = [aws_lambda_layer_version.common.arn]
  ephemeral_storage {
    size = 2048
  }
  environment {
    variables = {
      S3_BUCKET  = var.data_bucket
      APP_REGION = data.aws_region.current.name
    }
  }
}

# ── Lambda mobile_api (API REST para la app móvil vía API Gateway) ──
# Layer con psycopg2 (driver Redshift) construido por scripts/deploy_mobile_api.sh
resource "aws_lambda_layer_version" "mobile_api_deps" {
  layer_name          = "minsa-mobile-api-deps"
  filename            = "${var.build_dir}/mobile_api_layer.zip"
  source_code_hash    = filebase64sha256("${var.build_dir}/mobile_api_layer.zip")
  compatible_runtimes = ["python3.11"]
}

variable "mobile_subnet_ids" {
  type = list(string)
}
variable "mobile_sg_id" {
  type = string
}

resource "aws_lambda_function" "mobile_api" {
  dynamic "vpc_config" {
    for_each = length(var.mobile_subnet_ids) > 0 ? [1] : []
    content {
      subnet_ids         = var.mobile_subnet_ids
      security_group_ids = [var.mobile_sg_id]
    }
  }
  function_name    = "minsa-mobile-api"
  role             = var.mobile_api_role_arn
  runtime          = "python3.11"
  handler          = "handler.lambda_handler"
  timeout          = 30
  memory_size      = 512
  filename         = "${var.build_dir}/mobile_api.zip"
  source_code_hash = filebase64sha256("${var.build_dir}/mobile_api.zip")
  layers           = [aws_lambda_layer_version.mobile_api_deps.arn]

  environment {
    variables = {
      SECRET_ARN              = var.secret_arn
      GEMINI_API_KEY          = var.gemini_api_key
      DIGEMID_UMBRAL_MESES    = tostring(var.digemid_umbral_meses)
      ANOMALY_SCORE_THRESHOLD = tostring(var.anomaly_score_threshold)
      APP_REGION              = data.aws_region.current.name
    }
  }
}

output "function_names" {
  value = [for f in aws_lambda_function.bronze : f.function_name]
}
output "function_arns" {
  value = { for k, f in aws_lambda_function.bronze : k => f.arn }
}
output "mobile_api_function_name" {
  value = aws_lambda_function.mobile_api.function_name
}
output "mobile_api_invoke_arn" {
  value = aws_lambda_function.mobile_api.invoke_arn
}
