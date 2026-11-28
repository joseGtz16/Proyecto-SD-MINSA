"""minsa_dist — plomería distribuida compartida por los microservicios de la nube privada.

Módulos:
  events      Sobre de mensajes (estilo CloudEvents) + validación con JSON Schema.
  messaging   Middleware orientado a mensajes (RabbitMQ/AMQP): publish, work queues,
              reintentos con TTL, dead-letter y RPC.
  discovery   Servicio de nombres (Consul): registro, resolución y búsqueda por tags.
  storage     Almacenamiento de objetos con API S3 (Amazon S3 o SeaweedFS, transparente).
  db          Conexiones al DWH y a la BD catálogo.
  pipeline    Grafo de dependencias y estado de las corridas en el catálogo (saga coreografiada).
  outbox      Transactional Outbox + relay hacia RabbitMQ.
  locks       Exclusión mutua distribuida con Redis.
  two_phase   Coordinador de commit en dos fases (2PC) sobre PostgreSQL.
  ddl         Traductor de DDL Redshift -> PostgreSQL.
  xmlcodec    dict <-> XML y validación contra XSD.
  auth        Validación de JWT de un proveedor OIDC (Keycloak u Okta).
  logs        Logging estructurado JSON.
  service     Esqueleto común de un servicio: health HTTP, registro en Consul, outbox, señales.
"""
