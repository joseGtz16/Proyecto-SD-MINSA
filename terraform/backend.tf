# Backend remoto S3 + bloqueo DynamoDB.
# Rellenar 'bucket' y 'dynamodb_table' con los outputs del bootstrap, luego:
#   terraform init
terraform {
  backend "s3" {
    bucket         = "minsa-tfstate-2026"
    key            = "minsa/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "minsa-tf-locks"
    encrypt        = true
  }
}
