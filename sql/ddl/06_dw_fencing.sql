-- ============================================================================
--  06_dw_fencing.sql   |  Capa Gold / DWH  |  Amazon Redshift Serverless y PostgreSQL
--
--  Tabla de cercado (fencing) del DWH. El recurso protegido valida el token DENTRO de la misma transaccion
--  que escribe los datos (ver services/common/minsa_dist/fencing.py):
--
--      UPDATE dw_fencing SET token = :t WHERE resource = :r AND token <= :t
--
--  Si no actualiza exactamente una fila, el titular es obsoleto y la transaccion se revierte.
--
--  La fila de cada recurso se SIEMBRA aqui, en el DDL, y no en tiempo de ejecucion: asi no existe la
--  carrera de "crear la fila" entre dos titulares simultaneos. Si la fila faltara, el cargador falla CERRADO.
--
--  Se evita a proposito ON CONFLICT / MERGE: no estan verificados en Redshift. Se usa la forma portable
--  INSERT ... SELECT ... WHERE NOT EXISTS, que sirve en ambos motores y es idempotente.
-- ============================================================================

CREATE TABLE IF NOT EXISTS dw_fencing (
    resource  VARCHAR(100) NOT NULL,
    token     BIGINT       NOT NULL DEFAULT 0,
    PRIMARY KEY (resource)
);

-- Recurso cuyas dimensiones se actualizan bajo el lock distribuido "dw:dimensions"
INSERT INTO dw_fencing (resource, token)
SELECT 'dw:dimensions', 0
WHERE NOT EXISTS (SELECT 1 FROM dw_fencing WHERE resource = 'dw:dimensions');
