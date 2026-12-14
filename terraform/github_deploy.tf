# Despliegue desde GitHub Actions sin claves guardadas: el workflow asume este rol por OIDC
# (credenciales temporales) y ordena el despliegue a la EC2 con SSM Run Command.
variable "github_repository" {
  type        = string
  default     = "joseGtz16/Proyecto-SD-MINSA"
  description = "owner/repo autorizado a asumir el rol de despliegue"
}

variable "github_repository_ids" {
  type        = string
  default     = "joseGtz16@209063563/Proyecto-SD-MINSA@1476032500"
  description = "owner@id/repo@id tal como GitHub lo pone en el sujeto del token OIDC"
}

resource "aws_iam_openid_connect_provider" "github" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

data "aws_iam_policy_document" "github_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    # Solo la rama main y el entorno prod de este repositorio. GitHub emite el sujeto con los IDs
    # numericos del propietario y del repo (formato nuevo, inmune a renombrados); se acepta tambien
    # el formato clasico por nombre.
    condition {
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "repo:${var.github_repository_ids}:ref:refs/heads/main",
        "repo:${var.github_repository_ids}:environment:prod",
        "repo:${var.github_repository}:ref:refs/heads/main",
        "repo:${var.github_repository}:environment:prod",
      ]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name                 = "minsa-github-deploy"
  assume_role_policy   = data.aws_iam_policy_document.github_assume.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "github_deploy" {
  name = "deploy"
  role = aws_iam_role.github_deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "RunCommandSoloEnLaEC2DeAirflow"
        Effect   = "Allow"
        Action   = ["ssm:SendCommand"]
        Resource = ["arn:aws:ec2:*:${data.aws_caller_identity.current.account_id}:instance/*"]
        Condition = {
          StringEquals = { "ssm:resourceTag/Name" = "minsa-airflow" }
        }
      },
      {
        Sid      = "DocumentoShell"
        Effect   = "Allow"
        Action   = ["ssm:SendCommand"]
        Resource = ["arn:aws:ssm:*::document/AWS-RunShellScript"]
      },
      {
        Sid      = "ConsultarResultado"
        Effect   = "Allow"
        Action   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations", "ssm:DescribeInstanceInformation"]
        Resource = ["*"]
      },
      {
        Sid      = "ActualizarLambdasBronze"
        Effect   = "Allow"
        Action   = ["lambda:UpdateFunctionCode", "lambda:GetFunction"]
        Resource = ["arn:aws:lambda:*:${data.aws_caller_identity.current.account_id}:function:minsa-bronze-*"]
      },
    ]
  })
}

output "github_deploy_role_arn" { value = aws_iam_role.github_deploy.arn }
