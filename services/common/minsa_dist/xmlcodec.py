"""Codec dict <-> XML y validación contra XSD (intercambio en entornos heterogéneos).

Regla de mapeo (simétrica con el JSON):
  - dict    -> elemento con un hijo por clave
  - list    -> elemento contenedor con un hijo por ítem, con el nombre en SINGULAR
  - None    -> se omite (en el XSD el elemento es minOccurs="0")
  - bool    -> "true"/"false" (xs:boolean);  Decimal/float/int -> texto numérico
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Any, Optional

from lxml import etree

from .events import contracts_dir

_SINGULAR = {
    "establecimientos": "establecimiento",
    "medicamentos": "medicamento",
    "predicciones": "prediccion",
    "periodos": "periodo",
    "criticos": "critico",
    "servicios": "servicio",
    "steps": "step",
    "sources": "source",
}


def singular(name: str) -> str:
    if name in _SINGULAR:
        return _SINGULAR[name]
    if name.endswith("es") and len(name) > 4:
        return name[:-2]
    if name.endswith("s") and len(name) > 3:
        return name[:-1]
    return f"{name}_item"


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return format(Decimal(repr(value)), "f")     # xs:decimal no admite notación 1e-05
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _build(parent: etree._Element, name: str, value: Any, ns: Optional[str]) -> None:
    if value is None:
        return
    tag = f"{{{ns}}}{name}" if ns else name
    el = etree.SubElement(parent, tag)
    if isinstance(value, dict):
        for k, v in value.items():
            _build(el, str(k), v, ns)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _build(el, singular(name), item, ns)
    else:
        el.text = _text(value)


def to_element(root: str, data: Any, ns: Optional[str] = None) -> etree._Element:
    holder = etree.Element("holder")
    _build(holder, root, data, ns)
    el = holder[0]
    holder.remove(el)
    if ns:
        el = etree.fromstring(etree.tostring(el))   # declara xmlns en la raíz
    return el


def to_xml(root: str, data: Any, ns: Optional[str] = None) -> bytes:
    return etree.tostring(to_element(root, data, ns), xml_declaration=True,
                          encoding="UTF-8", pretty_print=True)


@lru_cache(maxsize=None)
def schema(name: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(contracts_dir() / "xml" / name)))


def validate(xml: bytes, xsd: str) -> None:
    """Lanza etree.DocumentInvalid si el documento no cumple el XSD."""
    schema(xsd).assertValid(etree.fromstring(xml))


ALERTAS_NS = "urn:minsa:anemia:alertas:v1"
