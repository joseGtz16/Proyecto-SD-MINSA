# Presentación de MINSA · 13 de diciembre de 2026

## Demostración en tres minutos

1. Abre [el informe local](MINSA.html) en el navegador. Funciona sin Internet. Explica que se procesaron dos fuentes de periodos distintos. SIEN-HIS contiene atenciones y un mismo paciente podría aparecer varias veces. DIGEMID cuenta registros de establecimientos por ámbito sanitario.
2. En [Airflow](https://184.193.80.162) entra en **minsa_continuidad_dag → Grid**. Muestra las dos corridas exitosas. En **Graph** las dos tareas son independientes y se ejecutan de una en una para reducir la memoria usada en EC2. En **Logs** busca «registros conciliados». El acceso está restringido a la IP autorizada. El servidor usa un certificado autofirmado.
3. Si quieres repetirlo en directo, usa **Trigger DAG** únicamente en `minsa_continuidad_dag`. No tiene calendario. Lee los Parquet validados de S3, actualiza el resumen en Redshift en una transacción por fuente y publica los JSON agregados en S3. Una nueva ejecución puede generar gasto en Redshift. Para evitarlo, muestra las dos ejecuciones existentes.
4. Explica el resultado de la prueba de repetición. Las dos corridas dejaron 18 grupos únicos. La segunda ejecución mantuvo los totales y no duplicó filas.

## Evidencia y límites

| Fuente | Bronze en S3 | Silver en Batch | Gold en Redshift |
| --- | --- | --- | --- |
| SIEN-HIS | CSV de hemoglobina de 2025, entre otros archivos | 13 de 13 controles | 210 954 atenciones, cuatro departamentos y dos grupos de edad |
| DIGEMID | Enero y febrero de 2024, diez Excel por mes | Enero de 2024, 4 de 4 controles | 2 969 registros en diez ámbitos sanitarios |

Los trabajos Batch se ejecutaron por separado. El DAG de presentación comienza en Silver. El informe usa enero para DIGEMID. Febrero se recuperó posteriormente como prueba de reanudación. No mezcles ambos periodos ni presentes estas cifras como prevalencia nacional. El informe no contiene registros individuales.

Los Excel se validan antes de subirlos. El estado de DIGEMID avanza solo si se descargan todos los enlaces seleccionados del mes. Un HTTP 429 interrumpe el lote. Evita reintentos inmediatos y respeta el tiempo de espera de la fuente. Las siguientes corridas pueden reutilizar archivos ya descargados.

## RENIPRESS recuperado desde el CSV oficial

El corte del 30 de noviembre de 2026 se importó desde el archivo local tras el fallo de la API. Silver validó 36 388 establecimientos únicos. De ellos, 23 189 tenían ambas coordenadas válidas. Se conservaron 20 nombres vacíos. La Lambda reutiliza el corte manual mientras figure en el estado de S3. Su resultado esperado es `skipped` con motivo `manual`.

La carga de Gold de SIEN-HIS se ejecutó por separado. Se vincularon 210 954 atenciones a 1 383 establecimientos, de los cuales 1 342 tenían ambas coordenadas. El padrón es posterior a las atenciones de 2025. No describe necesariamente la situación histórica. Los indicadores del informe de continuidad se calculan sin depender de este enriquecimiento.

Para verificar el corte local usa `python scripts/import_renipress.py`. La publicación se hace con `--publish` y requiere el perfil AWS autorizado. El script espera un único CSV de nombre RENIPRESS_DD-MM-AAAA.csv. Silver usa el corte completo más reciente según el nombre del archivo en S3.

La corrida antigua de Bronze permanece pausada. Para presentar usa el DAG de continuidad. El entrenamiento y las predicciones quedan fuera de esta demostración.

```sql
SELECT COUNT(*) AS establecimientos,
       COUNT(CASE WHEN latitud IS NOT NULL AND longitud IS NOT NULL THEN 1 END) AS geolocalizados
FROM dim_establecimiento;

SELECT COUNT(*) AS atenciones, COUNT(e.id_establecimiento) AS vinculadas
FROM hecho_atencion_anemia h
LEFT JOIN dim_establecimiento e ON h.id_establecimiento = e.id_establecimiento;
```

## Verificación técnica

En Redshift, con un acceso autorizado, ejecuta estas consultas sin modificar datos.

```sql
SELECT fuente, periodo, COUNT(*) AS grupos, SUM(registros) AS total
FROM minsa_resumen_fuentes
GROUP BY fuente, periodo
ORDER BY fuente;

SELECT fuente, periodo, zona, grupo, COUNT(*) AS repeticiones
FROM minsa_resumen_fuentes
GROUP BY fuente, periodo, zona, grupo
HAVING COUNT(*) > 1;
```

La segunda consulta debe devolver cero filas. Los resultados agregados están en `gold/resumen/sien_his.json` y `gold/resumen/digemid.json`. Para regenerar el informe ejecuta `python scripts/informe_minsa.py` con el perfil AWS configurado. El exportador comprueba que cada versión de Silver corresponde a su resumen.

Al terminar, revisa [cómo retirar el entorno](AWS_ENV.md). Pausar los DAG no detiene los cargos de infraestructura.
