-- ============================================================================
--  02_hechos.sql   |  Capa Gold / DWH  |  Amazon Redshift Serverless
--  Tablas de HECHOS (3). Ejecutar DESPUÉS de 01_dimensiones.sql.
--
--  Adaptado a Redshift (v3):
--    * BIGINT IDENTITY(1,1) como PK surrogate
--    * DISTKEY (id_establecimiento) + SORTKEY (id_tiempo) para acelerar
--      los joins estrella y los filtros temporales de Power BI
--    * Sin CREATE INDEX. Las FKs quedan declaradas (informativas en Redshift,
--      ayudan al optimizador). Loaders psycopg2 sin cambios (TRUNCATE+INSERT).
-- ============================================================================

CREATE TABLE IF NOT EXISTS hecho_atencion_anemia (
    id_atencion          BIGINT IDENTITY(1,1) PRIMARY KEY,
    id_tiempo            INTEGER NOT NULL,
    id_establecimiento   INTEGER NOT NULL,
    id_geografia         INTEGER NOT NULL,
    id_diagnostico       INTEGER NOT NULL,
    id_paciente          INTEGER NOT NULL,
    edad_meses           NUMERIC(6,2),
    hemoglobina          NUMERIC(5,2),
    hbc_corregida        NUMERIC(7,4),
    flag_anemia          SMALLINT DEFAULT 0 NOT NULL,
    tuvo_cred            SMALLINT,
    recibio_hierro       SMALLINT,
    recibio_consejeria   SMALLINT,
    tiene_sis            SMALLINT,
    tiene_juntos         SMALLINT,
    tiene_qaliwarma      SMALLINT,
    FOREIGN KEY (id_tiempo)          REFERENCES dim_tiempo(id_tiempo),
    FOREIGN KEY (id_establecimiento) REFERENCES dim_establecimiento(id_establecimiento),
    FOREIGN KEY (id_geografia)       REFERENCES dim_geografia(id_geografia),
    FOREIGN KEY (id_diagnostico)     REFERENCES dim_diagnostico(id_diagnostico),
    FOREIGN KEY (id_paciente)        REFERENCES dim_paciente(id_paciente)
) DISTKEY (id_establecimiento) SORTKEY (id_tiempo);
COMMENT ON TABLE hecho_atencion_anemia IS 'Hechos de atención de anemia. Grano: una atención de hemoglobina por niño.';

CREATE TABLE IF NOT EXISTS hecho_evaluacion_dci (
    id_dci               BIGINT IDENTITY(1,1) PRIMARY KEY,
    id_tiempo            INTEGER NOT NULL,
    id_establecimiento   INTEGER NOT NULL,
    id_geografia         INTEGER NOT NULL,
    id_paciente          INTEGER NOT NULL,
    dx_te                VARCHAR(60),
    edad_meses           NUMERIC(6,2),
    peso                 NUMERIC(6,2),
    talla                NUMERIC(6,2),
    z_talla_edad         NUMERIC(6,2),
    z_peso_edad          NUMERIC(6,2),
    z_peso_talla         NUMERIC(6,2),
    flag_dci             INTEGER,
    tuvo_cred            INTEGER,
    recibio_suplemento   INTEGER,
    recibio_consejeria   INTEGER,
    tiene_sis            INTEGER,
    tiene_juntos         INTEGER,
    tiene_qaliwarma      INTEGER,
    FOREIGN KEY (id_tiempo)          REFERENCES dim_tiempo(id_tiempo),
    FOREIGN KEY (id_establecimiento) REFERENCES dim_establecimiento(id_establecimiento),
    FOREIGN KEY (id_geografia)       REFERENCES dim_geografia(id_geografia),
    FOREIGN KEY (id_paciente)        REFERENCES dim_paciente(id_paciente)
) DISTKEY (id_establecimiento) SORTKEY (id_tiempo);
COMMENT ON TABLE hecho_evaluacion_dci IS 'Hechos de evaluación de desnutrición crónica (DCI). Grano: una evaluación T/E por niño.';

CREATE TABLE IF NOT EXISTS hecho_disponibilidad_medicamentos (
    id_disp              BIGINT IDENTITY(1,1) PRIMARY KEY,
    id_establecimiento   INTEGER NOT NULL,
    id_tiempo            INTEGER NOT NULL,
    departamento         VARCHAR(60),
    total_productos      INTEGER,
    sobrestock           INTEGER,
    normostock           INTEGER,
    substock             INTEGER,
    desabastecido        INTEGER,
    pct_disponibilidad   NUMERIC(6,2),
    pct_desabastecido    NUMERIC(6,2),
    pct_substock         NUMERIC(6,2),
    FOREIGN KEY (id_establecimiento) REFERENCES dim_establecimiento(id_establecimiento),
    FOREIGN KEY (id_tiempo)          REFERENCES dim_tiempo(id_tiempo)
) DISTKEY (id_establecimiento) SORTKEY (id_tiempo);
COMMENT ON TABLE hecho_disponibilidad_medicamentos IS 'Hechos de disponibilidad de medicamentos (DIGEMID). Grano: establecimiento x mes.';

CREATE TABLE IF NOT EXISTS hecho_stock_medicamento (
    id_stock             BIGINT IDENTITY(1,1) PRIMARY KEY,
    id_establecimiento   INTEGER NOT NULL,
    id_tiempo            INTEGER NOT NULL,
    id_medicamento       INTEGER NOT NULL,
    departamento         VARCHAR(60),
    stock_total          NUMERIC(14,2),
    consumo_total        NUMERIC(14,2),
    cpa                  NUMERIC(14,2),
    meses_cobertura      NUMERIC(8,2),
    precio_unitario      NUMERIC(12,4),
    indicador            VARCHAR(20),
    flag_desabastecido   SMALLINT,
    FOREIGN KEY (id_establecimiento) REFERENCES dim_establecimiento(id_establecimiento),
    FOREIGN KEY (id_tiempo)          REFERENCES dim_tiempo(id_tiempo),
    FOREIGN KEY (id_medicamento)     REFERENCES dim_medicamento(id_medicamento)
) DISTKEY (id_establecimiento) SORTKEY (id_tiempo);
COMMENT ON TABLE hecho_stock_medicamento IS 'Hechos de stock/desabastecimiento por medicamento (DIGEMID detalle). Grano: establecimiento x medicamento x mes.';