-- ============================================================================
--  05_pred_cobertura_medicamento.sql  |  Capa Gold / DWH  |  Redshift Serverless
--
--  Añade el medicamento a pred_cobertura.
--
--  POR QUÉ: el grano real de la tabla siempre fue EESS x MEDICAMENTO x periodo
--  (una fila por cada medicamento en cada establecimiento), pero solo se guardaba
--  el establecimiento. Resultado: 24.463 filas para 3.032 EESS, es decir ~8 filas
--  por establecimiento, indistinguibles entre sí.
--
--  En la app eso se veía como 8 tarjetas del mismo EESS con números distintos y
--  sin decir de qué medicamento hablaba ninguna. Una alerta sobre la que no se
--  puede actuar: nadie sabe qué reponer.
--
--  El COMMENT anterior de la tabla decía "Grano: un registro de stock por EESS x
--  periodo", lo cual era incorrecto y probablemente el origen del descuido.
--
--  Ejecutar DESPUÉS de 03_ml_normalized.sql, UNA SOLA VEZ. Este .sql NO es idempotente:
--  Redshift no admite ADD COLUMN IF NOT EXISTS y repetirlo falla. La version idempotente
--  es la auto-migracion de load_ml_results.py, que consulta information_schema antes.
-- ============================================================================

ALTER TABLE pred_cobertura ADD COLUMN codigo_med VARCHAR(30);
ALTER TABLE pred_cobertura ADD COLUMN nombre_med VARCHAR(200);
ALTER TABLE pred_cobertura ADD COLUMN categoria_med VARCHAR(40);
-- Probabilidad (0-1) de caer en desabastecimiento el mes que viene: la salida real
-- del modelo (clasificador). meses_cobertura_pred pasó a ser la cobertura ACTUAL.
ALTER TABLE pred_cobertura ADD COLUMN riesgo_pred NUMERIC(6,4);

COMMENT ON TABLE pred_cobertura IS
  'Riesgo de desabastecimiento a t+1 (HistGradientBoostingClassifier). '
  'Grano: una predicción por ESTABLECIMIENTO x MEDICAMENTO. riesgo_pred = P(quiebre '
  'el mes que viene); meses_cobertura_pred = cobertura actual (contexto); '
  'indicador_pred = critico si riesgo_pred >= umbral; periodo = mes pronosticado (t+1).';

-- NOTA: esta migración también se auto-aplica en load_ml_results.py, para que el
-- DAG de inferencia la corra solo. Esta versión .sql es la referencia manual.
