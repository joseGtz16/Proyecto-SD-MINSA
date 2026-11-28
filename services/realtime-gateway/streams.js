// streams.js — Programación reactiva (ReactiveX / RxJS) sobre el flujo de eventos AMQP.
//
// Un pipeline con 16 pasos y particiones en paralelo produce ráfagas de eventos. Enviar
// cada uno por WebSocket a cada cliente satura la red y la UI. Con operadores Rx:
//   - groupBy(capa)  + bufferTime(ms)  agrupa ráfagas por capa en lotes (backpressure)
//   - scan                              mantiene métricas acumuladas (conteo por tipo)
//   - sampleTime                        emite las métricas como máximo cada N ms
//   - filter(alert.*)                   canal prioritario: las alertas NO se agrupan
'use strict';

const { Subject, merge } = require('rxjs');
const { bufferTime, filter, groupBy, map, mergeMap, sampleTime, scan, share } = require('rxjs/operators');

function layerOf(type) {
  return String(type || '').split('.')[0] || 'otros';
}

function buildStreams({ batchMs = 300, statsMs = 2000 } = {}) {
  const events$ = new Subject();
  const shared$ = events$.pipe(share());

  const alerts$ = shared$.pipe(
    filter((e) => layerOf(e.type) === 'alert'),
    map((e) => ({ kind: 'alert', event: e })),
  );

  const batches$ = shared$.pipe(
    filter((e) => layerOf(e.type) !== 'alert'),
    groupBy((e) => layerOf(e.type)),
    mergeMap((group$) => group$.pipe(
      bufferTime(batchMs),
      filter((batch) => batch.length > 0),
      map((batch) => ({ kind: 'batch', layer: group$.key, events: batch })),
    )),
  );

  const stats$ = shared$.pipe(
    scan((acc, e) => {
      acc.total += 1;
      acc.porTipo[e.type] = (acc.porTipo[e.type] || 0) + 1;
      acc.porCapa[layerOf(e.type)] = (acc.porCapa[layerOf(e.type)] || 0) + 1;
      acc.ultimo = e.occurred_at;
      return acc;
    }, { total: 0, porTipo: {}, porCapa: {}, ultimo: null }),
    sampleTime(statsMs),
    map((s) => ({ kind: 'stats', stats: { ...s, porTipo: { ...s.porTipo }, porCapa: { ...s.porCapa } } })),
  );

  return { input: events$, output$: merge(alerts$, batches$, stats$) };
}

// Filtro de suscripción por cliente: run_id y prefijos de tipo ("silver.", "tx.2pc.", ...)
function matches(sub, event) {
  if (!sub) return true;
  if (sub.run_id && event.run_id && event.run_id !== sub.run_id) return false;
  if (Array.isArray(sub.types) && sub.types.length > 0) {
    return sub.types.some((p) => String(event.type).startsWith(p));
  }
  return true;
}

module.exports = { buildStreams, matches, layerOf };
