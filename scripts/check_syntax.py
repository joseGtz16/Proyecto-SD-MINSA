#!/usr/bin/env python3
"""Verificador de sintaxis POR ARCHIVO. Se ejecuta dentro del contenedor Python 3.11 de tools/.

Lee de la entrada estandar una ruta por linea (relativa a /work) y escribe en la salida estandar
un JSON con un resultado por archivo y por validador:

    [{"file": "...", "validator": "ast", "ok": true, "detail": ""}, ...]

Solo usa la biblioteca estandar, PyYAML y lxml (ambos ya estan en la imagen de herramientas).
"""
from __future__ import annotations

import ast
import configparser
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import yaml
from lxml import etree

ROOT = Path("/work")


class _TolerantLoader(yaml.SafeLoader):
    """SafeLoader que acepta etiquetas propias de Compose (!reset, !override)."""


_TolerantLoader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _result(file: str, validator: str, ok: bool, detail: str = "") -> dict:
    return {"file": file, "validator": validator, "ok": ok, "detail": detail[:300]}


def check(rel: str) -> list[dict]:
    path, name = ROOT / rel, Path(rel).name
    suffix = path.suffix.lower()
    out: list[dict] = []
    try:
        data = path.read_bytes()
    except OSError as exc:
        return [_result(rel, "lectura", False, str(exc))]

    if suffix == ".py":
        try:
            ast.parse(data, filename=rel)
            out.append(_result(rel, "ast", True))
        except SyntaxError as exc:
            out.append(_result(rel, "ast", False, f"linea {exc.lineno}: {exc.msg}"))
    elif suffix == ".json":
        try:
            json.loads(data.decode("utf-8"))
            out.append(_result(rel, "json", True))
        except ValueError as exc:
            out.append(_result(rel, "json", False, str(exc)))
    elif suffix in (".yml", ".yaml"):
        try:
            list(yaml.load_all(data.decode("utf-8"), Loader=_TolerantLoader))
            out.append(_result(rel, "yaml", True))
        except yaml.YAMLError as exc:
            out.append(_result(rel, "yaml", False, str(exc).replace("\n", " ")))
    elif suffix == ".toml":
        try:
            tomllib.loads(data.decode("utf-8"))
            out.append(_result(rel, "toml", True))
        except tomllib.TOMLDecodeError as exc:
            out.append(_result(rel, "toml", False, str(exc)))
    elif suffix in (".xml", ".xsd", ".wsdl"):
        try:
            etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
            out.append(_result(rel, "xml", True))
        except etree.XMLSyntaxError as exc:
            out.append(_result(rel, "xml", False, str(exc)))
    elif suffix == ".sh":
        # Se valida el contenido con finales de linea NORMALIZADOS a LF: es lo que reciben CI, EC2 y
        # cualquier `git clone` (el indice guarda LF). El arbol de trabajo de Windows con
        # core.autocrlf=true trae CRLF, que el bash de Linux rechaza pero Git Bash tolera. Que el
        # INDICE nunca contenga CRLF lo vigila aparte el chequeo `eol` de validate.py.
        proc = subprocess.run(["bash", "-n"], input=data.replace(b"\r\n", b"\n"),
                              capture_output=True, cwd=ROOT)
        out.append(_result(rel, "bash-n", proc.returncode == 0, proc.stderr.decode("utf-8", "replace").strip()))
    elif suffix == ".ini" or name == "config" and "aws" in rel:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(data.decode("utf-8"))
            out.append(_result(rel, "ini", True))
        except configparser.Error as exc:
            out.append(_result(rel, "ini", False, str(exc)))
    return out


def main() -> int:
    files = [line.strip() for line in sys.stdin if line.strip()]
    results: list[dict] = []
    for rel in files:
        results.extend(check(rel))
    json.dump(results, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
