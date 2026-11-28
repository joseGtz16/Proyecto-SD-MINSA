from decimal import Decimal

import pytest
from lxml import etree

from minsa_dist import xmlcodec

ALERTAS = {
    "umbral_meses": 2.0,
    "anomaly_threshold": 0.1,
    "modo": "riesgo",
    "total_establecimientos": 1,
    "total_alertas": 2,
    "total_stock": 2,
    "total_anomalias": 0,
    "mostrados": 1,
    "establecimientos": [{
        "codigo_renipress": "00001234",
        "establecimiento": "P.S. Ejemplo",
        "departamento": "PUNO",
        "periodo": "202604",
        "medicamentos": [
            {"codigo_med": "01", "nombre_med": "SULFATO FERROSO", "categoria_med": "Hierro",
             "meses_cobertura_actual": Decimal("0.50"), "riesgo": 0.00001, "nivel": "rojo"},
            {"codigo_med": "02", "nombre_med": "ACIDO FOLICO", "categoria_med": "Acido Folico",
             "meses_cobertura_actual": Decimal("1.25"), "riesgo": None, "nivel": "rojo"},
        ],
        "n_anomalias": 0,
        "riesgo_max": 0.9,
        "meses_cobertura_min": 0.5,
        "n_medicamentos": 2,
        "nivel": "rojo",
    }],
}


def test_alertas_valida_contra_el_xsd():
    xml = xmlcodec.to_xml("alertas", ALERTAS, xmlcodec.ALERTAS_NS)
    xmlcodec.validate(xml, "alertas.xsd")
    root = etree.fromstring(xml)
    ns = {"a": xmlcodec.ALERTAS_NS}
    assert len(root.findall("a:establecimientos/a:establecimiento", ns)) == 1
    meds = root.findall(".//a:medicamento", ns)
    assert len(meds) == 2
    assert meds[1].find("a:riesgo", ns) is None           # None -> elemento omitido
    assert meds[0].find("a:riesgo", ns).text == "0.00001"  # sin notación científica


def test_respuesta_vacia_tambien_es_valida():
    vacio = {"umbral_meses": 2.0, "establecimientos": [], "total_establecimientos": 0,
             "total_alertas": 0, "total_stock": 0, "total_anomalias": 0, "mostrados": 0}
    xmlcodec.validate(xmlcodec.to_xml("alertas", vacio, xmlcodec.ALERTAS_NS), "alertas.xsd")


def test_valor_fuera_del_dominio_es_rechazado():
    malo = {**ALERTAS, "establecimientos": [{**ALERTAS["establecimientos"][0], "nivel": "morado"}]}
    with pytest.raises(etree.DocumentInvalid):
        xmlcodec.validate(xmlcodec.to_xml("alertas", malo, xmlcodec.ALERTAS_NS), "alertas.xsd")


def test_singularizacion_de_listas():
    xml = xmlcodec.to_xml("periodos", {"periodos": ["202603", "202604"]})
    root = etree.fromstring(xml)
    assert [e.text for e in root.iter("periodo")] == ["202603", "202604"]
