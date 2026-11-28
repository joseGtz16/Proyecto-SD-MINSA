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
variable "base_capacity" {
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
  publicly_accessible = true
  port                = 5439
  

  config_parameter {
    parameter_key   = "max_query_execution_time"
    parameter_value = "3600"
  }

  lifecycle {
    ignore_changes = [
      port,
      base_capacity,
      config_parameter,
    ]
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
