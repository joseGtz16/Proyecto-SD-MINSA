# ============================================================================
# API Gateway HTTP (v2, NO REST) para la app móvil MINSA.
# Integración Lambda proxy (payload 2.0) con la Lambda mobile_api.
# CORS habilitado para desarrollo local (Expo Go). Stage prod con auto-deploy.
# ============================================================================

variable "lambda_invoke_arn" {
  type        = string
  description = "Invoke ARN de la Lambda mobile_api."
}
variable "lambda_function_name" {
  type        = string
  description = "Nombre de la Lambda mobile_api (para el permiso de invocación)."
}

resource "aws_apigatewayv2_api" "mobile" {
  name          = "minsa-mobile-api"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = ["*"] # desarrollo local (Expo Go / Streamlit)
    allow_methods = ["GET", "POST", "OPTIONS"]
    allow_headers = ["content-type", "authorization"]
    max_age       = 3600
  }
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.mobile.id
  integration_type       = "AWS_PROXY"
  integration_uri        = var.lambda_invoke_arn
  payload_format_version = "2.0"
}

locals {
  # Esta lista debe cubrir TODO lo que enrute handler.lambda_handler: si una ruta
  # no está aquí, API Gateway responde 404 y la Lambda ni se invoca. Es lo que
  # pasaba con GET /periodos — implementada en el handler pero nunca registrada,
  # lo que dejaba el selector de periodo de la app móvil permanentemente vacío.
  routes = [
    "GET /alertas",
    "GET /periodos",
    "GET /predicciones/{modelo}",
    "GET /simular",
    "POST /simular/alerta",
  ]
}

variable "alert_jwt" {
  description = "Proveedor OIDC para proteger el envío de alertas desde la app."
  type        = object({ issuer = string, audience = string, scope = string })
  default     = null
}

resource "aws_apigatewayv2_authorizer" "alert" {
  count            = var.alert_jwt == null ? 0 : 1
  api_id           = aws_apigatewayv2_api.mobile.id
  name             = "minsa-alertas"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  jwt_configuration {
    issuer   = var.alert_jwt.issuer
    audience = [var.alert_jwt.audience]
  }
}

resource "aws_apigatewayv2_route" "routes" {
  for_each             = toset(local.routes)
  api_id               = aws_apigatewayv2_api.mobile.id
  route_key            = each.value
  authorization_type   = each.key == "POST /simular/alerta" ? (var.alert_jwt != null ? "JWT" : "AWS_IAM") : "NONE"
  authorizer_id        = each.key == "POST /simular/alerta" ? one(aws_apigatewayv2_authorizer.alert[*].id) : null
  authorization_scopes = each.key == "POST /simular/alerta" && var.alert_jwt != null ? [var.alert_jwt.scope] : null
  target               = "integrations/${aws_apigatewayv2_integration.lambda.id}"
}

resource "aws_apigatewayv2_stage" "prod" {
  api_id      = aws_apigatewayv2_api.mobile.id
  name        = "prod"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }

  route_settings {
    route_key              = aws_apigatewayv2_route.routes["GET /simular"].route_key
    throttling_burst_limit = 4
    throttling_rate_limit  = 2
  }

  route_settings {
    route_key              = aws_apigatewayv2_route.routes["POST /simular/alerta"].route_key
    throttling_burst_limit = 1
    throttling_rate_limit  = 0.1
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = var.lambda_function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.mobile.execution_arn}/*/*"
}

output "api_url" {
  value       = aws_apigatewayv2_stage.prod.invoke_url
  description = "URL base del API (va en mobile/.env como EXPO_PUBLIC_API_URL)."
}
