"""Coordinador 2PC con participantes simulados (registran el orden de las llamadas TPC)."""
from datetime import datetime, timedelta, timezone

import pytest

from minsa_dist import two_phase
from minsa_dist.two_phase import FORMAT_ID, TwoPhaseCoordinator, recover


class Xid:
    def __init__(self, format_id, gtrid, bqual, prepared=None, database="db"):
        self.format_id, self.gtrid, self.bqual = format_id, gtrid, bqual
        self.prepared, self.database = prepared, database


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.journal.append(("sql", self.conn.name, sql.split()[0].upper()))
        self.conn.db.execute(sql, params, self)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class DecisionDB:
    """Tabla tx_decisions en memoria."""
    def __init__(self):
        self.decisions = {}
        self.advisory_held = False          # pg_try_advisory_lock de la recuperacion

    def execute(self, sql, params, cur):
        s = sql.strip().upper()
        if s.startswith("INSERT INTO TX_DECISIONS"):
            gid, decision = params[0], (params[1] if "VALUES (%S, %S" in s else "abort")
            self.decisions.setdefault(gid, decision)
        elif s.startswith("SELECT DECISION"):
            d = self.decisions.get(params[0])
            cur._rows = [(d,)] if d else []
        elif "PG_TRY_ADVISORY_LOCK" in s:
            cur._rows = [(not self.advisory_held,)]
            self.advisory_held = True
        elif "PG_ADVISORY_UNLOCK" in s:
            self.advisory_held = False
            cur._rows = [(True,)]


class FakeConn:
    def __init__(self, name, journal, fail_prepare=False, db=None):
        self.name, self.journal, self.fail_prepare = name, journal, fail_prepare
        self.db = db or DecisionDB()
        self.autocommit = False
        self.prepared_xids = []
        self.info = type("info", (), {"dbname": "db"})()
        self.closed = False

    def xid(self, f, g, b):
        return Xid(f, g, b)

    def cursor(self):
        return FakeCursor(self)

    def tpc_begin(self, xid):
        self.xid_ = xid
        self.journal.append(("begin", self.name))

    def tpc_prepare(self):
        if self.fail_prepare:
            raise RuntimeError("voto NO")
        self.journal.append(("prepare", self.name))

    def tpc_commit(self, xid=None):
        self.journal.append(("commit", self.name, xid.gtrid if xid else None))

    def tpc_rollback(self, xid=None):
        self.journal.append(("rollback", self.name, xid.gtrid if xid else None))

    def tpc_recover(self):
        return self.prepared_xids

    def close(self):
        self.closed = True


def _coord(journal, decisions, **kw):
    dw = FakeConn("dw", journal, fail_prepare=kw.pop("fail_dw", False))
    cat = FakeConn("catalog", journal)
    factory = lambda: FakeConn("decision-log", journal, db=decisions)  # noqa: E731
    phases = []
    coord = TwoPhaseCoordinator({"dw": dw, "catalog": cat}, factory, "test",
                                on_phase=lambda p, i: phases.append(p), **kw)
    return coord, phases


def test_commit_exitoso_respeta_el_orden_del_protocolo():
    journal, decisions = [], DecisionDB()
    coord, phases = _coord(journal, decisions)
    result = coord.execute("t", lambda cursors, gid: 42)
    assert result == 42
    kinds = [j[0] for j in journal]
    # todos preparan antes de registrar la decisión; la decisión antes de cualquier commit
    last_prepare = max(i for i, k in enumerate(kinds) if k == "prepare")
    decision_idx = next(i for i, j in enumerate(journal) if j[0] == "sql" and j[1] == "decision-log")
    first_commit = min(i for i, k in enumerate(kinds) if k == "commit")
    assert last_prepare < decision_idx < first_commit
    assert list(decisions.decisions.values()) == ["commit"]
    assert phases == ["begin", "prepared", "decision", "committed"]


def test_voto_no_aborta_en_todos():
    journal, decisions = [], DecisionDB()
    coord, phases = _coord(journal, decisions, fail_dw=True)
    with pytest.raises(RuntimeError, match="voto NO"):
        coord.execute("t", lambda cursors, gid: None)
    assert not any(j[0] == "commit" for j in journal)
    assert {j[1] for j in journal if j[0] == "rollback"} == {"dw", "catalog"}
    assert list(decisions.decisions.values()) == ["abort"]
    assert phases[-1] == "aborted"


def test_fallo_en_el_trabajo_no_llega_a_preparar():
    journal, decisions = [], DecisionDB()
    coord, _ = _coord(journal, decisions)

    def boom(cursors, gid):
        raise ValueError("fallo de negocio")
    with pytest.raises(ValueError):
        coord.execute("t", boom)
    assert not any(j[0] == "prepare" for j in journal)
    assert list(decisions.decisions.values()) == ["abort"]


@pytest.mark.parametrize("point,decision_logged", [("after_prepare", False), ("after_decision", True)])
def test_fail_points_simulan_caida_del_coordinador(monkeypatch, point, decision_logged):
    journal, decisions = [], DecisionDB()
    monkeypatch.setattr(two_phase.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    coord, _ = _coord(journal, decisions, fail_point=point)
    with pytest.raises(SystemExit):
        coord.execute("t", lambda cursors, gid: None)
    assert not any(j[0] == "commit" for j in journal)
    assert ("commit" in decisions.decisions.values()) is decision_logged


def test_coordinador_lento_cede_si_la_recuperacion_ya_decidio_abort():
    """Carrera: el coordinador se pausa > min_age_s tras PREPARE y la recuperación registra
    'abort'. Su 'commit' no queda escrito, así que debe revertir en vez de confirmar."""
    journal, decisions = [], DecisionDB()
    coord, phases = _coord(journal, decisions)

    def work(cursors, gid):
        decisions.decisions[gid] = "abort"      # la recuperación gana la escritura de la decisión
    with pytest.raises(two_phase.CoordinatorPreempted):
        coord.execute("t", work)
    assert not any(j[0] == "commit" for j in journal)
    assert {j[1] for j in journal if j[0] == "rollback"} == {"dw", "catalog"}
    assert list(decisions.decisions.values()) == ["abort"]
    assert phases[-1] == "aborted"


class RaceDB(DecisionDB):
    """El coordinador escribe 'commit' justo entre la lectura y la escritura de la recuperación."""
    def execute(self, sql, params, cur):
        s = sql.strip().upper()
        if s.startswith("INSERT INTO TX_DECISIONS") and "'ABORT'" in s:
            self.decisions.setdefault(params[0], "commit")
        super().execute(sql, params, cur)


def test_recover_respeta_commit_escrito_concurrentemente():
    journal, decisions = [], RaceDB()
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    dw = FakeConn("dw", journal)
    dw.prepared_xids = [Xid(FORMAT_ID, "minsa:r", "dw", old)]
    recover({"dw": lambda: dw}, lambda: FakeConn("decision-log", journal, db=decisions), "test")
    actions = [(j[0], j[2]) for j in journal if j[0] in ("commit", "rollback")]
    assert actions == [("commit", "minsa:r")]            # nunca revertir lo que se decidió confirmar
    assert decisions.decisions["minsa:r"] == "commit"


def test_recover_aplica_decision_y_presuncion_de_aborto():
    journal, decisions = [], DecisionDB()
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    young = datetime.now(timezone.utc)
    decisions.decisions["minsa:a"] = "commit"
    dw = FakeConn("dw", journal)
    dw.prepared_xids = [
        Xid(FORMAT_ID, "minsa:a", "dw", old),          # decisión commit -> COMMIT PREPARED
        Xid(FORMAT_ID, "minsa:b", "dw", old),          # sin decisión -> presunción de aborto
        Xid(FORMAT_ID, "minsa:c", "dw", young),        # muy reciente -> no se toca
        Xid(None, "ajena", "", old),                   # transacción de otro sistema -> no se toca
    ]
    resolved = recover({"dw": lambda: dw}, lambda: FakeConn("decision-log", journal, db=decisions), "test")
    actions = {(j[0], j[2]) for j in journal if j[0] in ("commit", "rollback")}
    assert actions == {("commit", "minsa:a"), ("rollback", "minsa:b")}
    assert decisions.decisions["minsa:b"] == "abort"
    assert {r["gid"] for r in resolved} == {"minsa:a", "minsa:b"}


# ── Robustez: fallos a mitad de camino ───────────────────────────────────────

class ConnQueFallaAlRevertir(FakeConn):
    def tpc_rollback(self, xid=None):
        raise RuntimeError("conexion caida")


def test_si_un_participante_falla_al_revertir_los_demas_se_revierten_igual_y_se_registra_abort():
    """Antes, el primer tpc_rollback que lanzaba dejaba a los demas con la transaccion abierta, sin 'abort' registrado
    y enmascaraba el error original."""
    journal, decisions = [], DecisionDB()
    dw = ConnQueFallaAlRevertir("dw", journal)
    cat = FakeConn("catalog", journal)
    coord = TwoPhaseCoordinator({"dw": dw, "catalog": cat},
                                lambda: FakeConn("decision-log", journal, db=decisions), "test")

    def trabajo(cursors, gid):
        raise ValueError("fallo de negocio")
    with pytest.raises(ValueError, match="fallo de negocio"):          # el error ORIGINAL no se enmascara
        coord.execute("t", trabajo)
    assert ("rollback", "catalog", None) in journal, "el segundo participante se revierte aunque el primero falle"
    assert list(decisions.decisions.values()) == ["abort"]


class ConnQueFallaAlIniciar(FakeConn):
    def tpc_begin(self, xid):
        raise RuntimeError("no se puede iniciar")


def test_si_falla_el_begin_del_segundo_participante_se_revierte_el_primero():
    journal, decisions = [], DecisionDB()
    dw = FakeConn("dw", journal)
    cat = ConnQueFallaAlIniciar("catalog", journal)
    coord = TwoPhaseCoordinator({"dw": dw, "catalog": cat},
                                lambda: FakeConn("decision-log", journal, db=decisions), "test")
    with pytest.raises(RuntimeError, match="no se puede iniciar"):
        coord.execute("t", lambda cursors, gid: None)
    assert ("rollback", "dw", None) in journal, "el primero habia iniciado: no puede quedar con la transaccion abierta"
    assert not any(j[0] == "prepare" for j in journal)


def test_un_fallo_al_marcar_la_decision_completada_no_convierte_en_error_una_transaccion_confirmada():
    """Los dos participantes ya confirmaron: lanzar aqui haria reintentar y fallar un paso que SI se completo."""
    journal, decisions = [], DecisionDB()
    coord, phases = _coord(journal, decisions)
    fabrica_original = coord.decision_conn_factory
    registrado = coord._record
    estado = {"commit_decidido": False}

    def fabrica():
        if estado["commit_decidido"]:
            raise RuntimeError("catalogo caido")           # la BD de decisiones cae DESPUES de decidir 'commit'
        return fabrica_original()

    def record(gid, decision):
        resultado = registrado(gid, decision)
        estado["commit_decidido"] = decision == "commit"
        return resultado

    coord.decision_conn_factory, coord._record = fabrica, record
    assert coord.execute("t", lambda cursors, gid: 7) == 7             # no lanza
    assert phases[-1] == "committed"
    assert sum(1 for j in journal if j[0] == "commit") == 2, "los dos participantes SI confirmaron"


# ── Recuperacion: una transaccion problematica y concurrencia entre replicas ──

class ConnQueFallaConUnaXid(FakeConn):
    def tpc_rollback(self, xid=None):
        if xid is not None and xid.gtrid == "minsa:mala":
            raise RuntimeError("esta xid no se puede revertir")
        super().tpc_rollback(xid)


def test_recover_un_fallo_con_una_xid_no_impide_recuperar_las_demas():
    journal, decisions = [], DecisionDB()
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    dw = ConnQueFallaConUnaXid("dw", journal)
    dw.prepared_xids = [Xid(FORMAT_ID, "minsa:mala", "dw", old), Xid(FORMAT_ID, "minsa:buena", "dw", old)]
    resolved = recover({"dw": lambda: dw}, lambda: FakeConn("decision-log", journal, db=decisions), "test")
    assert [r["gid"] for r in resolved] == ["minsa:buena"], "la xid problematica se omite y la otra se resuelve"
    assert ("rollback", "dw", "minsa:buena") in journal


def test_recover_si_otra_replica_ya_esta_recuperando_no_hace_nada():
    """pg_try_advisory_lock: dos replicas del gold-loader no resuelven la misma xid a la vez."""
    journal, decisions = [], DecisionDB()
    decisions.advisory_held = True                                  # otra replica tiene el lock
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    dw = FakeConn("dw", journal)
    dw.prepared_xids = [Xid(FORMAT_ID, "minsa:x", "dw", old)]
    assert recover({"dw": lambda: dw}, lambda: FakeConn("decision-log", journal, db=decisions), "test") == []
    assert not any(j[0] in ("commit", "rollback") for j in journal)


def test_recover_libera_el_advisory_lock_al_terminar():
    journal, decisions = [], DecisionDB()
    dw = FakeConn("dw", journal)
    recover({"dw": lambda: dw}, lambda: FakeConn("decision-log", journal, db=decisions), "test")
    assert decisions.advisory_held is False
