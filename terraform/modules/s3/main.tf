# RESTRICCIÓN CRÍTICA: el bucket de datos YA EXISTE en producción con datos en
# bronze/ y silver/. Terraform NUNCA lo crea ni modifica — solo lo referencia.
variable "existing_bucket_name" {
  type = string
}

data "aws_s3_bucket" "data" {
  bucket = var.existing_bucket_name
}

output "bucket_id" {
  value = data.aws_s3_bucket.data.id
}
output "bucket_arn" {
  value = data.aws_s3_bucket.data.arn
}
