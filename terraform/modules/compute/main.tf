variable "instance_type" {
  type = string
}
variable "key_name" {
  type = string
}
variable "ami_id" {
  type = string
}
variable "ssh_allowed_cidr" {
  type = string
}
variable "instance_profile" {
  type = string
}

resource "aws_security_group" "airflow" {
  name        = "minsa-airflow-sg"
  description = "Airflow EC2: HTTPS/HTTP publicos, 8080 CERRADO, SSH restringido"

  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTP (redirige a HTTPS via nginx)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_allowed_cidr]
  }
  # Puerto 8080 (Airflow webserver) NO se expone: solo accesible localmente tras nginx.
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "airflow" {
  ami                    = var.ami_id
  instance_type          = var.instance_type
  key_name               = var.key_name
  iam_instance_profile   = var.instance_profile
  vpc_security_group_ids = [aws_security_group.airflow.id]
  user_data              = <<-USERDATA
    #!/bin/bash
    set -e
    apt-get update -y
    apt-get install -y docker.io docker-compose-plugin nginx certbot python3-certbot-nginx git
    systemctl enable --now docker
    usermod -aG docker ubuntu
  USERDATA
  tags = {
    Name = "minsa-airflow"
  }
  root_block_device {
    volume_size = 16
    volume_type = "gp3"
  }
}

resource "aws_eip" "airflow" {
  instance = aws_instance.airflow.id
  domain   = "vpc"
}

output "public_ip" {
  value = aws_eip.airflow.public_ip
}
output "instance_id" {
  value = aws_instance.airflow.id
}
