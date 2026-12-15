# App Streamlit local — MINSA Plataforma de Datos

La app consulta Gold en Redshift o PostgreSQL. En la nube privada se inicia con
`docker compose -f compose.private-cloud.yaml --profile bi up -d streamlit`.
Para desarrollo usa Python 3.11 y un entorno propio. Great Expectations 0.18.22
y Streamlit 1.68 requieren versiones incompatibles de Altair.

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
| **Predicciones ML** | Riesgo de anemia por atención, riesgo de desabastecimiento para el mes pronosticado y anomalías de Isolation Forest. Lee `pred_anemia`, `pred_cobertura` y `pred_anomalias`. Incluye CSV y PDF. |
| **Simulador de escenarios** | Aplica una heurística al último mes de stock y al histórico de atenciones severas. Cambiar los parámetros requiere activar de nuevo la simulación. |
| **Stock de medicamentos** | Los indicadores, categorías y totales de alertas usan todos los registros filtrados. El detalle muestra hasta 20 000 filas empezando por las coberturas más bajas. |
| **Pipeline distribuido** | Consulta la API REST, permite iniciar corridas y muestra el panel WebSocket. |

El filtro global de período aplica a las tres predicciones y al informe. El filtro
departamental de anemia solo afecta a su pestaña. Los niveles de riesgo usan
percentiles de la corrida y pueden incluir empates. El umbral de tamizaje se estima
por separado. Consulta [la guía de ML](../../docs/MACHINE_LEARNING.md).

## Obtener la API key de Gemini (gratis)

1. Ir a **[aistudio.google.com](https://aistudio.google.com)**.
2. Crear cuenta o iniciar sesión con Google.
3. Clic en **"Get API key"** (menú izquierdo).
4. **"Create API key"** y copiar la clave.
5. Pegarla en el `.env` local de la raíz del proyecto:
   ```
   GEMINI_API_KEY=tu_key_aqui
   ```

La aplicación llama a `gemini-2.5-flash` al solicitar el análisis del simulador o
el informe narrado. Ambos envían resúmenes a Gemini. El PDF básico funciona sin clave.

## Variables de entorno usadas

| Variable | Default | Uso |
|---|---|---|
| `RDS_HOST` / `RDS_PORT` / `RDS_DB` / `RDS_USER` / `RDS_PASSWORD` | `5439`, `minsa_dw`, `minsa_admin` | Conexión Redshift Serverless |
| `GEMINI_API_KEY` | — | Recomendaciones IA del simulador |
| `DIGEMID_UMBRAL_MESES` | `2` | Umbral del semáforo/alertas |
| `RDS_SSLMODE` | `require` | Usar `disable` en PostgreSQL local sin TLS |
| `MINSA_API_URL` | `http://localhost` | API accesible desde Streamlit |
| `MINSA_WS_DEMO_URL` | `<MINSA_API_URL>/ws-demo/` | Panel accesible desde el navegador |

> Nota: la primera consulta tras un rato inactivo puede tardar unos segundos
> mientras Redshift Serverless se reanuda — es el comportamiento esperado.
