-- ============================================================================
--  01_dimensiones.sql   |  Capa Gold / DWH  |  Amazon Redshift Serverless
--  Modelo Estrella - MINSA Anemia Infantil
--
--  Adaptado de PostgreSQL a Redshift (v3):
--    * IDENTITY(1,1) en lugar de GENERATED ALWAYS AS IDENTITY
--    * Sin CREATE INDEX (Redshift no usa índices btree): se usan DISTKEY/SORTKEY
--    * Dimensiones con DISTSTYLE ALL (tablas pequeñas, se replican a cada nodo)
--    * Seeds sin ON CONFLICT (no soportado): se usa WHERE NOT EXISTS
--
--  Ejecutar PRIMERO (dimensiones), luego 02_hechos.sql y 03_ml.sql.
-- ============================================================================

CREATE TABLE IF NOT EXISTS dim_tiempo (
    id_tiempo   INT IDENTITY(1,1) PRIMARY KEY,
    fecha       DATE        NOT NULL,
    anio        SMALLINT    NOT NULL,
    mes         SMALLINT    NOT NULL,
    nombre_mes  VARCHAR(12) NOT NULL,
    trimestre   SMALLINT    NOT NULL
) DISTSTYLE ALL SORTKEY (fecha);
COMMENT ON TABLE dim_tiempo IS 'Dimensión de tiempo a granularidad de día, derivada de FechaAtencion.';

CREATE TABLE IF NOT EXISTS dim_geografia (
    id_geografia    INT IDENTITY(1,1) PRIMARY KEY,
    ubigeo          VARCHAR(6)  NOT NULL,
    departamento    VARCHAR(60),
    provincia       VARCHAR(60),
    distrito        VARCHAR(60),
    region_critica  BOOLEAN     DEFAULT FALSE
) DISTSTYLE ALL SORTKEY (ubigeo);
COMMENT ON TABLE dim_geografia IS 'Dimensión geográfica a nivel distrital (ubigeo del establecimiento).';

CREATE TABLE IF NOT EXISTS dim_establecimiento (
    id_establecimiento  INT IDENTITY(1,1) PRIMARY KEY,
    codigo_renipress    VARCHAR(20)  NOT NULL,
    nombre              VARCHAR(150),
    categoria           VARCHAR(10),
    clasificacion       VARCHAR(120),
    diresa              VARCHAR(80),
    red                 VARCHAR(80),
    microred            VARCHAR(80),
    altitud_msnm        INT,
    latitud             NUMERIC(10,6),
    longitud            NUMERIC(10,6),
    estado              VARCHAR(30)
) DISTSTYLE ALL SORTKEY (codigo_renipress);
COMMENT ON TABLE dim_establecimiento IS 'Dimensión de establecimientos de salud (SIEN-HIS + RENIPRESS).';

CREATE TABLE IF NOT EXISTS dim_diagnostico (
    id_diagnostico    INT IDENTITY(1,1) PRIMARY KEY,
    dx_anemia         VARCHAR(30) NOT NULL,
    nivel_severidad   SMALLINT    NOT NULL,
    es_anemia         BOOLEAN     NOT NULL,
    codigo_cie10_ref  VARCHAR(10)
) DISTSTYLE ALL SORTKEY (dx_anemia);
COMMENT ON TABLE dim_diagnostico IS 'Dimensión de diagnóstico de anemia por nivel de severidad.';

CREATE TABLE IF NOT EXISTS dim_paciente (
    id_paciente  INT IDENTITY(1,1) PRIMARY KEY,
    sexo         VARCHAR(1)  NOT NULL,
    grupo_edad   VARCHAR(20) NOT NULL
) DISTSTYLE ALL SORTKEY (grupo_edad);
COMMENT ON TABLE dim_paciente IS 'Dimensión demográfica (sexo + grupo de edad). El origen no trae identificador de niño.';

CREATE TABLE dim_medicamento (
    id_medicamento      INT IDENTITY(1,1) PRIMARY KEY,
    codigo_med          VARCHAR(30) NOT NULL,
    nombre_med          VARCHAR(200),
    forma_farmaceutica  VARCHAR(100),
    categoria_med       VARCHAR(100),
    es_hierro           BOOLEAN DEFAULT FALSE,
    es_petitorio        BOOLEAN DEFAULT FALSE,
    es_estrategico      BOOLEAN DEFAULT FALSE
) DISTSTYLE ALL SORTKEY (codigo_med);

COMMENT ON TABLE dim_medicamento IS 'Dimensión de medicamentos completa (DIGEMID).';

-- Semillas de dim_diagnostico (Redshift no soporta ON CONFLICT -> WHERE NOT EXISTS)
INSERT INTO dim_diagnostico (dx_anemia, nivel_severidad, es_anemia, codigo_cie10_ref)
SELECT s.dx, s.niv, s.esa, s.cie FROM (
              SELECT 'Normal'          AS dx, 0 AS niv, FALSE AS esa, CAST(NULL AS VARCHAR(10)) AS cie
    UNION ALL SELECT 'Anemia Leve',     1, TRUE,  'D50.9'
    UNION ALL SELECT 'Anemia Moderada', 2, TRUE,  'D50.9'
    UNION ALL SELECT 'Anemia Severa',   3, TRUE,  'D50.9'
) s
WHERE NOT EXISTS (SELECT 1 FROM dim_diagnostico);
