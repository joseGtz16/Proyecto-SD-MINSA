"""Commit en dos fases (2PC) sobre PostgreSQL con la API TPC de psycopg2 (DB-API XA).

Participantes: dos servidores PostgreSQL independientes (DWH y catálogo). El
coordinador es el gold-loader. Protocolo:

  0. BEGIN distribuido   tpc_begin(xid) en cada participante (mismo gtrid, distinto bqual)
  1. Trabajo             cada participante ejecuta su parte de la transacción
  2. Fase 1 (votación)   PREPARE TRANSACTION en cada participante. Un "sí" es una
                         promesa durable: el participante podrá confirmar aunque caiga.
  3. Decisión            el coordinador escribe COMMIT en su log durable (tx_decisions)
                         ANTES de la fase 2. Este es el punto de no retorno.
  4. Fase 2              COMMIT PREPARED en cada participante.

Fallos:
  - Un participante vota "no" (falla el PREPARE) -> ROLLBACK en todos (atomicidad).
  - El coordinador cae tras preparar y antes de decidir -> transacciones "in-doubt"
    que BLOQUEAN las filas (la debilidad clásica de 2PC). recover() aplica
    "presunción de aborto": sin decisión registrada -> ROLLBACK PREPARED.
  - El coordinador cae tras decidir y antes de la fase 2 -> recover() lee la decisión
    y hace COMMIT PREPARED en todos (durabilidad de la decisión).

Requisito: max_prepared_transactions > 0 en cada servidor PostgreSQL.
Redshift NO soporta PREPARE TRANSACTION: en la nube pública se usa Saga + outbox.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, TypeVar

from .logs import jlog


FORMAT_ID = 4242
GID_PREFIX = "minsa"
T = TypeVar("T")
PhaseCallback = Callable[[str, dict], None]


class CoordinatorPreempted(RuntimeError):
    """La recuperación registró 'abort' antes que el coordinador registrara 'commit'."""


class FailPoint(str):
    AFTER_PREPARE = "after_prepare"
    AFTER_DECISION = "after_decision"


def new_gid(label: str) -> str:
    return f"{GID_PREFIX}:{label}:{uuid.uuid4().hex[:12]}"


def _crash(point: str, gid: str, source: str) -> None:
    jlog("FALLO SIMULADO del coordinador 2PC (kill -9)", source=source, level="ERROR",
         fail_point=point, gid=gid)
    os._exit(137)


class TwoPhaseCoordinator:
    def __init__(self, participants: Dict[str, Any],
                 decision_conn_factory: Callable[[], Any],
                 coordinator_id: str, on_phase: Optional[PhaseCallback] = None,
                 fail_point: Optional[str] = None):
        self.participants = participants
        self.decision_conn_factory = decision_conn_factory
        self.coordinator_id = coordinator_id
        self.on_phase = on_phase or (lambda phase, info: None)
        self.fail_point = fail_point

    def _record(self, gid: str, decision: str) -> str:
        """Registra la decisión y devuelve la que quedó ESCRITA (gana quien inserta primero).

        Si la recuperación ya registró 'abort' (coordinador pausado más de min_age_s),
        el INSERT no hace nada y la decisión válida es la de la recuperación.
        """
        conn = self.decision_conn_factory()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("INSERT INTO tx_decisions (gid, decision, participants, coordinator) "
                            "VALUES (%s, %s, %s, %s) ON CONFLICT (gid) DO NOTHING",
                            (gid, decision, list(self.participants), self.coordinator_id))
                cur.execute("SELECT decision FROM tx_decisions WHERE gid = %s", (gid,))
                row = cur.fetchone()
            return row[0] if row else decision
        finally:
            conn.close()

    def _completed(self, gid: str) -> None:
        """Marca la decisión como completada. Es informativo: un fallo aquí NO debe convertir en error una
        transacción que ya está confirmada en todos los participantes (la recuperación lo completa)."""
        try:
            conn = self.decision_conn_factory()
            try:
                conn.autocommit = True
                with conn.cursor() as cur:
                    cur.execute("UPDATE tx_decisions SET completed_at = now() WHERE gid = %s", (gid,))
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 -- la transaccion ya esta confirmada; solo se registra el aviso
            jlog("2PC: no se pudo marcar la decisión como completada (la transacción SÍ está confirmada)",
                 source=self.coordinator_id, level="WARNING", gid=gid, error=str(exc))

    def _rollback_all(self, gid: str, names: Optional[List[str]] = None) -> None:
        """ROLLBACK en cada participante POR SEPARADO: que uno falle (conexión caída) no debe dejar a los demás
        con la transacción abierta ni enmascarar el error original. Después se registra 'abort' (mejor esfuerzo)."""
        for name in (names if names is not None else list(self.participants)):
            conn = self.participants[name]
            try:
                conn.tpc_rollback()
            except Exception as exc:  # noqa: BLE001 -- la recuperación resolverá lo que quede preparado
                jlog("2PC: fallo al revertir un participante; la recuperación lo resolverá",
                     source=self.coordinator_id, level="WARNING", gid=gid, participante=name, error=str(exc))
        try:
            self._record(gid, "abort")
        except Exception as exc:  # noqa: BLE001 -- sin decisión registrada rige la presunción de aborto
            jlog("2PC: no se pudo registrar 'abort' (rige la presunción de aborto)",
                 source=self.coordinator_id, level="WARNING", gid=gid, error=str(exc))

    def execute(self, label: str, work: Callable[[Dict[str, Any], str], T]) -> T:
        """Ejecuta work(cursores_por_participante, gid) de forma atómica en todos los participantes."""
        gid = new_gid(label)
        names = list(self.participants)
        info = {"gid": gid, "participants": names}
        iniciados: List[str] = []
        try:
            for name, conn in self.participants.items():
                conn.tpc_begin(conn.xid(FORMAT_ID, gid, name))
                iniciados.append(name)
        except Exception:
            # Si falla el BEGIN del segundo participante, el primero queda con la transacción abierta.
            self._rollback_all(gid, iniciados)
            raise
        self.on_phase("begin", info)
        jlog("2PC begin", source=self.coordinator_id, gid=gid, participantes=names)

        try:
            cursors = {name: conn.cursor() for name, conn in self.participants.items()}
            result = work(cursors, gid)
        except Exception:
            self._rollback_all(gid)
            self.on_phase("aborted", {**info, "decision": "abort"})
            raise

        # ── Fase 1: votación (PREPARE TRANSACTION) ──
        try:
            for name, conn in self.participants.items():
                conn.tpc_prepare()
                jlog("2PC voto SI (PREPARED)", source=self.coordinator_id, gid=gid, participante=name)
        except Exception as exc:
            jlog("2PC voto NO -> abortando en todos", source=self.coordinator_id, level="ERROR",
                 gid=gid, error=str(exc))
            self._rollback_all(gid)
            self.on_phase("aborted", {**info, "decision": "abort"})
            raise
        self.on_phase("prepared", info)
        if self.fail_point == FailPoint.AFTER_PREPARE:
            _crash(self.fail_point, gid, self.coordinator_id)

        # ── Decisión durable (punto de no retorno) ──
        if self._record(gid, "commit") != "commit":
            # La recuperación nos dio por muertos y ya decidió abortar: hay que acatarlo,
            # o un participante podría quedar confirmado y el otro revertido.
            jlog("2PC: la recuperación ya decidió abort; el coordinador cede", source=self.coordinator_id,
                 level="WARNING", gid=gid)
            for conn in self.participants.values():
                try:
                    conn.tpc_rollback()
                except Exception:  # noqa: BLE001 -- la recuperación pudo haberla revertido ya
                    pass
            self.on_phase("aborted", {**info, "decision": "abort"})
            raise CoordinatorPreempted(f"{gid}: decisión 'abort' registrada por la recuperación")
        self.on_phase("decision", {**info, "decision": "commit"})
        if self.fail_point == FailPoint.AFTER_DECISION:
            _crash(self.fail_point, gid, self.coordinator_id)

        # ── Fase 2: COMMIT PREPARED ──
        # Si el commit del primer participante tiene éxito y el del segundo falla, la decisión 'commit' ya es
        # durable: la recuperación (cada ~15 s) completará lo que falte. Es el diseño esperado de 2PC.
        for name, conn in self.participants.items():
            conn.tpc_commit()
            jlog("2PC COMMIT PREPARED", source=self.coordinator_id, gid=gid, participante=name)
        self._completed(gid)
        self.on_phase("committed", {**info, "decision": "commit"})
        return result


RECOVERY_ADVISORY_KEY = 616161       # una sola réplica recupera a la vez (evita que dos se pisen sobre la misma xid)


def recover(participant_factories: Dict[str, Callable[[], Any]],
            decision_conn_factory: Callable[[], Any], source: str,
            min_age_s: float = 20.0, on_phase: Optional[PhaseCallback] = None) -> List[dict]:
    """Resuelve transacciones in-doubt de este sistema en todos los participantes.

    - Con decisión 'commit' registrada  -> COMMIT PREPARED
    - Con 'abort' o sin decisión (presunción de aborto) -> ROLLBACK PREPARED
    Solo toca transacciones preparadas hace más de min_age_s (para no interferir con
    un coordinador vivo que está a milisegundos de su fase 2).

    Un fallo con UNA transacción no aborta el resto de la pasada, y un advisory lock evita que dos réplicas del
    gold-loader resuelvan la misma transacción a la vez (la segunda obtendría "prepared transaction does not exist").
    """
    on_phase = on_phase or (lambda phase, info: None)
    dconn = decision_conn_factory()
    dconn.autocommit = True
    resolved: List[dict] = []
    try:
        with dconn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (RECOVERY_ADVISORY_KEY,))
            if not cur.fetchone()[0]:
                return resolved                       # otra réplica ya está recuperando
        for name, factory in participant_factories.items():
            conn = factory()
            try:
                dbname = conn.info.dbname
                for xid in conn.tpc_recover():
                    try:
                        if xid.format_id != FORMAT_ID or not str(xid.gtrid).startswith(f"{GID_PREFIX}:"):
                            continue
                        if xid.database and xid.database != dbname:
                            continue
                        age = (datetime.now(timezone.utc) - xid.prepared).total_seconds() if xid.prepared else 1e9
                        if age < min_age_s:
                            continue
                        # Presunción de aborto: se intenta registrar 'abort' y luego se RELEE la
                        # decisión. Si un coordinador lento alcanzó a escribir 'commit', gana él.
                        # (Leer antes de insertar abriría una carrera: ambos actuarían distinto.)
                        with dconn.cursor() as cur:
                            cur.execute("INSERT INTO tx_decisions (gid, decision, participants, coordinator) "
                                        "VALUES (%s, 'abort', %s, %s) ON CONFLICT DO NOTHING",
                                        (xid.gtrid, list(participant_factories), f"{source}(recovery)"))
                            cur.execute("SELECT decision FROM tx_decisions WHERE gid = %s", (xid.gtrid,))
                            row = cur.fetchone()
                        decision = row[0] if row else "abort"
                        if decision == "commit":
                            conn.tpc_commit(xid)
                        else:
                            conn.tpc_rollback(xid)
                        with dconn.cursor() as cur:
                            cur.execute("UPDATE tx_decisions SET completed_at = now() WHERE gid = %s",
                                        (xid.gtrid,))
                        item = {"gid": xid.gtrid, "participant": name, "decision": decision,
                                "age_s": round(age, 1)}
                        resolved.append(item)
                        jlog("2PC recuperación: transacción in-doubt resuelta", source=source, **item)
                        on_phase("recovered", {"gid": xid.gtrid, "participants": [name],
                                               "decision": decision})
                    except Exception as exc:  # noqa: BLE001 -- una xid problematica no debe impedir recuperar las demas
                        jlog("2PC recuperación: fallo con una transacción; se sigue con las demás",
                             source=source, level="WARNING", gid=getattr(xid, "gtrid", "?"), participante=name,
                             error=str(exc))
            finally:
                conn.close()
    finally:
        try:
            with dconn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (RECOVERY_ADVISORY_KEY,))
        except Exception:  # noqa: BLE001 -- el lock de sesion se libera igualmente al cerrar la conexion
            pass
        dconn.close()
    return resolved
