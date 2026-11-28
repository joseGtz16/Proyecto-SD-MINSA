#!/usr/bin/env python3
"""Cliente SOAP de demostración (interoperabilidad: un cliente genérico que solo conoce el WSDL).

    pip install zeep
    python scripts/soap_client_demo.py                    # http://localhost/soap
    python scripts/soap_client_demo.py --url http://localhost:8001/soap --region PUNO

zeep descarga el WSDL, genera los tipos y arma el sobre SOAP: el cliente no comparte
código con el servidor, solo el contrato (WSDL + XSD).
"""
from __future__ import annotations

import argparse

from lxml import etree
from zeep import Client
from zeep.plugins import HistoryPlugin


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost/soap")
    ap.add_argument("--region", default="")
    ap.add_argument("--modelo", default="digemid")
    ap.add_argument("--renipress", default="")
    args = ap.parse_args()

    history = HistoryPlugin()
    client = Client(f"{args.url}?wsdl", plugins=[history])
    service = client.create_service("{urn:minsa:anemia:soap:v1}MinsaAlertasBinding", args.url)
    print("Operaciones del WSDL:", [op for op in client.service._binding._operations])

    alertas = service.ConsultarAlertas(region=args.region)
    print(f"\nConsultarAlertas(region={args.region!r}) -> total={alertas.total}, "
          f"umbral={alertas.umbral_meses}")
    for e in (alertas.establecimiento or [])[:5]:
        print(f"  {e.codigo_renipress:>10}  {e.departamento or '':<14} {e.establecimiento or ''}")

    print("\n--- Sobre SOAP enviado ---")
    print(etree.tostring(history.last_sent["envelope"], pretty_print=True).decode())

    pred = service.ConsultarPrediccion(modelo=args.modelo, region=args.region or None)
    print(f"ConsultarPrediccion(modelo={args.modelo}) -> total={pred.total}")

    if args.renipress:
        stock = service.ConsultarStock(codigo_renipress=args.renipress)
        for m in stock.medicamento or []:
            print(f"  {m.nombre_med:<40} cobertura={m.meses_cobertura} {m.indicador}")

    try:
        service.ConsultarPrediccion(modelo="inexistente")
    except Exception as exc:  # noqa: BLE001 — se espera un soap:Fault
        print(f"\nsoap:Fault esperado -> {exc}")


if __name__ == "__main__":
    main()
