-- ============================================================================
--  04_ml_normalized.sql   |  Capa Gold / DWH  |  Amazon Redshift Serverless
--  Tablas normalizadas para predicciones ML (reemplazan resultados_ml).
--
--  3 tablas independientes, cada una con columnas específicas para su modelo:
--    1. pred_anemia      — Clasificación de severidad (RandomForest)
--    2. pred_cobertura   — Regresión de meses de cobertura (GradientBoosting)
--    3. pred_anomalias   — Detección de anomalías de stock (IsolationForest)
--
--  El campo `departamento` se incluye directamente desde Silver para evitar
--  LEFT JOINs con dim_establecimiento que producían 'SIN DATO'.
--
--  Ejecutar DESPUÉS de 01_dimensiones.sql, 02_hechos.sql, 03_ml.sql.
--  La tabla resultados_ml se mantiene temporalmente por compatibilidad.
-- ============================================================================

-- 1. Predicciones de severidad de anemia (clasificación multiclase)
CREATE TABLE IF NOT EXISTS pred_anemia (
    id               BIGINT IDENTITY(1,1) PRIMARY KEY,
    version          VARCHAR(30),
    codigo_renipress VARCHAR(20),
    departamento     VARCHAR(60),
    establecimiento  VARCHAR(150),
    periodo          VARCHAR(6),         -- YYYYMM
    prediccion       VARCHAR(30),        -- Normal | Anemia Leve | Anemia Moderada | Anemia Severa
    probabilidad     NUMERIC(6,4),       -- max(predict_proba)
    generado_en      TIMESTAMP DEFAULT GETDATE()
) DISTSTYLE ALL SORTKEY (departamento);
COMMENT ON TABLE pred_anemia IS 'Predicciones de severidad de anemia infantil (RandomForestClassifier). Grano: una predicción por atención.';

-- 2. Predicciones de cobertura de medicamentos DIGEMID (regresión)
CREATE TABLE IF NOT EXISTS pred_cobertura (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    version               VARCHAR(30),
    codigo_renipress      VARCHAR(20),
    departamento          VARCHAR(60),
    establecimiento       VARCHAR(150),
    periodo               VARCHAR(6),         -- YYYYMM
    meses_cobertura_pred  NUMERIC(6,2),
    dias_cobertura_pred   NUMERIC(8,0),       -- meses * 30
    indicador_pred        VARCHAR(20),        -- critico | ok
    generado_en           TIMESTAMP DEFAULT GETDATE()
) DISTSTYLE ALL SORTKEY (departamento);
COMMENT ON TABLE pred_cobertura IS 'Predicciones de meses de cobertura de medicamentos (GradientBoostingRegressor). Grano: un registro de stock por EESS x periodo.';

-- 3. Detección de anomalías de stock (IsolationForest)
CREATE TABLE IF NOT EXISTS pred_anomalias (
    id               BIGINT IDENTITY(1,1) PRIMARY KEY,
    version          VARCHAR(30),
    codigo_renipress VARCHAR(20),
    departamento     VARCHAR(60),
    establecimiento  VARCHAR(150),
    codigo_med       VARCHAR(30),
    periodo          VARCHAR(6),         -- YYYYMM
    anomaly_score    NUMERIC(10,4),
    es_anomalia      BOOLEAN,
    generado_en      TIMESTAMP DEFAULT GETDATE()
) DISTSTYLE ALL SORTKEY (departamento);
COMMENT ON TABLE pred_anomalias IS 'Detección de anomalías de stock de medicamentos (IsolationForest). Grano: un registro de stock por EESS x medicamento x periodo.';
