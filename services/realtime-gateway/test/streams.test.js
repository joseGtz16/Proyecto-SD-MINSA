'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { buildStreams, matches, layerOf } = require('../streams');

const ev = (type, extra = {}) => ({ type, run_id: 'r1', occurred_at: new Date().toISOString(), payload: {}, ...extra });

test('las ráfagas se agrupan por capa en lotes (groupBy + bufferTime)', async () => {
  const { input, output$ } = buildStreams({ batchMs: 50, statsMs: 10000 });
  const out = [];
  const sub = output$.subscribe((m) => out.push(m));
  for (let i = 0; i < 5; i += 1) input.next(ev('silver.progress.digemid_detalle'));
  input.next(ev('gold.completed.star'));
  await new Promise((r) => setTimeout(r, 120));
  sub.unsubscribe();
  const batches = out.filter((m) => m.kind === 'batch');
  assert.strictEqual(batches.length, 2);
  assert.deepStrictEqual(batches.map((b) => [b.layer, b.events.length]).sort(), [['gold', 1], ['silver', 5]]);
});

test('las alertas no se agrupan: pasan de inmediato', () => {
  const { input, output$ } = buildStreams({ batchMs: 10000, statsMs: 10000 });
  const out = [];
  const sub = output$.subscribe((m) => out.push(m));
  input.next(ev('alert.stock.critical', { payload: { departamento: 'PUNO' } }));
  sub.unsubscribe();
  assert.strictEqual(out.length, 1);
  assert.strictEqual(out[0].kind, 'alert');
});

test('métricas acumuladas con scan + sampleTime', async () => {
  const { input, output$ } = buildStreams({ batchMs: 10000, statsMs: 40 });
  let last = null;
  const sub = output$.subscribe((m) => { if (m.kind === 'stats') last = m.stats; });
  input.next(ev('bronze.completed.sien_his'));
  input.next(ev('bronze.completed.renipress'));
  input.next(ev('tx.2pc.prepared'));
  await new Promise((r) => setTimeout(r, 90));
  sub.unsubscribe();
  assert.strictEqual(last.total, 3);
  assert.deepStrictEqual(last.porCapa, { bronze: 2, tx: 1 });
});

test('filtro de suscripción por run_id y prefijo de tipo', () => {
  assert.ok(matches({ run_id: 'r1', types: [] }, ev('silver.completed.his')));
  assert.ok(!matches({ run_id: 'otro', types: [] }, ev('silver.completed.his')));
  assert.ok(matches({ types: ['tx.2pc.'] }, ev('tx.2pc.decision')));
  assert.ok(!matches({ types: ['tx.2pc.'] }, ev('gold.started.star')));
  assert.strictEqual(layerOf('pipeline.run.completed'), 'pipeline');
});
