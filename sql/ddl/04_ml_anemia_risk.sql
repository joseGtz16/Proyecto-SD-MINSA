-- ============================================================================
--  04_ml_anemia_risk.sql   |  Capa Gold / DWH  |  Amazon Redshift Serverless
--
--  Columnas ADITIVAS del modelo complementario de "riesgo de tamizaje"
--  (src/ml/train_anemia_risk_model.py) — predice es_anemia SIN usar
--  hemoglobina/hbc_corregida como feature (a diferencia del modelo clínico
--  de pred_anemia.prediccion, que sí las usa y por eso es más un clasificador
--  automatizado del resultado ya medido que una predicción genuina).
--
--  Nullable: no rompe filas existentes ni el loader anterior. Ejecutar UNA
--  VEZ contra Redshift, después de 03_ml_normalized.sql. Redshift no soporta
--  "ADD COLUMN IF NOT EXISTS" — si ya se ejecutó, omitir.
-- ============================================================================

ALTER TABLE pred_anemia ADD COLUMN riesgo_tamizaje_prob NUMERIC(6,4);
ALTER TABLE pred_anemia ADD COLUMN riesgo_tamizaje_pred BOOLEAN;

COMMENT ON COLUMN pred_anemia.riesgo_tamizaje_prob IS
  'Probabilidad de es_anemia=True del modelo RandomForestClassifier binario complementario (SIN hemoglobina/hbc_corregida). Ver src/ml/train_anemia_risk_model.py. NULL hasta que el equipo entrene el modelo por primera vez.';
COMMENT ON COLUMN pred_anemia.riesgo_tamizaje_pred IS
  'Predicción binaria del modelo de riesgo de tamizaje (umbral 0.5). NULL hasta que el equipo entrene el modelo por primera vez.';
