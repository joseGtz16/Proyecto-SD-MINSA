// realtime-gateway — Web de tiempo real (WebSockets) para la nube privada.
//
//   RabbitMQ (exchange minsa.events, topic)  --AMQP-->  este gateway (Node.js)
//        cola exclusiva por instancia, binding "#" (pub/sub: cada réplica recibe todo)
//   este gateway  --WebSocket (ws://.../ws)-->  navegador / app móvil Expo / Streamlit
//
// Heterogeneidad: los productores son Python; este servicio es Node.js. Solo comparten
// el contrato JSON del sobre de eventos (contracts/events/envelope.schema.json).
'use strict';

const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const amqp = require('amqplib');
const { WebSocketServer } = require('ws');
const { buildStreams, matches } = require('./streams');

const PORT = Number(process.env.PORT || 8090);
const AMQP_URL = process.env.AMQP_URL || 'amqp://minsa:minsa@rabbitmq:5672/%2F';
const CONSUL = process.env.CONSUL_HTTP_ADDR || '';
const INSTANCE = process.env.INSTANCE_ID || os.hostname();
const SERVICE_ID = `realtime-gateway-${INSTANCE}`;
const AUTH_ENABLED = ['1', 'true', 'yes'].includes(String(process.env.AUTH_ENABLED || 'false').toLowerCase());

const stats = { conexiones: 0, eventos: 0, mensajesEnviados: 0, amqpConectado: false };

function log(message, extra = {}) {
  console.log(JSON.stringify({
    timestamp: new Date().toISOString(), level: 'INFO', source: 'realtime-gateway',
    instance: INSTANCE, message, ...extra,
  }));
}

// ── Seguridad opcional (OIDC/JWT, mismo emisor que el api-service) ────────────
let verifyToken = async () => ({ sub: 'anonymous' });
if (AUTH_ENABLED) {
  const issuer = process.env.OIDC_ISSUER;
  const internal = process.env.OIDC_INTERNAL_ISSUER || issuer;
  verifyToken = async (token) => {
    const { createRemoteJWKSet, jwtVerify } = await import('jose');
    const jwks = createRemoteJWKSet(new URL(`${internal}/protocol/openid-connect/certs`));
    const { payload } = await jwtVerify(token, jwks, { issuer });
    return payload;
  };
}

// ── HTTP: health, stats y página de demostración ──────────────────────────────
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname === '/health') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({ status: 'ok', service: 'realtime-gateway', instance: INSTANCE }));
  }
  if (url.pathname === '/stats' || url.pathname === '/ws-demo/stats') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({ instance: INSTANCE, ...stats }));
  }
  if (url.pathname === '/config' || url.pathname === '/ws-demo/config') {   // solo datos públicos
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({ auth: AUTH_ENABLED, issuer: process.env.OIDC_ISSUER || null,
                                    client_id: process.env.OIDC_CLIENT_ID || 'minsa-api' }));
  }
  if (url.pathname === '/' || url.pathname === '/ws-demo' || url.pathname === '/ws-demo/') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    return fs.createReadStream(path.join(__dirname, 'public', 'index.html')).pipe(res);
  }
  res.writeHead(404);
  return res.end();
});

// ── WebSocket ─────────────────────────────────────────────────────────────────
const wss = new WebSocketServer({ server, path: '/ws' });

wss.on('connection', async (ws, req) => {
  const url = new URL(req.url, 'http://localhost');
  try {
    ws.user = await verifyToken(url.searchParams.get('token'));
  } catch (err) {
    ws.close(4401, 'token inválido');
    return;
  }
  ws.isAlive = true;
  ws.sub = {
    run_id: url.searchParams.get('run_id') || null,
    types: (url.searchParams.get('types') || '').split(',').filter(Boolean),
  };
  stats.conexiones = wss.clients.size;
  ws.on('pong', () => { ws.isAlive = true; });
  ws.on('message', (raw) => {               // {"action":"subscribe","run_id":"...","types":["silver."]}
    try {
      const msg = JSON.parse(raw);
      if (msg.action === 'subscribe') {
        ws.sub = { run_id: msg.run_id || null, types: Array.isArray(msg.types) ? msg.types : [] };
        ws.send(JSON.stringify({ kind: 'subscribed', sub: ws.sub }));
      }
    } catch (_) { /* ignora mensajes no JSON */ }
  });
  ws.on('close', () => { stats.conexiones = wss.clients.size; });
  ws.send(JSON.stringify({ kind: 'hello', instance: INSTANCE, sub: ws.sub }));
});

// Heartbeat: detecta clientes caídos (conexiones medio abiertas) y libera recursos.
const heartbeat = setInterval(() => {
  wss.clients.forEach((ws) => {
    if (!ws.isAlive) return ws.terminate();
    ws.isAlive = false;
    return ws.ping();
  });
}, 30000);

function broadcast(message) {
  wss.clients.forEach((ws) => {
    if (ws.readyState !== 1) return;
    let out = message;
    if (message.kind === 'batch') {
      const events = message.events.filter((e) => matches(ws.sub, e));
      if (events.length === 0) return;
      out = { ...message, events };
    } else if (message.kind === 'alert' && !matches(ws.sub, message.event)) {
      return;
    }
    ws.send(JSON.stringify(out));
    stats.mensajesEnviados += 1;
  });
}

// ── Pipeline reactivo AMQP -> RxJS -> WebSocket ───────────────────────────────
const { input, output$ } = buildStreams({ batchMs: 300, statsMs: 2000 });
output$.subscribe(broadcast);

async function connectAmqp(attempt = 1) {
  try {
    const conn = await amqp.connect(AMQP_URL, { clientProperties: { connection_name: SERVICE_ID } });
    conn.on('close', () => {
      stats.amqpConectado = false;
      log('Conexión AMQP cerrada; reconectando');
      setTimeout(() => connectAmqp(), 2000);
    });
    conn.on('error', (err) => log('Error AMQP', { error: err.message }));
    const ch = await conn.createChannel();
    await ch.assertExchange('minsa.events', 'topic', { durable: true });
    await ch.assertExchange('minsa.commands', 'topic', { durable: true });
    const { queue } = await ch.assertQueue('', { exclusive: true, autoDelete: true });
    await ch.bindQueue(queue, 'minsa.events', '#');
    // Copia de los comandos (solo observación): una cola exclusiva extra recibe su propia
    // copia del mensaje y NO compite con los workers (semántica de exchange topic).
    await ch.bindQueue(queue, 'minsa.commands', '*.request.*');
    await ch.bindQueue(queue, 'minsa.commands', 'silver.partition.*');
    await ch.prefetch(200);
    await ch.consume(queue, (msg) => {
      if (!msg) return;
      try {
        input.next(JSON.parse(msg.content.toString('utf8')));
        stats.eventos += 1;
      } catch (err) {
        log('Evento no JSON descartado', { error: err.message });
      }
      ch.ack(msg);
    });
    stats.amqpConectado = true;
    log('Suscrito a minsa.events (#)', { queue });
  } catch (err) {
    log('RabbitMQ no disponible; reintentando', { intento: attempt, error: err.message });
    setTimeout(() => connectAmqp(attempt + 1), 2000);
  }
}

// ── Servicio de nombres: registro en Consul ───────────────────────────────────
function localIp() {
  for (const ifaces of Object.values(os.networkInterfaces())) {
    for (const i of ifaces || []) {
      if (i.family === 'IPv4' && !i.internal) return i.address;
    }
  }
  return '127.0.0.1';
}

async function consul(method, pathName, body) {
  if (!CONSUL) return false;
  const base = CONSUL.startsWith('http') ? CONSUL : `http://${CONSUL}`;
  try {
    const res = await fetch(`${base}${pathName}`,
      { method, body: body ? JSON.stringify(body) : undefined });
    return res.ok;
  } catch {
    return false;
  }
}

// Anti-entropía: el PUT es idempotente y se reafirma cada CONSUL_REREGISTER_S. Un registro
// único se pierde si Consul aún no estaba listo (k8s arranca todo a la vez) o si se reinicia.
const REREGISTER_MS = Number(process.env.CONSUL_REREGISTER_S || 30) * 1000;
let registered = null;
let registerTimer = null;
let stopping = false;

async function register() {
  if (!CONSUL || stopping) return;
  const address = localIp();
  const ok = await consul('PUT', '/v1/agent/service/register', {
    Name: 'realtime-gateway', ID: SERVICE_ID, Address: address, Port: PORT,
    Tags: ['protocol:websocket', 'rxjs', 'runtime:nodejs', 'gateway:/ws'],
    Meta: { instance: INSTANCE, path: '/ws' },
    Check: { HTTP: `http://${address}:${PORT}/health`, Interval: '10s', Timeout: '3s',
             DeregisterCriticalServiceAfter: '1m' },
  });
  if (ok !== registered) {
    log(ok ? 'Registrado en Consul' : 'Consul no disponible; reintentando', { address, port: PORT });
    registered = ok;
  }
  if (!stopping) registerTimer = setTimeout(register, ok ? REREGISTER_MS : 3000);
}

function shutdown() {
  log('Deteniendo gateway');
  stopping = true;
  clearTimeout(registerTimer);
  clearInterval(heartbeat);
  consul('PUT', `/v1/agent/service/deregister/${SERVICE_ID}`).finally(() => process.exit(0));
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

server.listen(PORT, () => {
  log('Gateway WebSocket escuchando', { port: PORT, auth: AUTH_ENABLED });
  connectAmqp();
  register();
});
