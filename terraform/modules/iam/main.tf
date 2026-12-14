variable "data_bucket_arn" {
  type = string
}
variable "sagemaker_role_arn" {
  type        = string
  description = "ARN del rol de ejecución de SageMaker (PassRole desde Airflow para AutoML/Training/Model)."
  default     = ""
}

data "aws_iam_policy_document" "s3_rw" {
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${var.data_bucket_arn}/*"]
  }
  statement {
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [var.data_bucket_arn]
  }
}

# ---- Lambda (Bronze) ----
data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "lambda" {
  name               = "minsa-bronze-lambda-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}
resource "aws_iam_role_policy_attachment" "lambda_basic" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_iam_role_policy" "lambda_s3" {
  name   = "s3-rw"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.s3_rw.json
}
resource "aws_iam_role_policy" "lambda_secrets" {
  name = "secrets-read"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = "arn:aws:secretsmanager:*:*:secret:minsa/dw-credentials-??????"
    }]
  })
}

# ---- AWS Batch / Fargate (Silver) ----
# Tanto el rol del job como el de ejecución los asume ecs-tasks.amazonaws.com (Fargate).
data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Rol del JOB (jobRoleArn): permisos de la app -> S3 + Secrets Manager
resource "aws_iam_role" "batch_job" {
  name               = "minsa-batch-job-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}
resource "aws_iam_role_policy" "batch_job_s3" {
  name   = "s3-rw"
  role   = aws_iam_role.batch_job.id
  policy = data.aws_iam_policy_document.s3_rw.json
}
resource "aws_iam_role_policy" "batch_job_secrets" {
  name = "secrets-read"
  role = aws_iam_role.batch_job.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = "arn:aws:secretsmanager:*:*:secret:minsa/dw-credentials-??????" }]
  })
}

# Rol de EJECUCIÓN (executionRoleArn): pull de ECR + logs (Fargate)
resource "aws_iam_role" "batch_execution" {
  name               = "minsa-batch-execution-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}
resource "aws_iam_role_policy_attachment" "batch_execution" {
  role       = aws_iam_role.batch_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# ---- Redshift (COPY desde S3) ----
data "aws_iam_policy_document" "redshift_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["redshift.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "redshift" {
  name               = "minsa-redshift-role"
  assume_role_policy = data.aws_iam_policy_document.redshift_assume.json
}
resource "aws_iam_role_policy" "redshift_s3" {
  name = "s3-read"
  role = aws_iam_role.redshift.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"]
      Resource = [var.data_bucket_arn, "${var.data_bucket_arn}/*"]
    }]
  })
}

# ---- EC2 / Airflow (orquestador) ----
data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "airflow_ec2" {
  name               = "minsa-airflow-ec2-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

# Permite desplegar por AWS Systems Manager (sin SSH ni llave privada).
resource "aws_iam_role_policy_attachment" "airflow_ec2_ssm" {
  role       = aws_iam_role.airflow_ec2.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_role_policy" "airflow_ec2" {
  name = "orchestration"
  role = aws_iam_role.airflow_ec2.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Acceso específico datos para diagnóstico/CLI desde EC2 (no se lo damos a Lambda/Batch para seguir el principio de menor privilegio)
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"]
        Resource = [var.data_bucket_arn, "${var.data_bucket_arn}/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = "arn:aws:secretsmanager:*:*:secret:minsa/dw-credentials-??????"
      },
      {
        # Permitir listar buckets (para diagnóstico/CLI) al hacer el EC2
        Effect   = "Allow"
        Action   = ["s3:ListAllMyBuckets"]
        Resource = ["*"]
      },
      {
        Effect = "Allow"
        Action = [
          "lambda:InvokeFunction",
          "batch:SubmitJob", "batch:DescribeJobs", "batch:ListJobs", "batch:TerminateJob",
          "sagemaker:CreateAutoMLJob", "sagemaker:DescribeAutoMLJob", "sagemaker:CreateModel",
          "sagemaker:CreateTransformJob", "sagemaker:DescribeTransformJob", "sagemaker:ListCandidatesForAutoMLJob",
          "sagemaker:ListAutoMLJobs",
          # v4 ML: Random Cut Forest (Training Job) + reuso de modelos en inferencia
          "sagemaker:CreateTrainingJob", "sagemaker:DescribeTrainingJob", "sagemaker:ListTrainingJobs",
          "sagemaker:ListModels", "sagemaker:DescribeModel",

          "sns:Publish", "ses:SendEmail", "ses:SendRawEmail",
          "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents",
          "ecr:GetAuthorizationToken",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
          "ecr:InitiateLayerUpload",
          "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload",
          "ecr:PutImage",
          "ecr:BatchCheckLayerAvailability"
        ]
        Resource = "*"
      },
      {
        # Permiso PassRole restringido a los roles de ejecución de tu arquitectura
        # (incluye el rol de SageMaker: requerido por CreateAutoMLJob,
        #  CreateTrainingJob y CreateModel lanzados desde los DAGs de ML)
        Effect = "Allow"
        Action = ["iam:PassRole"]
        Resource = compact([
          aws_iam_role.batch_job.arn,
          aws_iam_role.batch_execution.arn,
          var.sagemaker_role_arn
        ])
      }
    ]
  })
}

# ---- Lambda mobile_api (API para la app móvil) ----
resource "aws_iam_role" "mobile_api" {
  name               = "minsa-mobile-api-lambda-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}
resource "aws_iam_role_policy_attachment" "mobile_vpc" {
  count      = var.enable_mobile_vpc ? 1 : 0
  role       = aws_iam_role.mobile_api.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

variable "enable_mobile_vpc" {
  type = bool
}

resource "aws_iam_role_policy_attachment" "mobile_api_basic" {
  role       = aws_iam_role.mobile_api.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_iam_role_policy" "mobile_api" {
  name = "mobile-api-access"
  role = aws_iam_role.mobile_api.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = "arn:aws:secretsmanager:*:*:secret:minsa/dw-credentials-??????"
      },
      {
        Effect   = "Allow"
        Action   = ["ses:SendEmail", "ses:SendRawEmail"]
        Resource = "*"
      }
    ]
  })
}
resource "aws_iam_instance_profile" "airflow_ec2" {
  name = "minsa-airflow-ec2-profile"
  role = aws_iam_role.airflow_ec2.name
}

output "lambda_role_arn" {
  value = aws_iam_role.lambda.arn
}
output "batch_job_role_arn" {
  value = aws_iam_role.batch_job.arn
}
output "batch_execution_role_arn" {
  value = aws_iam_role.batch_execution.arn
}
output "redshift_role_arn" {
  value = aws_iam_role.redshift.arn
}
output "airflow_instance_profile" {
  value = aws_iam_instance_profile.airflow_ec2.name
}
output "mobile_api_role_arn" {
  value = aws_iam_role.mobile_api.arn
}
