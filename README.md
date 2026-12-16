<div align="center">

# MINSA · Sistema distribuido de datos y ML

Análisis y predicción de anemia y desnutrición crónica infantil en el Perú

![Python](https://img.shields.io/badge/Python_3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-232F3E?style=for-the-badge&logo=amazonwebservices&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-7B42BC?style=for-the-badge&logo=terraform&logoColor=white)

[Inicio rápido](#inicio-rápido) · [Arquitectura](#arquitectura) · [Tecnologías](#tecnologías) · [Configuración](docs/CONFIGURACION.md) · [Equipo](#equipo)

</div>

El sistema descarga datos públicos del MINSA, SUSALUD y DIGEMID, los limpia, los carga en un *data warehouse*, entrena modelos y muestra los resultados en un dashboard, una app móvil, Power BI y servicios REST y SOAP. El mismo código de dominio corre en una nube privada con contenedores y en AWS.

## Inicio rápido

Con Docker Desktop (8 GB de RAM) y Git Bash. No hace falta cuenta de AWS ni archivo `.env`.

```bash
git clone https://github.com/joseGtz16/Proyecto-SD-MINSA.git
cd Proyecto-SD-MINSA
docker compose -f compose.private-cloud.yaml up -d --build
WITH_ML=true ./scripts/demo_private_cloud.sh run
```

La corrida se ve en vivo en http://localhost/ws-demo/ y la API está documentada en http://localhost/api/docs. Todo lo demás está en la [guía de configuración](docs/CONFIGURACION.md).

## Arquitectura

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagramas/arquitectura-dark.png" />
  <img src="docs/diagramas/arquitectura.png" alt="Diagrama de arquitectura: clientes, nube privada en Docker/Kubernetes y AWS" />
</picture>

```mermaid
flowchart LR
  F[Fuentes públicas] --> B[Bronze<br/>descarga] --> S[Silver<br/>limpieza] --> G[Gold<br/>data warehouse] --> M[ML<br/>modelos]
  G --> C[Dashboard · App · Power BI · REST · SOAP]
  M --> C
```

| | Nube privada | Nube pública (AWS) |
|---|---|---|
| Coordinación | Microservicios que reaccionan a eventos en RabbitMQ | Airflow ordena Lambdas y Batch |
| Datos | SeaweedFS y PostgreSQL | S3 y Redshift Serverless |
| Despliegue | Docker Compose y Kubernetes | Terraform |

## Tecnologías

| Área | Tecnologías |
|---|---|
| Lenguajes | Python, JavaScript (Node.js), TypeScript, SQL |
| Servicios web | FastAPI (REST en JSON y XML), SOAP con WSDL, WebSocket con RxJS |
| Mensajería y coordinación | RabbitMQ, Consul, Redis |
| Datos | PostgreSQL, SeaweedFS, Amazon S3, Redshift Serverless |
| Machine learning | scikit-learn |
| Clientes | Streamlit, Expo / React Native, Power BI |
| Infraestructura | Docker Compose, Kubernetes, nginx, Terraform |
| AWS | Lambda, Batch, EC2, API Gateway, SES |
| Automatización y seguridad | Apache Airflow, GitHub Actions, Keycloak (OIDC) |

## Modelos

| Modelo | Qué responde |
|---|---|
| Riesgo de anemia | A qué niños tamizar primero, antes de la prueba de hemoglobina |
| Cobertura de medicamentos | Qué establecimientos se quedarán sin hierro el mes siguiente |
| Anomalías de stock | Dónde hay mermas inusuales que auditar |

## Temas de sistemas distribuidos

| Tema | Cómo se cubre | Comando para verlo |
|---|---|---|
| Escalabilidad | Varios workers se reparten el trabajo | `scale 4` |
| Transacciones distribuidas | Commit en dos fases con recuperación, saga y outbox | `2pc after_prepare` |
| Tolerancia a fallos | Reintentos y cola de mensajes erróneos | `dlq` |
| Servicios de nombres | Consul y DNS | `naming` |
| Servicios web | REST, SOAP, XML y JSON | `formats` |
| Middleware y tiempo real | RabbitMQ y WebSocket | `run` |

Cada comando se ejecuta como `./scripts/demo_private_cloud.sh <comando>` con el sistema encendido.

## Estructura

```text
services/    microservicios de la nube privada
src/         código de dominio (ingesta, limpieza, carga, ML, dashboard)
dags/        flujos de Airflow
mobile/      app móvil
contracts/   esquemas de eventos, XSD y WSDL
sql/         tablas del data warehouse y del catálogo
terraform/   infraestructura de AWS
k8s/         manifiestos de Kubernetes
power_bi/    reporte de Power BI
scripts/     demos y despliegue
tests/       pruebas
```

## Limitaciones

- Por defecto se trabaja con una muestra de los datos.
- RabbitMQ, Consul, Redis y PostgreSQL corren con una sola instancia.
- El commit en dos fases solo existe en la nube privada, porque Redshift no lo admite.
- Kubernetes se probó en un solo nodo.
- Las contraseñas por defecto son de demostración.

## Equipo

| Integrantes |
|---|
| Barrera Estrella, Fernando Anthony Steve |
| Fernández Díaz, Malco Enrique Junior |
| Gonzales Rodriguez, Adrian Josué |
| Gutiérrez Yachachin, José Emmanuel |
| Salas Echenique, André Israel |

Proyecto final de Sistemas Distribuidos, UNMSM, FISI, sección 3, 2026-II. Docente: Rubén Alexander Gil Calvo. Empezó en el curso de Inteligencia de Negocios (Grupo 5).
