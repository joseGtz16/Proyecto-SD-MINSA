"""gold-loader — capa Gold de la nube privada con TRANSACCIONES DISTRIBUIDAS.

Cada carga Gold (src/03_gold/load_*.py, sin cambios de lógica) se ejecuta en 3 fases:

  1. extract()            lee Silver de SeaweedFS/S3                  (sin transacción)
  2. stage_dimensions()   upsert de dimensiones COMPARTIDAS       (lock distribuido Redis)
  3. stage_facts()        hechos en el DWH  +  registro del paso,  (2PC: DWH + catálogo)
                          gold_loads y eventos/comandos en el outbox del catálogo

El lock reemplaza la ejecución secuencial forzada del DAG original
(dags/minsa_gold_dag.py): ahora la exclusión mutua la garantiza Redis aunque haya
N réplicas del gold-loader. gold.star hace TRUNCATE de dimensiones, por eso retiene
el lock durante toda su carga; los demás lo liberan tras sus dimensiones.

La 2PC hace que "hechos cargados" y "paso marcado como completado + evento
gold.loaded publicado" sean atómicos entre dos servidores PostgreSQL distintos.
Con DW_DIALECT=redshift (nube pública) no hay 2PC: se cae a commits locales
(estilo Saga), igual que el pipeline original.
"""
from __future__ import annotations

import importlib
import os
import threading
import time
from typing import Optional

import psycopg2

from minsa_dist.db import connect_catalog, repo_root
from minsa_dist.ddl import redshift_to_postgres
from minsa_dist.events import Event
from minsa_dist.fencing import assert_fence
from minsa_dist.leases import current_step
from minsa_dist.locks import DistributedLock, redis_client
from minsa_dist.logs import jlog
from minsa_dist.messaging import EXCHANGE_COMMANDS, Consumer, PermanentError, Publisher, QueueSpec
from minsa_dist.outbox import enqueue
from minsa_dist.pipeline import complete_step, complete_step_in_tx, execute_step, name_of
from minsa_dist.service import Service, add_src_paths, amqp_url
from minsa_dist.two_phase import TwoPhaseCoordinator, recover

add_src_paths()

LOADERS = {
    "star": "load_to_rds",
    "dci": "load_dci",
    "digemid": "load_digemid",
    "digemid_detalle": "load_digemid_detalle",
    "ml_results": "load_ml_results",
}
DIALECT = os.getenv("DW_DIALECT", "postgres").lower()
UMBRAL_MESES = float(os.getenv("DIGEMID_UMBRAL_MESES", "2"))
DDL_FILES = ["01_dimensiones.sql", "02_hechos.sql", "03_ml_normalized.sql",
             "04_ml_anemia_risk.sql", "05_pred_cobertura_medicamento.sql", "06_dw_fencing.sql"]
DIM_RESOURCE = "dw:dimensions"       # nombre del lock distribuido Y de la fila de cercado en dw_fencing

svc = Service("gold-loader", tags=["layer:gold", "worker", "protocol:amqp", "tx:2pc", "lock:redis"],
              port=int(os.getenv("HEALTH_PORT", "8080")))
svc.stats.update({"cargas": 0, "commits_2pc": 0, "aborts_2pc": 0, "recuperadas": 0})
events_pub = Publisher(amqp_url(), "gold-loader-tx")


def dw_params() -> dict:
    from gold_common import get_db_config        # mismas credenciales que los loaders
    return get_db_config()


def connect_dw():
    conn = psycopg2.connect(**dw_params())
    conn.autocommit = False
    return conn


def apply_dw_schema() -> None:
    """Crea el modelo estrella traduciendo el DDL de Redshift (una sola fuente de verdad)."""
    if DIALECT != "postgres":
        return
    conn = connect_dw()
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(515151)")
            try:
                for name in DDL_FILES:
                    sql = (repo_root() / "sql" / "ddl" / name).read_text(encoding="utf-8")
                    cur.execute(redshift_to_postgres(sql))
                jlog("Esquema del DWH aplicado (DDL Redshift traducido a PostgreSQL)",
                     source=svc.name, archivos=DDL_FILES)
            finally:
                cur.execute("SELECT pg_advisory_unlock(515151)")
    finally:
        conn.close()


def publish_tx(step: str, run_id: Optional[str]):
    """Eventos tx.2pc.<fase> para la línea de tiempo en tiempo real (informativos)."""
    def on_phase(phase: str, info: dict) -> None:
        try:
            events_pub.publish_event(Event(
                type=f"tx.2pc.{phase}",
                payload={"gid": info["gid"], "phase": phase, "decision": info.get("decision"),
                         "participants": info.get("participants", []), "step": step},
                source=svc.worker, run_id=run_id, correlation_id=run_id))
        except Exception as exc:  # noqa: BLE001 — la traza no debe romper la transacción
            jlog("No se pudo publicar evento 2PC", source=svc.name, level="WARNING", error=str(exc))
    return on_phase


def stock_alerts(dw_cur) -> list:
    """EESS con cobertura crítica en el último periodo cargado, por departamento."""
    dw_cur.execute("""
        SELECT h.departamento, COUNT(DISTINCT h.id_establecimiento), MAX(t.fecha)
        FROM hecho_stock_medicamento h JOIN dim_tiempo t ON t.id_tiempo = h.id_tiempo
        WHERE h.meses_cobertura < %s
          AND t.fecha = (SELECT MAX(t2.fecha) FROM hecho_stock_medicamento h2
                         JOIN dim_tiempo t2 ON t2.id_tiempo = h2.id_tiempo)
        GROUP BY h.departamento ORDER BY 2 DESC
    """, (UMBRAL_MESES,))
    return [{"departamento": d, "eess_criticos": int(n), "periodo": f.strftime("%Y%m")}
            for d, n, f in dw_cur.fetchall()]


def load(event: Event) -> None:
    step, run_id = event.payload["step"], event.run_id
    name = name_of(step)
    module = importlib.import_module(LOADERS[name])
    t0 = time.time()
    data = module.extract()

    # ── Fase de dimensiones bajo exclusión mutua distribuida ──
    lock = DistributedLock(redis_client(), DIM_RESOURCE, ttl_ms=30000, owner=svc.worker)
    lock.acquire(timeout_s=1800)
    released = False
    try:
        dconn = connect_dw()
        try:
            with dconn.cursor() as cur:
                # CERCADO: el recurso rechaza al titular obsoleto. Si otro titular MÁS RECIENTE ya escribió, esto
                # lanza StaleLockError y se revierte todo, aunque este proceso siga vivo creyéndose dueño del lock.
                assert_fence(cur, DIM_RESOURCE, lock.fencing_token)
                lock.check()
                module.stage_dimensions(cur, data)
                lock.check()                 # si el lock se perdió durante la fase, no se confirma
            dconn.commit()
        except Exception:
            dconn.rollback()
            raise
        finally:
            dconn.close()
        # En PostgreSQL los hechos se cargan sin el lock (los protege la propiedad del paso dentro de la 2PC).
        # En Redshift no hay 2PC: se conserva el lock hasta terminar (los loaders corren en secuencia, como en el DAG).
        if name != "star" and DIALECT == "postgres":
            lock.release()
            released = True

        if DIALECT != "postgres":
            # Nube pública (Redshift): sin PREPARE TRANSACTION -> transacción local + completado en el catálogo (Saga).
            # Garantía distinta a la de PostgreSQL: NO es atómico con el catálogo. Si el completado falla tras el
            # commit, repetir la carga es seguro (recarga idempotente de la misma corrida).
            fconn = connect_dw()
            try:
                with fconn.cursor() as cur:
                    assert_fence(cur, DIM_RESOURCE, lock.fencing_token)
                    lock.check()
                    rows = module.stage_facts(cur, data)
                    lock.check()
                fconn.commit()
            except Exception:
                fconn.rollback()
                raise
            finally:
                fconn.close()
            complete_step(run_id, step, svc.worker, svc.name, {"rows": rows, "mode": "saga"})
            return

        # ── Fase de hechos: transacción distribuida 2PC (DWH + catálogo) ──
        fail_point = event.payload.get("fail_point")
        if fail_point and not redis_client().set(f"failpoint:{run_id}", svc.worker, nx=True, ex=86400):
            fail_point = None                       # el fallo simulado ocurre una sola vez por corrida
        dw = connect_dw()
        try:
            cat_conn = connect_catalog()
        except Exception:
            dw.close()                               # antes se filtraba la conexión al DWH si el catálogo no respondía
            raise
        participants = {"dw": dw, "catalog": cat_conn}
        coord = TwoPhaseCoordinator(participants, connect_catalog, svc.worker,
                                    on_phase=publish_tx(step, run_id), fail_point=fail_point)

        def work(cursors, gid):
            ctx = current_step()
            if ctx is not None:
                ctx.check()                          # si el paso se perdió, no se gasta la carga
            rows = module.stage_facts(cursors["dw"], data)
            alerts = stock_alerts(cursors["dw"]) if name == "digemid_detalle" else []
            cat = cursors["catalog"]                 # al final: el lock de la corrida dura poco
            cat.execute("INSERT INTO gold_loads (run_id, loader, rows, gid) VALUES (%s, %s, %s, %s) "
                        "ON CONFLICT (run_id, loader) DO UPDATE SET rows = EXCLUDED.rows, "
                        "gid = EXCLUDED.gid, loaded_at = now()", (run_id, name, rows, gid))
            for a in alerts:
                enqueue(cat, event.child("alert.stock.critical", a, svc.worker))
            complete_step_in_tx(cat, run_id, step, svc.worker, svc.name,
                                {"rows": rows, "gid": gid, "lock_fencing_token": lock.fencing_token,
                                 "alerts": len(alerts), "duration_s": round(time.time() - t0, 1)})
            return rows

        try:
            rows = coord.execute(f"{run_id[:8]}:{name}", work)
            svc.stats["commits_2pc"] += 1
        except Exception:
            svc.stats["aborts_2pc"] += 1
            raise
        finally:
            for c in participants.values():
                c.close()
        svc.stats["cargas"] += 1
        jlog("Carga Gold confirmada (2PC)", source=svc.name, run_id=run_id, step=step, filas=rows)
    finally:
        if not released:
            lock.release()


def handle(event: Event):
    name = name_of(event.payload["step"])
    if name not in LOADERS:
        raise PermanentError(f"Loader Gold desconocido: {name}")
    return execute_step(event, svc.worker, svc.name, lambda: load(event), complete=False)


def recovery_loop(stop: threading.Event) -> None:
    """Resuelve periódicamente transacciones 2PC in-doubt (coordinadores caídos)."""
    while not stop.wait(15):
        try:
            resolved = recover({"dw": connect_dw, "catalog": connect_catalog}, connect_catalog,
                               svc.worker, on_phase=publish_tx("recovery", None))
            svc.stats["recuperadas"] += len(resolved)
        except Exception as exc:  # noqa: BLE001
            jlog("Fallo en recuperación 2PC", source=svc.name, level="WARNING", error=str(exc))


if __name__ == "__main__":
    svc.start()
    stop = threading.Event()
    if DIALECT == "postgres":
        # ANTES del DDL: si este proceso cayó con transacciones preparadas, sus locks
        # bloquearían el DDL y solo la recuperación puede liberarlos.
        threading.Thread(target=recovery_loop, args=(stop,), name="2pc-recovery", daemon=True).start()
    apply_dw_schema()
    consumer = Consumer(amqp_url(), svc.name, prefetch=1)
    consumer.add(QueueSpec("q.gold", [(EXCHANGE_COMMANDS, "gold.request.*")],
                           retry_delay_ms=10000, max_retries=2), handle)
    svc.on_stop(stop.set)
    svc.on_stop(consumer.stop)
    consumer.run()
