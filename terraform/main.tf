# ============================================================================
# RAÍZ — plataforma MINSA (v3): Bronze Lambda · Silver AWS Batch+Fargate ·
# Gold Redshift Serverless · ML SageMaker AutoPilot · Airflow en EC2.
# Bucket de datos referenciado (no recreado)
# ============================================================================

module "s3" {
  source               = "./modules/s3"
  existing_bucket_name = var.existing_data_bucket
}

module "iam" {
  source             = "./modules/iam"
  data_bucket_arn    = module.s3.bucket_arn
  sagemaker_role_arn = module.sagemaker.execution_role_arn
}

module "lambda" {
  source      = "./modules/lambda"
  role_arn    = module.iam.lambda_role_arn
  data_bucket = module.s3.bucket_id
  build_dir   = "${path.module}/build"
  layer_zip   = "layer.zip"

  # Mobile_api (API para la app móvil)
  mobile_api_role_arn     = module.iam.mobile_api_role_arn
  secret_arn              = module.secrets.secret_arn
  gemini_api_key          = var.gemini_api_key
  digemid_umbral_meses    = var.digemid_umbral_meses
  anomaly_score_threshold = var.anomaly_score_threshold
}

module "api_gateway" {
  source               = "./modules/api_gateway"
  lambda_invoke_arn    = module.lambda.mobile_api_invoke_arn
  lambda_function_name = module.lambda.mobile_api_function_name
}

module "batch" {
  source                   = "./modules/batch"
  aws_region               = var.aws_region
  data_bucket              = module.s3.bucket_id
  ecr_registry             = var.ecr_registry
  ecr_repository           = var.ecr_repository
  batch_job_role_arn       = module.iam.batch_job_role_arn
  batch_execution_role_arn = module.iam.batch_execution_role_arn
  digemid_umbral_meses     = var.digemid_umbral_meses
  anomaly_score_threshold  = var.anomaly_score_threshold
}

module "redshift" {
  source            = "./modules/redshift"
  db_name           = var.redshift_db_name
  username          = var.redshift_admin_username
  password          = var.redshift_admin_password
  redshift_role_arn = module.iam.redshift_role_arn
  base_capacity     = var.redshift_base_capacity
  max_capacity      = var.redshift_max_capacity
}

module "sagemaker" {
  source               = "./modules/sagemaker"
  data_bucket_arn      = module.s3.bucket_arn
  create_studio_domain = var.create_studio_domain
}

module "secrets" {
  source            = "./modules/secrets"
  redshift_host     = module.redshift.endpoint
  redshift_db       = var.redshift_db_name
  redshift_user     = var.redshift_admin_username
  redshift_password = var.redshift_admin_password
  ses_sender        = var.ses_sender_email
  ses_recipient     = var.ses_recipient_email
  gemini_api_key    = var.gemini_api_key
}

module "compute" {
  source           = "./modules/compute"
  instance_type    = var.ec2_instance_type
  key_name         = var.ec2_key_name
  ami_id           = var.ec2_ami_id
  ssh_allowed_cidr = var.ssh_allowed_cidr
  instance_profile = module.iam.airflow_instance_profile

  docker_ce_version             = var.docker_ce_version
  containerd_version            = var.containerd_version
  docker_compose_plugin_version = var.docker_compose_plugin_version
}

module "cloudwatch" {
  source                = "./modules/cloudwatch"
  alert_email           = var.alert_email
  lambda_function_names = module.lambda.function_names
}
