# 🤖 Estrategia de Machine Learning — MINSA

La capa de ML corre con **scikit-learn** sobre contenedores efímeros en **AWS Batch (Fargate)**, lee de la capa Silver en S3 y deja sus predicciones en Redshift, de donde las consumen Streamlit, Power BI y la app móvil.

---

## Vigencia de los resultados

Las métricas numéricas de esta guía corresponden a corridas anteriores.
Para actualizar el entorno, vuelve a entrenar los modelos con Silver, revisa
sus métricas de prueba, ejecuta las tres inferencias y carga Gold antes de
actualizar Streamlit. El modelo de riesgo de anemia requiere reentrenamiento
por el cambio de variables. La inferencia detecta artefactos incompatibles.

Los modelos nuevos guardan su umbral junto al estimador. Isolation Forest incluye
también sus codificadores. Los JSON de métricas se conservan para auditoría y
compatibilidad. Streamlit usa las banderas calculadas antes del redondeo en Gold.

## Prevención de Fuga de Datos (Target Leakage)

Los modelos están diseñados estrictamente para evitar la fuga de datos. Responden preguntas de negocio reales y se evalúan contra un baseline explícito, que es la forma correcta de medir si un modelo aporta valor.

### 1. Anemia: se predice un diagnóstico a futuro, no una fórmula matemática

El diagnóstico de anemia (`dx_anemia`) se calcula a partir de la hemoglobina corregida por altitud aplicando los puntos de corte de la OMS — ver [`silver_his.py`](../src/02_silver/silver_his.py). Si el modelo recibiera la `hemoglobina` y la `altitud_msnm` como features para predecir la anemia, estaría simplemente memorizando la fórmula matemática.

Por ello, el modelo predictivo de riesgo **prohíbe** el uso de la hemoglobina. Utiliza únicamente variables disponibles **antes** de realizarle la prueba de sangre al niño. De este modo, la predicción es útil para priorizar el tamizaje.

### 2. DIGEMID: se predice a futuro (t+1), no una división del mismo mes

En los datos de DIGEMID, los `meses_cobertura` se definen exactamente como `stock_total / cpa`. Si el modelo predeciera los meses de cobertura del periodo actual utilizando el stock y el CPA actuales, estaría aprendiendo a realizar una división exacta.

Para aportar valor real, el modelo está planteado como un problema de clasificación hacia el futuro: **¿caerá el medicamento en desabastecimiento el próximo mes?** Se utilizan features exclusivamente de meses pasados o actuales, con un split estrictamente temporal.

---

## 1. Riesgo de Anemia (tamizaje) — el modelo predictivo principal

**Script:** [`train_anemia_risk_model.py`](../src/ml/train_anemia_risk_model.py) · **Inferencia:** [`infer_anemia.py`](../src/ml/infer_anemia.py) · **Tabla:** `pred_anemia`

### Pregunta de negocio
*Con recursos limitados, ¿a qué niños tamizamos y suplementamos primero?*

### Diseño
- **Tipo:** clasificación binaria + calibración de probabilidad.
- **Herramienta:** `HistGradientBoostingClassifier` envuelto en `CalibratedClassifierCV` (isotónica).
- **Features:** `edad_meses`, `altitud_msnm`, `mes`, `sexo`, `categoria`, `distrito` y programas sociales (`tiene_juntos`, `tiene_sis`, `tiene_qaliwarma`, `tuvo_cred`).
- **Target:** `es_anemia`.
- **`hemoglobina` y `hbc_corregida` están PROHIBIDAS** — hay un `assert` en el script que lo impide. Todo lo que usa está disponible **antes** de pinchar al niño, que es lo que hace útil la predicción.

Se excluyen `recibio_hierro` y `recibio_consejeria` porque pueden documentarse después
del diagnóstico. Cada partición de calibración ajusta su propio TargetEncoder.
La separación de anemia es aleatoria y estratificada por atención. La evaluación
no acredita generalización temporal ni independencia por paciente.

### Umbral de decisión
El modelo está calibrado y la prevalencia de anemia es ~14%, así que casi ninguna probabilidad supera 0.5. El umbral se **elige en un split de validación** para alcanzar un recall objetivo (80% por defecto, `ANEMIA_RECALL_OBJETIVO`), se persiste en `models/anemia_risk/latest_metrics.json` y queda incluido en el modelo.

### Resultados (medidos)

| Métrica | Valor | Qué significa |
|---|---|---|
| ROC AUC | **0.73** | Discrimina bien entre niño con y sin anemia |
| Recall (umbral ajustado) | **0.80** | De cada 10 niños con anemia, marca 8 |
| Precisión en ese punto | 0.21 | El costo: se tamiza ~5 para encontrar 1 |
| **Lift @ decil superior** | **2.84×** | **Tamizando el 10% de mayor riesgo se encuentran 2.8 veces más casos que al azar** |

**El lift es la cifra que justifica presupuesto**. Traduce el modelo a una decisión operativa: con el mismo número de pruebas, se detecta casi el triple de casos.

### Salida
`pred_anemia.prediccion` ∈ {`Alto riesgo`, `Riesgo medio`, `Bajo riesgo`} y `pred_anemia.probabilidad` = P(anemia) **calibrada** (el "Nivel de Certeza" del dashboard es una probabilidad real).

---

## 2. Severidad de Anemia — entrenado, pero NO se sirve

**Script:** [`train_anemia_model.py`](../src/ml/train_anemia_model.py)

Se mantiene y se entrena porque **sus métricas son la evidencia de por qué no se usa**. Sin `hemoglobina`, y por tanto sin fuga:

| Métrica | Modelo | Baseline (Dummy) |
|---|---|---|
| Balanced accuracy | 0.384 | 0.251 |
| **Recall de "Anemia Severa"** | **0.08** | — |

Hay **123 casos severos en 210.954 atenciones (0.058%)**. No hay señal suficiente que aprender. Las dos ramas posibles son malas:

- **Con** hemoglobina → no es un modelo, es una calculadora (fórmula OMS).
- **Sin** hemoglobina → detecta el 8% de los severos.

Servir cualquiera de las dos como "predicción" sería erróneo. Por eso el dashboard muestra el modelo de **riesgo**.

**Auditoría de fuga concurrente:** `recibio_hierro` y `recibio_consejeria` se registran en la misma atención, así que podrían ser *consecuencia* del diagnóstico. El script corre una ablación (`--ablacion`): quitarlas cambia la balanced accuracy en **−0.0003**. Esta prueba de severidad no establece la disponibilidad previa de esas variables.

---

## 3. Riesgo de Desabastecimiento DIGEMID (t+1)

**Script:** [`train_digemid_model.py`](../src/ml/train_digemid_model.py) · **Inferencia:** [`infer_digemid.py`](../src/ml/infer_digemid.py) · **Tabla:** `pred_cobertura`

### Pregunta de negocio
*¿Qué medicamentos van a caer en desabastecimiento el mes que viene, para reponer antes?*

### Enfoque y Diseño
El pronóstico del número exacto de cobertura no le gana a un baseline de persistencia ingenua ("copia el mes anterior"). El stock es tan estable mes a mes que adivinar el número exacto no aporta nada. 

**La pregunta está planteada como clasificación.** A un gestor no le importa si son 1,3 o 1,7 meses. Le importa: *¿este medicamento va a quebrar?* Reformulado como clasificación, el modelo tiene un gran valor:

- **Target:** `(meses_cobertura[t+1] < 2)` — ¿será crítico el mes que viene?
- **Features:** solo de t o anterior (lags, deltas, medias móviles, estacionalidad).
- **Herramienta:** `HistGradientBoostingClassifier` calibrado (la probabilidad que ve el usuario es una probabilidad real).

### El punto ciego de la persistencia — donde está el valor

La persistencia ingenua acierta en *accuracy* solo porque repite el estado actual ("el que está mal seguirá mal"). Pero es **ciega a los que están bien hoy y caerán mañana** — que son justo las alertas valiosas (aviso temprano):

| Métrica | Valor |
|---|---|
| ROC AUC | **0.93** |
| Recall (captura de quiebres) | **87%** |
| Precisión | 68% (2 de cada 3 alertas son reales) |
| **Aviso temprano** (OK hoy → crítico mañana) | **41%** |
| Aviso temprano de la persistencia ingenua | **0%** (por definición) |

De 2.064 medicamentos que pasan de OK a crítico en el test, la persistencia avisa de **cero**; el modelo avisa de **~840**. Esa es la cifra que se defiende.

### Decisiones honestas
1. **Split temporal** con meses disjuntos para ajuste, validación y prueba. Se necesitan al menos tres meses con objetivo y ambas clases en cada partición. Si el corte solicitado impide separarlas por fecha, se elige un corte automático.
2. **Se aborta si el AUC < 0.65** (sin discriminación).
3. El **umbral de decisión se elige en validación** para recall alto (0.85 → umbral ~0.25) y se persiste; lo consume la inferencia. 
4. Los **huecos de mes** se respetan: faltan dic-2024 y dic-2025; un par (t, t+1) solo cuenta si son meses consecutivos de verdad.

### Qué se muestra
`pred_cobertura.riesgo_pred` = P(desabastecimiento el mes que viene). `meses_cobertura_pred` es la **cobertura actual** (contexto), para acompañar el riesgo predicho a futuro.

### Panel Temporal de Datos
Para soportar el aviso temprano, se construye un panel temporal completo. El parseo de los archivos Excel —que es el cuello de botella computacional— se paraleliza con un `Pool` de procesos utilizando todos los periodos históricos de la capa Bronze.

---

## 4. Detección de Anomalías de Stock (Isolation Forest)

**Script:** [`train_anomaly_model.py`](../src/ml/train_anomaly_model.py) · **Tabla:** `pred_anomalias`

Es un modelo exploratorio no supervisado sin fuga de datos.

### Umbral derivado de los datos
El umbral de anomalía se **deriva de los datos**: es el percentil 99 de la distribución de scores del propio entrenamiento, se persiste en `models/rcf/latest_metrics.json` y se incorpora en el estimador. El dashboard consulta la bandera `es_anomalia`. Existe una sola fuente de verdad para el umbral.

### Evaluación
Para validar el modelo, se **inyectan anomalías sintéticas** (registros con stock/consumo multiplicados por 0×, 50× y 200×) y se mide cuántas detecta. Se reporta el `recall_sintetico` para medir su efectividad real.

---

## Orquestación

| DAG | Qué hace |
|---|---|
| `minsa_ml_train_dag` | 4 jobs de Batch/Fargate: `anemia`, `anemia_risk`, `digemid`, `rcf`. Envía las métricas por SES. |
| `minsa_ml_infer_dag` | Verifica que existan los modelos, corre las 3 inferencias y carga a Redshift con `load_ml_results.py`. |

`anemia_risk` está habilitado en `ml_config.MODELS`. La inferencia depende de su correcta ejecución, porque de su `latest_metrics.json` sale el umbral de decisión.

## Ejemplo histórico de interpretación

Si en una presentación te preguntan *"¿por qué tu modelo de anemia solo tiene 73% de AUC?"*, la respuesta es:

> Porque el modelo predice **antes** de tener la información de la prueba de hemoglobina, que es cuando la predicción sirve para decidir algo. Si incluyéramos la hemoglobina, sería un modelo 99% falso al calcular directamente el resultado con la fórmula. Nuestro modelo de prevención le gana al azar por un factor de 2.8 en el decil de mayor riesgo: con el mismo presupuesto de pruebas, encontramos casi el triple de niños con anemia.
