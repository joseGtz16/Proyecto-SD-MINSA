from minsa_dist.pipeline import GRAPH, ML_STEPS, SOURCES, expected_steps


def _topological(steps):
    seen = set()
    for s in steps:
        assert all(d in seen for d in GRAPH[s]), f"{s} aparece antes que sus dependencias"
        seen.add(s)


def test_todas_las_fuentes_sin_ml():
    steps = expected_steps(SOURCES, with_ml=False)
    assert not (set(steps) & ML_STEPS)
    assert {"gold.star", "gold.dci", "gold.digemid", "gold.digemid_detalle"} <= set(steps)
    _topological(steps)


def test_con_ml_incluye_resultados():
    steps = expected_steps(SOURCES, with_ml=True)
    assert ML_STEPS <= set(steps)
    _topological(steps)


def test_solo_sien_his_no_alcanza_gold():
    steps = expected_steps(["sien_his"], with_ml=False)
    assert set(steps) == {"bronze.sien_his", "silver.his", "silver.dci"}


def test_gold_star_requiere_renipress():
    steps = expected_steps(["sien_his", "renipress"], with_ml=False)
    assert "gold.star" in steps and "gold.dci" in steps
    assert "gold.digemid" not in steps


def test_grafo_aciclico_y_dependencias_existentes():
    for step, deps in GRAPH.items():
        for d in deps:
            assert d in GRAPH, f"{step} depende de {d}, que no existe"
    # orden topológico completo posible
    _topological(expected_steps(SOURCES, with_ml=True))
