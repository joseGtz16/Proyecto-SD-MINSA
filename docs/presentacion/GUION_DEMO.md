# Guion de exposición (10 min) · SD-MINSA

| Min | Diapositiva | Quién (ajustar) |
|---|---|---|
| 0:00 | 1 Portada | |
| 0:30 | 2 Contexto | |
| 1:15 | 3 Arquitectura Medallion | |
| 2:15 | 4 Por qué nube privada y nube pública | |
| 4:00 | 5 DevSecOps | |
| 5:15 | 6 Desarrollo por fases | |
| 6:30 | 7 Demostración | |
| 9:00 | 8 Cierre | |

## Diapositiva 1 · Portada (0:30)

Buenas. Somos el grupo de la sección 3. Presentamos una plataforma que automatiza el ciclo completo de los datos públicos sobre anemia y desnutrición infantil: descarga, limpieza, almacenamiento, predicción y publicación. La construimos en dos entornos, una nube pública y una nube privada, y explicaremos por qué.

## Diapositiva 2 · Contexto (0:45)

La anemia y la desnutrición crónica infantil afectan sobre todo a ciertas regiones. Los datos existen, pero están repartidos en cuatro fuentes abiertas con formatos distintos. Nuestro objetivo es automatizar todo el recorrido y dejar resultados que se puedan consultar desde un dashboard, una app móvil, Power BI y APIs.

## Diapositiva 3 · Arquitectura Medallion (1:00)

El dato avanza por capas. En Bronze, cuatro Lambdas descargan SIEN-HIS, RENIPRESS, CIE-10 y DIGEMID y guardan los archivos tal como llegan en S3. En Silver, AWS Batch limpia y valida con Great Expectations y escribe Parquet. En Gold cargamos un modelo estrella en Redshift Serverless. Después, scikit-learn entrena, predice y devuelve los resultados a Redshift. Airflow, en una EC2, dirige el orden. Separar en capas permite reprocesar una sin volver a descargar todo.

## Diapositiva 4 · Por qué nube privada y nube pública (1:45)

Tenemos el proyecto en dos nubes a propósito, porque responden preguntas distintas.

La nube pública, AWS, responde cómo poner el sistema a funcionar sin administrar casi ningún servidor. Lambda, Fargate y Redshift Serverless cobran por uso y AWS se encarga de la infraestructura. Ahí están los datos que ven el dashboard y la app.

La nube privada, con contenedores en nuestra propia máquina, responde cómo funciona por dentro un sistema distribuido. Los servicios gestionados de AWS ocultan la mensajería, el descubrimiento de servicios o la recuperación de una transacción. Aquí los montamos nosotros y se pueden ver: RabbitMQ, Consul, commit en dos fases, cola de mensajes fallidos y réplicas. Además, probar no genera factura de nube.

Lo que las une es que el código de dominio es el mismo. Solo cambia la configuración: S3 por SeaweedFS y Redshift por PostgreSQL. Eso es transparencia de acceso y de ubicación.

También coordinan distinto. En AWS, Airflow orquesta: dice qué se ejecuta y cuándo. En la privada hay coreografía: cada servicio reacciona a los eventos del anterior.

Un límite: hoy cada nube trabaja con sus propios datos. Tenemos un script para sincronizarlas, pero no lo ejecutamos contra AWS para no generar costos.

## Diapositiva 5 · DevSecOps (1:15)

El despliegue a AWS no usa llaves guardadas en GitHub. El trabajo asume un rol temporal por OIDC, válido una hora y limitado a este repositorio, y envía la orden a la EC2 con Systems Manager, sin SSH. Antes corre la misma validación que usamos en local. Terraform define la infraestructura y Dependabot propone las actualizaciones.

## Diapositiva 6 · Desarrollo por fases (1:15)

Trabajamos por fases, y cada una es una entrega que se puede demostrar. El proyecto empezó en el curso de Inteligencia de Negocios con el pipeline en AWS: Bronze descarga las fuentes, Silver limpia y valida, Gold organiza el modelo estrella y Machine Learning predice. En Sistemas Distribuidos lo ampliamos. La fase nueva es la nube privada: microservicios coordinados por eventos, commit en dos fases, descubrimiento de servicios, WebSocket y Kubernetes. Además reforzamos las capas anteriores y el despliegue, publicamos el dashboard con contraseña y endurecimos la API que usa la app móvil.

## Diapositiva 7 · Demostración (2:30)

Primero la nube pública. En Airflow se ven las corridas reales: continuidad, Silver, Gold y Machine Learning terminaron bien.

Ahora la nube privada. Lanzamos una corrida en la que el coordinador de la transacción se cae a propósito después de decidir. Miren las etapas avanzar en tiempo real por WebSocket. La transacción queda en duda, el proceso de recuperación la encuentra y la confirma. No se pierde ni se duplica nada.

Por último, el consumo. El dashboard de Streamlit, publicado con contraseña, muestra los datos de Redshift: 357 063 atenciones. La app móvil consulta la misma información a través de la API.

Una nota de honestidad: la primera versión del modelo mostraba 99.4 % de exactitud por una fuga de datos. La corregimos y el ROC AUC real es 0.73.

## Diapositiva 8 · Cierre (1:00)

Logramos un flujo completo en AWS y el mismo código de dominio funcionando en una nube privada, donde se ven los mecanismos distribuidos. Los límites: el modelo es modesto, DIGEMID cubre solo de enero a junio de 2024 en AWS, las dos nubes no se sincronizaron y faltan tareas de seguridad y operación. Gracias, quedamos atentos a sus preguntas.

## Pasos de la demo (2:30)

| Tiempo | Qué se muestra |
|---|---|
| 0:00 | Airflow: lista de DAG y vista Grid de `minsa_continuidad_dag` |
| 0:30 | `http://localhost/ws-demo/`, y en Git Bash `./scripts/demo_private_cloud.sh 2pc after_decision` (menos de 1 min) |
| 1:40 | Dashboard de Streamlit |
| 2:10 | App móvil |

## Antes de grabar

- Docker encendido, `./scripts/demo_private_cloud.sh up` y la página `ws-demo` abierta antes de lanzar el comando.
- Iniciar sesión en Airflow y en el dashboard antes de grabar, para no mostrar contraseñas.
- Abrir la app un par de minutos antes: la primera consulta puede fallar por tiempo.
- No mostrar el `.env`. No pulsar Trigger DAG en Airflow (genera gasto).

## Preguntas probables

**¿Por qué no usaron solo AWS?**
Porque AWS oculta los mecanismos que el curso estudia. En la privada los implementamos y podemos provocar fallos.

**¿Por qué no solo nube privada?**
Tendríamos que mantener servidores, respaldos y disponibilidad nosotros. En AWS eso lo hace el proveedor y pagamos por uso.

**¿Entonces es una nube híbrida?**
El diseño lo permite porque ambas hablan la API de S3 y hay un script de sincronización, pero no lo ejecutamos contra AWS.

**¿Cuándo convendría la privada en la vida real?**
Si los datos fueran sensibles y no pudieran salir de la institución, o si ya se tuviera la infraestructura. Los nuestros son públicos.

**¿Orquestación o coreografía?**
Orquestación: Airflow dirige cada paso y es fácil de seguir. Coreografía: los servicios reaccionan a eventos; hay menos acoplamiento, pero cuesta más ver el flujo.

**¿Qué pasa si cae un componente?**
En AWS, reintentos de Airflow. En la privada, reintentos, cola de mensajes fallidos y recuperación de la transacción en dos fases.

**¿Cómo manejan los secretos?**
OIDC con credenciales temporales, sin llaves en GitHub. El dashboard tiene contraseña y un usuario de Redshift de solo lectura.

**¿Por qué el AUC es 0.73?**
La versión anterior daba 99.4 % por fuga de datos. Preferimos reportar la métrica real.
