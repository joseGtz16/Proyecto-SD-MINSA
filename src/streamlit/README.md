# App Streamlit local — MINSA Plataforma de Datos

Dashboard local que se conecta a **Redshift Serverless real** usando las
variables del `.env` del proyecto (`RDS_HOST`, `RDS_PORT=5439`, `RDS_DB`,
`RDS_USER`, `RDS_PASSWORD`). No se despliega en ningún servidor.

## Instalación y ejecución

```bash
# 1) Dependencias (aisladas del requirements.txt del Docker de Airflow)
pip install -r src/streamlit/requirements.txt

# 2) Verifica el .env de la raíz (RDS_* + GEMINI_API_KEY)

# 3) Ejecutar desde la raíz del repo
streamlit run src/streamlit/app.py
```

Se abre en `http://localhost:8501`.

## Estrategia de caché (obligatoria)

- **Todos** los queries pasan por `lib/redshift.py::query_df`, decorada con
  `@st.cache_data(ttl=3600)` (1 hora). No existe ningún query sin caché.
- El botón **"Actualizar datos"** del sidebar ejecuta
  `st.cache_data.clear()` + `st.rerun()` para forzar recarga manual.
- Resultado: Redshift Serverless no recibe llamadas constantes y permanece
  **pausado** la mayor parte del tiempo (los datos son cargas batch periódicas).

## Páginas

| Página | Contenido |
|---|---|
| **Dashboard principal** | KPIs de anemia por región (% por severidad), mapa de calor por departamento (plotly), top 10 EESSs con anemia severa, evolución temporal si hay varios períodos. |
| **Predicciones ML** | Tabla `resultados_ml` filtrable por modelo y región; distribución de predicciones de anemia; meses de cobertura por departamento con semáforo (🔴 < 2 · 🟡 2–4 · 🟢 > 4); anomalías RCF con su `anomaly_score`. |
| **Simulador de escenarios** | Sliders de reducción de stock (0–100%) e incremento de anemia severa (0–200%) por departamento. Heurística local documentada (`lib/simulador.py`, sin SageMaker). Botón **"Analizar con IA"** → recomendación de Gemini en panel tipo chat. |
| **Stock de medicamentos** | `hecho_stock_medicamento` con filtros (departamento, medicamento, período), cobertura promedio por categoría, alertas bajo el umbral. |

## Obtener la API key de Gemini (gratis)

1. Ir a **[aistudio.google.com](https://aistudio.google.com)**.
2. Crear cuenta o iniciar sesión con Google.
3. Clic en **"Get API key"** (menú izquierdo).
4. **"Create API key"** y copiar la clave.
5. Pegarla en el `.env` local de la raíz del proyecto:
   ```
   GEMINI_API_KEY=tu_key_aqui
   ```

Se usa el modelo **`gemini-1.5-flash`** (el más económico). Su tier gratuito
es generoso — **15 requests/minuto y 1 millón de tokens/día** — más que
suficiente para uso universitario local. Además, la app **solo** llama a
Gemini cuando pulsas "Analizar con IA" en el simulador, nunca automáticamente.

## Variables de entorno usadas

| Variable | Default | Uso |
|---|---|---|
| `RDS_HOST` / `RDS_PORT` / `RDS_DB` / `RDS_USER` / `RDS_PASSWORD` | `5439`, `minsa_dw`, `minsa_admin` | Conexión Redshift Serverless |
| `GEMINI_API_KEY` | — | Recomendaciones IA del simulador |
| `DIGEMID_UMBRAL_MESES` | `2` | Umbral del semáforo/alertas |
| `ANOMALY_SCORE_THRESHOLD` | `3.0` | Umbral de anomalías RCF |

> Nota: la primera consulta tras un rato inactivo puede tardar unos segundos
> mientras Redshift Serverless se reanuda — es el comportamiento esperado.
