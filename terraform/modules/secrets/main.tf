variable "redshift_host" {
  type    = string
  default = ""
}
variable "redshift_db" {
  type = string
}
variable "redshift_user" {
  type = string
}
variable "redshift_password" {
  type      = string
  sensitive = true
}
variable "ses_sender" {
  type    = string
  default = "remitente-verificado@example.com"
}
variable "ses_recipient" {
  type    = string
  default = "destinatario@example.com"
}
variable "gemini_api_key" {
  type        = string
  sensitive   = true
  default     = ""
  description = "API key de Gemini (aistudio.google.com) para la Lambda mobile_api."
}

resource "aws_secretsmanager_secret" "dw" {
  name        = "minsa/dw-credentials"
  description = "Credenciales Redshift Serverless (Gold) + config SES para el pipeline MINSA."
}
resource "aws_secretsmanager_secret_version" "dw" {
  secret_id = aws_secretsmanager_secret.dw.id
  secret_string = jsonencode({
    REDSHIFT_HOST     = var.redshift_host
    REDSHIFT_PORT     = "5439"
    REDSHIFT_DB       = var.redshift_db
    REDSHIFT_USER     = var.redshift_user
    REDSHIFT_PASSWORD = var.redshift_password
    SES_SENDER        = var.ses_sender
    SES_RECIPIENT     = var.ses_recipient
    GEMINI_API_KEY    = var.gemini_api_key
  })
}
output "secret_arn" {
  value = aws_secretsmanager_secret.dw.arn
}
