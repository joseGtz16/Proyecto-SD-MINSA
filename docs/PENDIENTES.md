# MINSA · Pruebas y ejecuciones pendientes

Última revisión del 13 de diciembre de 2026. Las casillas corresponden al último estado comprobado. No hace falta ejecutar el pipeline completo para la presentación.

## Acceso y demostración

- [Airflow](https://184.193.80.162) · Usuario `admin`. Consulta `AIRFLOW_ADMIN_PASSWORD` en el archivo local `.env` de la raíz. No pegues la contraseña en el repositorio ni la proyectes en pantalla.
- El acceso está restringido a la IP autorizada. Si cambia la red, revisa `SSH_ALLOWED_CIDR`. El certificado es autofirmado. Comprueba la huella SHA-256 antes de introducir credenciales.

  `4C:7C:DE:E2:42:9B:7C:B6:89:81:53:18:26:25:4B:AF:32:E6:B2:49:91:33:24:40:FD:F6:80:1B:AD:17:04:49`

- [x] Verificar la huella HTTPS y el estado saludable del programador.
- [ ] Ensayar el inicio de sesión desde la red de la exposición. Abrir **minsa_continuidad_dag → Grid** y mostrar las dos ejecuciones exitosas. Ante problemas de conectividad, abrir [el informe local](MINSA.html).
- [x] Conciliar 210 954 atenciones de SIEN-HIS y 2 969 registros de DIGEMID de enero de 2024 en Gold. La segunda ejecución dejó 18 grupos sin duplicados.
- [x] Importar el padrón manual RENIPRESS del 30 de noviembre de 2026. Silver validó 36 388 establecimientos. Gold vinculó las 210 954 atenciones de 2025 a 1 383 establecimientos, 1 342 con ambas coordenadas.
- [ ] Si se requiere una ejecución en vivo, usar **Trigger DAG** solo en `minsa_continuidad_dag`. Verificar ambas tareas en verde y repetir las consultas del [guion](PRESENTACION_MINSA.md). Este DAG lee Silver y publica agregados. No descarga fuentes ni entrena modelos.

## Pipeline completo · seguir este orden

### 1. Antes de ejecutar

- [ ] Desde la raíz, ejecutar `aws sts get-caller-identity` y `python scripts/aws_deploy.py check`. Confirmar cuenta y región `us-east-1`. Revisar AWS Budgets antes de nuevas cargas.
- [ ] Registrar fechas, versiones y cantidades de los Parquet actuales. Conservar una copia recuperable antes de sobrescribir resultados usados en la presentación.
- [ ] Revisar en Airflow la corrida antigua de `minsa_bronze_dag`. Quedó pausada con reintentos pendientes. Revisar los logs y cerrar la corrida fallida antes de iniciar otra. No marcar como exitosas las tareas que fallaron.

### 2. Bronze · completar histórico

- [x] CIE10 y SIEN-HIS descargados. RENIPRESS en modo manual devuelve `skipped` con motivo `manual` cuando encuentra el corte en S3.
- [x] DIGEMID recuperó enero y febrero de 2024, diez Excel por mes.
- [ ] Completar más meses consecutivos con `minsa-bronze-digemid`, una invocación por lote. Revisar `bronze/_state/digemid.json` y los archivos de cada mes. Ante HTTP 429 detener los intentos y respetar `Retry-After`. No incluir meses incompletos.
- [ ] Verificar los CSV de talla y peso en las carpetas `Pt/` de SIEN-HIS para los dos grupos de edad y las regiones de interés. Revisar si hubo resultados parciales en los informes de auditoría.

### 3. Silver · AWS Batch

- [ ] Ejecutar `minsa_silver_dag` una vez preservada la muestra. El sensor solo comprueba que haya objetos de SIEN-HIS. Revisar por separado los demás insumos.
- [ ] Comprobar las cinco tareas y sus controles de calidad en CloudWatch, grupo `/minsa/silver`. Confirmar en especial las salidas pendientes.

| Tarea | Objeto en S3 | Comprobación |
|---|---|---|
| `silver_dci` | `silver/sien_his/evaluaciones_dci.parquet` | Filas válidas y cobertura por edad y región |
| `silver_digemid` | `silver/digemid/disponibilidad_eess.parquet` | Confirmar el periodo seleccionado. La presentación conserva enero |
| `silver_digemid_detalle` | `silver/digemid/stock_medicamentos.parquet` | Usar `DIGEMID_PERIODOS=all` y contar periodos útiles por serie |

### 4. Gold · Redshift

- [ ] Revisar los cinco Parquet antes de lanzar `minsa_gold_dag`. Su sensor solo espera el archivo de anemia. **La recarga puede truncar hechos y dimensiones compartidas.** Confirmar una copia recuperable y evitar cargas simultáneas.
- [ ] Comprobar individualmente `load_to_rds`, `load_dci`, `load_digemid` y `load_digemid_detalle`. El control final se ejecuta incluso si hay fallos previos.
- [ ] Conciliar estos recuentos con las filas válidas de Silver y documentar diferencias. Comprobar que no haya claves huérfanas con las consultas del guion.

```sql
SELECT 'anemia' AS fuente, COUNT(*) AS filas FROM hecho_atencion_anemia
UNION ALL SELECT 'dci', COUNT(*) FROM hecho_evaluacion_dci
UNION ALL SELECT 'disponibilidad', COUNT(*) FROM hecho_disponibilidad_medicamentos
UNION ALL SELECT 'stock', COUNT(*) FROM hecho_stock_medicamento;
```

### 5. Entrenamiento e inferencia

- [ ] **Bloqueo actual**. Solo se verificaron dos meses de DIGEMID. El [entrenador](../src/ml/train_digemid_model.py) exige al menos tres periodos útiles después de preparar el panel. Comprobar además que entrenamiento, validación y prueba tengan filas suficientes.
- [ ] Ejecutar `minsa_ml_train_dag`. Validar métricas y artefactos recientes en `models/` para `anemia`, `anemia_risk`, `digemid` y `rcf`.
- [ ] Ejecutar `minsa_ml_infer_dag`. Verificar `load_predictions`, los archivos de `gold/ml/predictions/` y las tablas `pred_anemia`, `pred_cobertura` y `pred_anomalias`. Revisar las columnas de riesgo de tamizaje en `pred_anemia`.

### 6. Aplicación móvil y cierre

- [ ] Validar autenticación y permisos antes de exponer resultados reales. Probar con datos de prueba `GET /periodos`, `GET /alertas` y `GET /predicciones/{modelo}` para `anemia`, `digemid` y `anomalias`. Comparar periodos y cantidades con Redshift. Un HTTP 200 con datos vacíos no valida la inferencia.
- [ ] En `mobile/`, revisar `EXPO_PUBLIC_API_URL`, instalar dependencias y ejecutar `npm run typecheck` y `npm start`. Probar las pantallas, filtros, errores y estados vacíos según [la guía móvil](APP_MOVIL.md).
- [ ] Guardar evidencias sin credenciales ni registros individuales. Si cambió Silver, repetir el DAG de continuidad y ejecutar `python scripts/informe_minsa.py` para actualizar el informe.
- [ ] Revisar [el retiro de recursos](AWS_ENV.md) con el titular de la cuenta. El presupuesto mensual de USD 20 no impone un tope. La acción a USD 15 solo contempla EC2. NAT y almacenamiento pueden seguir facturando.
