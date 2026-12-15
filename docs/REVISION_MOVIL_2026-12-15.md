# Revisión de la app y el pipeline · 15 de diciembre de 2026

## Producción antes de desplegar los cambios

Lecturas de la API indicada en `mobile/eas.json`. No se invocó la ruta de correo.

| Consulta | Resultado |
|---|---|
| Períodos | Primer intento HTTP 503 en 30,42 s. Después, HTTP 200 con 30 períodos entre 202401 y 202606. |
| Alertas | 2 777 establecimientos, 8 287 alertas y 1 447 anomalías. La respuesta contiene 150 establecimientos. |
| Simulación de Puno, reducción del 30 % | HTTP 503 en 30,28 s. Segundo intento HTTP 200 en 0,44 s con 481 establecimientos evaluados y 76 críticos. Gemini sin configurar. |
| Predicciones | Las tres consultas devolvieron 300 registros cada una, versión 20261215. |

La API devuelve la unión de períodos de las tres tablas. Esa respuesta no
demuestra que Bronze haya descargado todos los meses de DIGEMID. Tampoco permite
atribuir el 503 a un componente específico sin consultar los registros de AWS.

Los primeros 300 registros tenían coordenadas en 297 casos de anemia, 12 de
DIGEMID y 23 de anomalías. En DIGEMID 283 códigos comenzaban por cero y en
anomalías, 277. Ninguno de esos códigos obtuvo coordenadas. La corrección local
normaliza los ceros como Gold. Los códigos alfanuméricos sin correspondencia y
los centros sin coordenadas en RENIPRESS pueden seguir sin aparecer.

## Pruebas locales

Se usó PostgreSQL 17 temporal con el DDL traducido del proyecto, un centro,
100 medicamentos y dos meses. Dos recargas consecutivas dejaron 200 hechos.
Una excepción después del borrado revirtió la transacción. El código de predicción
00007 se vinculó con el centro 7 y recuperó sus coordenadas. Se creó una copia
con pg_dump en formato personalizado y se restauró con pg_restore en una segunda
base vacía. Se verificaron los 200 hechos después de restaurar.

| Operación local | Mediana | P95 |
|---|---:|---:|
| Simulación | 2,39 ms | 2,91 ms |
| Alertas | 6,28 ms | 7,50 ms |
| Predicciones DIGEMID | 1,84 ms | 2,31 ms |

Se midieron 25 llamadas por operación con conexión reutilizada, sin tráfico
al gateway ni Gemini. Estas cifras solo describen el conjunto sintético.

## Auditoría

- H02. Cuatro GET públicos y correo autenticado. Límites de solicitudes en Terraform.
  Para habilitar JWT en el teléfono sigue [la configuración](GITHUB_ACTIONS_CONFIG.md).
- H07. Dimensiones compartidas estables y reposición de hechos con DELETE transaccional.
  En Airflow cada loader tiene su propia transacción. En PostgreSQL privado los hechos
  se sustituyen dentro de 2PC y las dimensiones se actualizan bajo bloqueo.
- H09. La verificación Gold requiere éxito de los loaders y falla ante tablas vacías.
- H10. Silver rechaza expectativas desconocidas, suites vacías y umbrales inválidos.
- H12. Controles ZIP, huellas SHA-256 en nuevas subidas, registro de archivos por mes,
  rechazo de cargas parciales y parada ante 429. Los meses anteriores sin manifiesto
  mantienen la compatibilidad con el listado histórico. Se comprueban los archivos
  publicados en la página, sin certificar que el proveedor haya publicado todas las regiones.
- H13. El código ya seleccionaba un solo corte por nombre de archivo antes de deduplicar.
  El orden depende del formato de fecha YYYYMMDD y el sufijo de hora.

## Pendiente en los servicios reales

Falta validar el despliegue, Gemini, el mapa del APK firmado, la entrega SES y
la recuperación de respaldos reales. Revisar en Airflow la corrida
`manual_minsa_20261213_01` antes de cambiar su estado. Reconciliar Bronze, Silver,
Gold y Redshift con acceso autorizado. Revisar permisos del administrador y el
presupuesto en la cuenta. No se configuró una tarea periódica de calentamiento.
