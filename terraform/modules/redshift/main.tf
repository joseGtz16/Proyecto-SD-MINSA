# Amazon Redshift Serverless para la capa Gold (reemplaza RDS PostgreSQL).
variable "db_name" {
  type    = string
  default = "minsa_dw"
}
variable "username" {
  type = string
}
variable "password" {
  type      = string
  sensitive = true
}
variable "redshift_role_arn" {
  type = string
}
# Capacidad base en RPU (1 RPU = 16 GB). 4 RPU es el mínimo (~$1.50/h de consulta activa en us-east-1);
# 8 RPU duplica la tarifa y solo acelera las consultas que escalan con más cómputo.
variable "base_capacity" {
  type    = number
  default = 4
}
# Tope del autoescalado en RPU: acota el costo máximo por hora (múltiplo de 8).
variable "max_capacity" {
  type    = number
  default = 8
}

resource "aws_redshiftserverless_namespace" "minsa" {
  namespace_name      = "minsa-dw"
  db_name             = var.db_name
  admin_username      = var.username
  admin_user_password = var.password
  iam_roles           = [var.redshift_role_arn]
}

resource "aws_redshiftserverless_workgroup" "minsa" {
  namespace_name      = aws_redshiftserverless_namespace.minsa.namespace_name
  workgroup_name      = "minsa-workgroup"
  base_capacity       = var.base_capacity
  max_capacity        = var.max_capacity
  publicly_accessible = false
  security_group_ids  = [aws_security_group.warehouse.id]
  port                = 5439

  config_parameter {
    parameter_key   = "max_query_execution_time"
    parameter_value = "3600"
  }

  # base_capacity/max_capacity ya NO se ignoran: cambiarlos en Terraform se aplica.
  # (Editar la capacidad base puede cancelar consultas en curso.)
  lifecycle {
    ignore_changes = [
      port,
      config_parameter,
    ]
    # La API de Redshift Serverless rechaza estas combinaciones recién en el apply; mejor fallar en el plan.
    precondition {
      condition     = var.base_capacity >= 4 && var.base_capacity % 4 == 0
      error_message = "base_capacity debe ser >= 4 y múltiplo de 4 (RPU)."
    }
    precondition {
      condition     = var.max_capacity >= var.base_capacity && var.max_capacity % 8 == 0
      error_message = "max_capacity debe ser >= base_capacity y múltiplo de 8 (RPU)."
    }
  }
}

output "endpoint" {
  value = aws_redshiftserverless_workgroup.minsa.endpoint[0].address
}
output "port" {
  value = aws_redshiftserverless_workgroup.minsa.endpoint[0].port
}
output "db_name" {
  value = var.db_name
}
output "workgroup" {
  value = aws_redshiftserverless_workgroup.minsa.workgroup_name
}

variable "client_groups" {
  type = map(string)
}

resource "aws_security_group" "warehouse" {
  name_prefix = "minsa-redshift-"
  description = "Redshift access from Airflow and Batch"
}

resource "aws_vpc_security_group_ingress_rule" "warehouse" {
  for_each                     = var.client_groups
  security_group_id            = aws_security_group.warehouse.id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 5439
  to_port                      = 5439
}
