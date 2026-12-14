variable "instance_type" {
  type = string
}
variable "key_name" {
  type = string
}
variable "ami_id" {
  type = string
}
variable "guest_cidr" {
  type = string
}
variable "ssh_allowed_cidr" {
  type = string
}
# Versiones de Docker FIJADAS (reproducibilidad). Para actualizarlas: `apt-cache madison docker-ce` en Ubuntu 22.04
# con el repositorio oficial de Docker configurado, y comprobar con `apt-get install --dry-run`.
variable "docker_ce_version" {
  type = string
}
variable "containerd_version" {
  type = string
}
variable "docker_compose_plugin_version" {
  type = string
}
variable "instance_profile" {
  type = string
}

resource "aws_security_group" "airflow" {
  name        = "minsa-airflow-sg"
  description = "Airflow EC2: HTTPS/HTTP restringidos, 8080 CERRADO, SSH restringido"

  dynamic "ingress" {
    for_each = var.guest_cidr != "" && var.guest_cidr != var.ssh_allowed_cidr ? [var.guest_cidr] : []
    content {
      description = "Airflow guest HTTPS"
      from_port   = 443
      to_port     = 443
      protocol    = "tcp"
      cidr_blocks = [ingress.value]
    }
  }
  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [var.ssh_allowed_cidr]
  }
  ingress {
    description = "HTTP (redirige a HTTPS via nginx)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = [var.ssh_allowed_cidr]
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
    set -euxo pipefail
    export DEBIAN_FRONTEND=noninteractive

    # Docker desde el repositorio APT OFICIAL, con la clave verificada por huella y las versiones FIJADAS.
    # Antes: `apt-get install docker.io docker-compose-plugin nginx certbot ...` con `set -e`. En Ubuntu 22.04
    # `docker-compose-plugin` NO existe en los repositorios de Ubuntu, asi que el script abortaba y Docker nunca
    # se instalaba. Tampoco se instala nginx/certbot en el host: ninguna parte del despliegue los usa (el TLS lo
    # termina el contenedor nginx de compose.yaml con el certificado que genera scripts/setup_ssl.sh) y el paquete
    # arrancaba un nginx del host que ocupaba el puerto 80 del contenedor.
    apt-get update -y
    apt-get install -y ca-certificates curl gnupg git awscli
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    FPR_ESPERADA="9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
    FPR_REAL="$(gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc | awk -F: '/^fpr:/ {print $10; exit}')"
    if [ "$FPR_REAL" != "$FPR_ESPERADA" ]; then
      echo "La huella de la clave de Docker no coincide: $FPR_REAL" >&2
      exit 1
    fi
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu jammy stable" > /etc/apt/sources.list.d/docker.list
    apt-get update -y
    apt-get install -y docker-ce=${var.docker_ce_version} docker-ce-cli=${var.docker_ce_version} containerd.io=${var.containerd_version} docker-compose-plugin=${var.docker_compose_plugin_version}
    apt-mark hold docker-ce docker-ce-cli containerd.io docker-compose-plugin
    systemctl enable --now docker
    usermod -aG docker ubuntu
  USERDATA
  tags = {
    Name = "minsa-airflow"
  }
  # IMDSv2 obligatorio: un SSRF en Airflow no puede robar las credenciales del rol de la instancia con un GET simple.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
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

output "security_group_id" {
  value = aws_security_group.airflow.id
}
