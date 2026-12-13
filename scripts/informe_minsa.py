"""Exporta solo los indicadores agregados de la corrida a un HTML sin dependencias."""
import json
from html import escape
from pathlib import Path

import boto3

from aws_deploy import ROOT, config


def tabla(report):
    rows = sorted(report["rows"], key=lambda r: (r["grupo"], r["zona"]))
    if not rows or sum(r["registros"] for r in rows) != report["total"]:
        raise ValueError("Resumen sin conciliar")
    contenido = ""
    for r in rows:
        grupo = {"menores_5": " · <5 años", "ninos_5_11": " · 5–11 años"}.get(r["grupo"], "")
        pct = 100 * r["casos"] / r["registros"]
        contenido += (
            f'<tr><td>{escape(r["zona"].title() + grupo)}</td><td>{r["registros"]:,}</td>'
            f'<td>{r["casos"]:,}</td><td><meter min="0" max="100" value="{pct}"></meter> {pct:.1f}%</td></tr>'
        )
    return f"""<strong>{report['total']:,}</strong>
    <table><thead><tr><th>Ámbito</th><th>Registros</th><th>Casos</th><th>Proporción</th></tr></thead>
    <tbody>{contenido}</tbody></table>"""


def main():
    v, _ = config(ROOT / ".env")
    if boto3.client("sts").get_caller_identity()["Account"] != v["AWS_ACCOUNT_ID"]:
        raise SystemExit("Perfil AWS incorrecto")
    s3 = boto3.client("s3")
    data = {}
    for name in ["sien_his", "digemid"]:
        obj = s3.get_object(Bucket=v["S3_BUCKET"], Key=f"gold/resumen/{name}.json")
        report = json.loads(obj["Body"].read())
        if report["source"] != name or report["etag"] != s3.head_object(
            Bucket=v["S3_BUCKET"], Key=report["silver"]
        )["ETag"]:
            raise ValueError("Vuelve a ejecutar el DAG antes de exportar")
        data[name] = report
    periodos = {k: ", ".join(sorted({escape(r["periodo"]) for r in d["rows"]})) for k, d in data.items()}
    output = Path(ROOT / "docs" / "MINSA.html")
    output.write_text(f"""<!doctype html><html lang="es"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>MINSA · Resultados de la demostración</title>
    <style>
    *{{box-sizing:border-box}} body{{background:#f5f4ec;color:#123633;margin:0 auto;padding:4vw;
    max-width:1580px;font:16px/1.45 system-ui}} header,footer{{border-top:2px solid;padding-top:14px}}
    header{{display:flex;justify-content:space-between;gap:12px;letter-spacing:.09em;font-size:12px}}
    h1,strong{{font:normal clamp(38px,5vw,78px)/1.04 Georgia,serif;letter-spacing:-.045em}}
    h1{{margin:28px 0 16px}} main{{display:grid;grid-template-columns:1fr 1fr;gap:3vw;margin:32px 0}}
    section{{min-width:0;overflow:auto;border-top:5px solid var(--tone)}} strong,h2{{color:var(--tone)}}
    h2{{font-size:19px;margin-bottom:8px}} p{{max-width:92ch}} section p{{min-height:48px;font-size:14px}}
    table{{border-collapse:collapse;width:100%;font-size:13px;margin-top:20px;font-variant-numeric:tabular-nums}}
    th,td{{padding:9px 4px;text-align:right;border-bottom:1px solid #bccbc5}}
    th:first-child,td:first-child{{text-align:left}}td:last-child{{white-space:nowrap}}
    meter{{width:4vw;accent-color:var(--tone)}} meter::-webkit-meter-optimum-value{{background:var(--tone)}}
    footer{{font-size:14px}} @media(max-width:960px){{main{{grid-template-columns:1fr}}}}
    @media print{{body{{padding:0}}main{{grid-template-columns:1fr 1fr}}table{{font-size:10px}}}}
    </style><header><b>MINSA / SISTEMAS DISTRIBUIDOS</b><span>INFORME DE PRUEBA · {obj['LastModified']:%d.%m.%Y} UTC</span></header>
    <h1>Dos fuentes, dos periodos</h1><p>Airflow procesa cada fuente por separado. Los totales de los archivos
    Parquet en S3 coinciden con los registros agregados en Redshift.</p>
    <main><section style="--tone:#036b60"><h2>SIEN-HIS · {periodos['sien_his']}</h2>
    <p>Atenciones por departamento y edad. Se cuenta como caso cada atención cuya clasificación difiere de «Normal».
    Una persona puede tener varias atenciones.</p>{tabla(data['sien_his'])}</section>
    <section style="--tone:#99421f"><h2>DIGEMID · {periodos['digemid']} (AAAAMM)</h2>
    <p>Registros de establecimientos por ámbito sanitario. Se cuenta como caso cada registro con al menos un producto
    desabastecido.</p>{tabla(data['digemid'])}</section></main>
    <footer><b>Alcance de la muestra</b> · Regiones seleccionadas. Los periodos y unidades de análisis difieren.
    El padrón RENIPRESS no interviene en estos cálculos. Los resultados no estiman prevalencia nacional ni
    permiten atribuir una relación causal entre ambos indicadores.</footer></html>""", encoding="utf8")
    print(output.name, output.stat().st_size)


if __name__ == "__main__":
    main()
