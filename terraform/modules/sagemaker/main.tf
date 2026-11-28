variable "data_bucket_arn" {
  type = string
}
variable "create_studio_domain" {
  type    = bool
  default = false
}

data "aws_iam_policy_document" "sm_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["sagemaker.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "sagemaker" {
  name               = "minsa-sagemaker-exec-role"
  assume_role_policy = data.aws_iam_policy_document.sm_assume.json
}
resource "aws_iam_role_policy_attachment" "sm_full" {
  role       = aws_iam_role.sagemaker.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSageMakerFullAccess"
}
data "aws_iam_policy_document" "sm_s3" {
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3:DeleteObject"]
    resources = [var.data_bucket_arn, "${var.data_bucket_arn}/*"]
  }
}
resource "aws_iam_role_policy" "sm_s3" {
  name   = "s3-access"
  role   = aws_iam_role.sagemaker.id
  policy = data.aws_iam_policy_document.sm_s3.json
}

# Dominio de SageMaker Studio (opcional; usa VPC/subnets por defecto)
data "aws_vpc" "default" {
  count   = var.create_studio_domain ? 1 : 0
  default = true
}
data "aws_subnets" "default" {
  count = var.create_studio_domain ? 1 : 0
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default[0].id]
  }
}
resource "aws_sagemaker_domain" "studio" {
  count       = var.create_studio_domain ? 1 : 0
  domain_name = "minsa-studio"
  auth_mode   = "IAM"
  vpc_id      = data.aws_vpc.default[0].id
  subnet_ids  = data.aws_subnets.default[0].ids
  default_user_settings {
    execution_role = aws_iam_role.sagemaker.arn
  }
}

output "execution_role_arn" {
  value = aws_iam_role.sagemaker.arn
}
output "studio_domain_id" {
  value = var.create_studio_domain ? aws_sagemaker_domain.studio[0].id : null
}
