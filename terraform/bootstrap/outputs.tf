output "state_bucket" { value = aws_s3_bucket.tf_state.id }
output "lock_table"   { value = aws_dynamodb_table.tf_locks.name }
output "backend_hint" {
  value = "Copia estos valores en terraform/backend.tf (bucket y dynamodb_table) y luego 'terraform init' en la raíz."
}
