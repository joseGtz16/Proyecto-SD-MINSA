variable "aws_region" {
  type    = string
  default = "us-east-1"
}
variable "state_bucket_name" {
  type        = string
  description = "Nombre GLOBALMENTE único del bucket NUEVO y separado para el state de Terraform."
}
variable "lock_table_name" {
  type    = string
  default = "minsa-tf-locks"
}
variable "tags" {
  type = map(string)
  default = {
    Project   = "minsa-anemia-data-pipeline"
    ManagedBy = "terraform-bootstrap"
  }
}
