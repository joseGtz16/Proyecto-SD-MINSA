# 🏛️ Arquitectura del Sistema: Data Pipeline & Machine Learning

Este documento detalla exhaustivamente la arquitectura técnica, los componentes de software, y el flujo de datos del proyecto MINSA.

El sistema está fundamentado en el paradigma de **Medallion Architecture**, procesando los datos de salud pública peruana a través de fases de ingesta, transformación, carga y modelado predictivo, culminando en interfaces de consumo para tomadores de decisiones.

---

## 1. Visión General (Diagrama Lógico)

```mermaid
graph TD
  subgraph Fuentes de Datos
    F1[SIEN-HIS: ZIPs MINSA]
    F2[RENIPRESS: API DKAN]
    F3[CIE-10: Excel MINSA]
    F4[DIGEMID: Web Scraping]
  end

  subgraph Capa Bronze: Ingesta Raw
    L1[Lambda: Bronze SIEN]
    L2[Lambda: Bronze RENIPRESS]
    L3[Lambda: Bronze CIE-10]
    L4[Lambda: Bronze DIGEMID]
  end

  subgraph Capa Silver: Transformación y Calidad
    B1[AWS Batch: silver_his.py]
    B2[AWS Batch: silver_dci.py]
    B3[AWS Batch: silver_reni.py]
    B4[AWS Batch: silver_digemid.py]
    B5[AWS Batch: silver_digemid_detalle.py]
    GE[Great Expectations Quality Gate]
  end

  subgraph Capa Gold: Data Warehouse
    RS[Amazon Redshift Serverless]
    RS_DIM[(Dimensiones)]
    RS_FACT[(Hechos)]
  end

  subgraph Capa Machine Learning
    ML1[AWS Batch: Random Forest Anemia]
    ML2[AWS Batch: Gradient Boosting DIGEMID]
    ML3[AWS Batch: Isolation Forest Anomalías]
  end

  subgraph Capa de Consumo
    PBI[Power BI: DirectQuery]
    ST[Streamlit: Dashboard Web]
    API[AWS Lambda: API REST]
    APP[React Native: Mobile App]
  end

  %% Relaciones
  F1 & F2 & F3 & F4 --> L1 & L2 & L3 & L4
  L1 & L2 & L3 & L4 -- Guarda en S3 --> S3_BRONZE[(S3: bronze/)]
  S3_BRONZE --> B1 & B2 & B3 & B4 & B5
  B1 & B2 & B3 & B4 & B5 --> GE
  GE -- Parquet Validado --> S3_SILVER[(S3: silver/)]
  
  S3_SILVER -- Loaders psycopg2 --> RS_DIM & RS_FACT
  S3_SILVER -- Inferencia ML --> ML1 & ML2 & ML3
  ML1 & ML2 & ML3 -- Predicciones --> RS_FACT
  
  RS_DIM & RS_FACT --> PBI & ST & API
  API --> APP

  %% Orquestación
  AF[Apache Airflow en EC2] -. Orquesta y Monitorea .-> L1
  AF -. Orquesta y Monitorea .-> B1
  AF -. Orquesta y Monitorea .-> RS_DIM
  AF -. Orquesta y Monitorea .-> ML1
```

---

## 2. Fuentes de Datos (Orígenes)

La materia prima del pipeline proviene de 4 orígenes gubernamentales oficiales:

| Fuente | Tipo de Origen | Datos Extraídos | Frecuencia |
| :--- | :--- | :--- | :--- |
| **SIEN-HIS** | Archivos ZIP (Datos Abiertos) | Atenciones clínicas, niveles de hemoglobina, peso y talla infantil (ENDES). | Mensual |
| **RENIPRESS** | API REST (SUSALUD DKAN) | Padrón nacional de establecimientos de salud (georreferenciación, nivel, estado). | Mensual |
| **CIE-10** | Documento Excel (REUNIS) | Catálogo estándar de enfermedades y diagnósticos clínicos. | Estático/Anual |
| **DIGEMID** | Web Scraping (HTML/Excel) | Disponibilidad de medicamentos esenciales (Hierro, Zinc, Ácido Fólico, etc.) en EESS. | Mensual |

---

## 3. Capa Bronze (Ingesta Raw)

El objetivo de Bronze es extraer los datos de sus fuentes sin aplicar lógica de negocio, persistiendo el formato original en el Data Lake (Amazon S3).

- **Tecnología:** 4 funciones **AWS Lambda** (Python 3.11).
- **Justificación:** Al ser procesos de extracción puros ligados a llamadas de red (I/O Bound), Lambda es la opción más económica y escalable.
- **Tolerancia a fallos:** Se utiliza la librería `tenacity` para reintentar peticiones caídas y cada fuente guarda su "estado de ingesta" en S3 (`_state/{fuente}.json`) para permitir ingestas incrementales sin sobreescribir históricos de forma accidental.

---

## 4. Capa Silver (Transformación y Quality Gate)

En esta fase se procesa la data cruda, se limpia y se somete a rigurosas reglas de negocio, almacenándose en formato columnar **Parquet** particionado por fecha.

- **Tecnología:** Contenedores Docker efímeros ejecutados en **AWS Batch con AWS Fargate**.
- **Justificación:** La limpieza de millones de registros demanda memoria RAM y procesamiento intenso (CPU Bound), lo que excede los límites de tiempo de AWS Lambda (15 mins). Batch + Fargate provee cómputo bajo demanda exacto para estas cargas.
- **Jobs Principales:**
  - `silver_his.py`: Filtra pacientes sin datos de hemoglobina y cruza ubicaciones.
  - `silver_dci.py`: Calcula y valida el puntaje Z-Score de crecimiento (estándar OMS).
  - `silver_reni.py`: Genera la dimensión maestra de establecimientos.
  - `silver_digemid.py`: Agrega consumos y disponibilidad de stock.
  - `silver_digemid_detalle.py`: Procesa el panel temporal de medicamentos para el aviso temprano de desabastecimiento.
- **Quality Gate:** Cada script ejecuta un suite de **Great Expectations** antes de escribir a S3. Si la calidad del dataset cae bajo un umbral de tolerancia (ej. demasiados registros nulos en "altitud"), el job falla y Airflow detiene el pipeline, evitando propagar datos sucios.

---

## 5. Capa Gold (Data Warehouse)

El objetivo de Gold es disponer la información en un modelo analítico altamente optimizado para Business Intelligence.

- **Tecnología:** **Amazon Redshift Serverless**.
- **Justificación:** Permite escalar la capacidad de cómputo analítico (RPU) bajo demanda. Ideal para modelos dimensionales masivos.
- **Modelado:** Esquema Estrella.
  - **Dimensiones (`DISTSTYLE ALL`):** `dim_tiempo`, `dim_geografia`, `dim_establecimiento`, `dim_diagnostico`, `dim_paciente`, `dim_medicamento`. Al ser pequeñas, se replican en todos los nodos.
  - **Hechos (`DISTKEY` por EESS):** `hecho_atencion_anemia`, `hecho_evaluacion_dci`, `hecho_disponibilidad_medicamentos`, `hecho_stock_medicamento`.
- **Carga:** Airflow ejecuta loaders de Python (`psycopg2`) que leen los Parquet de la capa Silver y los insertan en lotes con `psycopg2.extras.execute_values` (`page_size` de 5 000 a 10 000 filas). Las dimensiones se completan con tablas temporales y `INSERT … LEFT JOIN … WHERE NULL`. En la nube privada, la misma lógica se ejecuta dentro de un lock distribuido y una transacción 2PC (ver [SISTEMAS_DISTRIBUIDOS.md](SISTEMAS_DISTRIBUIDOS.md)).

---

## 6. Capa Machine Learning

Algoritmos de **Scikit-Learn** ejecutados asíncronamente en **AWS Batch (Fargate)**.
Detalle completo —incluyendo cómo se eliminó la fuga de datos que inflaba las
métricas— en [`MACHINE_LEARNING.md`](MACHINE_LEARNING.md).

- **Riesgo de anemia (tamizaje):** `HistGradientBoostingClassifier` calibrado, **sin
  hemoglobina** (esa feature derivaba el diagnóstico por fórmula OMS → fuga). Predice
  a quién priorizar para tamizaje. AUC 0.73, lift 2.8× en el decil superior.
- **Riesgo de desabastecimiento DIGEMID:** `HistGradientBoostingClassifier`. Predice
  la probabilidad de que cada medicamento caiga en desabastecimiento el mes siguiente
  (AUC 0.93). Reemplazó a una regresión que no le ganaba a "copiar el mes anterior".
- **Anomalías de stock:** `IsolationForest` (no supervisado, exploratorio).

> Las métricas del modelo son deliberadamente modestas y **reales**, previniendo la fuga de datos al predecir a futuro basándose estrictamente en información disponible en el presente.

Las inferencias se inyectan como tablas pre-calculadas en Redshift (`pred_anemia`,
`pred_cobertura`, `pred_anomalias`).

---

## 7. Orquestación (Apache Airflow)

El "director de orquesta" de todo el flujo es **Apache Airflow 2.9**, corriendo sobre una instancia **Amazon EC2**.

Airflow está estructurado en DAGs desacoplados:
1. **`minsa_bronze_dag`**: Ejecuta las Lambdas de ingesta en paralelo.
2. **`minsa_silver_dag`**: Reacciona mediante *S3KeySensors* y lanza las transformaciones de Batch.
3. **`minsa_gold_dag`**: Carga los hechos/dimensiones a Redshift, valida con `COUNT(*)` y corre `VACUUM`/`ANALYZE`.
4. **`minsa_ml_train_dag`**: Entrena los 4 modelos en paralelo (anemia, anemia_risk, digemid, rcf).
5. **`minsa_ml_infer_dag`**: Infiere y carga las predicciones a Redshift (`pred_*`).

Si un DAG falla, Airflow envía notificaciones vía correo electrónico utilizando **Amazon SES (Simple Email Service)**.

---

## 8. Capa de Consumo (Aplicaciones de Usuario)

La arquitectura es consumida en tres frentes:

1. **Power BI:** Conectado directamente vía **DirectQuery** a Redshift para análisis corporativo de alto nivel, cruce de KPIs y visualización histórica.
2. **Streamlit Web Dashboard:** Aplicación en Python alojada localmente/servidor. Consume Redshift para mostrar mapas de calor interactivos y gráficos dinámicos. Incluye integración con modelos de lenguaje LLM (Google Gemini) para extraer explicaciones automatizadas sobre los gráficos de salud mostrados.
3. **Aplicación Móvil (React Native + Expo):** App orientada a los ejecutivos médicos y logísticos en el campo. Lee datos desde Redshift a través de una API Serverless (AWS Lambda + API Gateway), mostrando alertas rojas, amarillas y verdes basadas en las predicciones del pipeline de ML.

---

## 9. Infraestructura como Código (IaC) y CI/CD

El ecosistema entero es reproducible a través de infraestructura declarativa.

- **Terraform:** Contiene módulos independientes (`s3`, `iam`, `lambda`, `batch`, `redshift`, `secrets`, `cloudwatch`, `compute`) que permiten destruir y volver a levantar la arquitectura entera en minutos en cualquier cuenta de AWS.
- **GitHub Actions:**
  - `ci.yml`: Linters de código Python (`ruff`) y validación sintáctica de Terraform.
  - `deploy_infra.yml`: Plan y aplicación de los recursos Terraform en cada push a `main`.
  - `deploy_airflow.yml`: Empaquetado automático de la imagen Docker de Airflow hacia Amazon ECR y despliegue por SSH a la instancia EC2 principal.
