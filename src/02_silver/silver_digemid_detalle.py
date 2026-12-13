#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
silver_digemid_detalle.py  —  CAPA SILVER (DIGEMID detalle por medicamento)
============================================================================
Lee la HOJA DE DETALLE de los Excel DIGEMID (una fila por medicamento x
establecimiento) y la filtra a los medicamentos relevantes para ANEMIA y DCI
(hierro, ácido fólico, zinc, vitamina A). Escribe un Parquet en Silver.

    Silver:  s3://<bucket>/silver/digemid/stock_medicamentos.parquet

Por defecto: último mes de cada región crítica.
    DIGEMID_PERIODOS=202604         (para forzar un periodo)
    DIGEMID_PERIODOS=all            (TODOS los periodos -> panel temporal para el
                                     modelo de pronóstico de cobertura t+1)
    DIGEMID_WORKERS=8               (procesos de parseo en paralelo)

El parseo de los Excel es CPU-bound (openpyxl, ~1.3 s/MB) y es el cuello de
botella: el backfill completo son ~9 GB en 160 archivos. Se paraleliza con un
Pool de procesos, uno por archivo.

EJECUTAR:
    docker compose run --rm airflow-scheduler python /opt/airflow/src/02_silver/silver_digemid_detalle.py
============================================================================
"""
import os
import sys
import tempfile
import time
from multiprocessing import Pool

import openpyxl
import pandas as pd

# ── Plomería Batch/Fargate (sin lógica de negocio): args(env) + cliente S3 por IAM Role/env + Quality Gate GE ──
from silver_common import resolve_args, make_s3_client, run_quality_gate, completed_digemid_keys
ARGS = resolve_args()
BUCKET = ARGS["S3_BUCKET"]
S3 = make_s3_client(ARGS)

SILVER_KEY = "silver/digemid/stock_medicamentos.parquet"

# Filtro de medicamentos relevantes para anemia y DCI
INCLUDE = ["FERROSO SULFATO", "SULFATO FERROSO", "HIERRO POLIMALTOS", "POLIMALTOSADO",
           "HIERRO (COMO SACARATO)", "ACIDO FOLICO", "ZINC SULFATO", "SULFATO DE ZINC",
           "RETINOL", "VITAMINA A", "MICRONUTRIENTE"]
EXCLUDE = ["CLORHEXIDINA", "CALCIO", "OXIDO DE ZINC", "CETILPIRIDINIO"]

NEED = ["codigo_pre", "establec", "nomdisa", "codigo_med", "nombre_med", "formaf",
        "petitorio", "estrategic", "stock_tot", "cons_tot", "cpa", "disp",
        "precio", "indicador", "mesano"]


def log(m):
    print(f"[SILVER-MED] {m}", flush=True)


def num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def categoria(nom):
    up = nom.upper()
    if any(k in up for k in ["FERROSO", "HIERRO", "POLIMALTOS", "SACARATO"]):
        return "Hierro"
    if "FOLICO" in up:
        return "Acido Folico"
    if "ZINC" in up:
        return "Zinc"
    if "RETINOL" in up or "VITAMINA A" in up:
        return "Vitamina A"
    if "MICRONUTRIENTE" in up:
        return "Multimicronutrientes"
    return "Otro"


def relevante(nom):
    up = nom.upper()
    if any(k in up for k in EXCLUDE):
        return False
    return any(k in up for k in INCLUDE)


def parse_key(key):
    base = os.path.basename(key)[:-5]
    parts = base.split("_")
    return "_".join(parts[:-1]), parts[-1]      # region, periodo


def select_files():
    paginator = S3.get_paginator("list_objects_v2")
    keys = [o["Key"] for page in paginator.paginate(Bucket=BUCKET, Prefix="bronze/digemid/")
            for o in page.get("Contents", []) if o["Key"].lower().endswith(".xlsx")]
    keys = completed_digemid_keys(S3, BUCKET, keys)
    if not keys:
        log("ERROR: no hay .xlsx en bronze/digemid/")
        sys.exit(1)
    env = os.getenv("DIGEMID_PERIODOS", "").strip()
    if env.lower() in ("all", "*", "todos"):
        # Backfill completo: el panel (EESS x medicamento x mes) que necesita el
        # modelo de pronóstico. Sin esto solo hay una foto de un mes.
        sel = keys
    elif env:
        wanted = {p.strip() for p in env.split(",")}
        sel = [k for k in keys if parse_key(k)[1] in wanted]
    else:
        latest = {}
        for k in keys:
            r, p = parse_key(k)
            if r not in latest or p > latest[r][0]:
                latest[r] = (p, k)
        sel = [v[1] for v in latest.values()]
    periodos = sorted({parse_key(k)[1] for k in sel})
    log(f"Archivos a procesar: {len(sel)} | periodos: {len(periodos)} "
        f"({periodos[0]}..{periodos[-1]})" if periodos else "sin periodos")
    return sel


def process_key_strict(key):
    """Descarga UN Excel de Bronze y devuelve sus filas relevantes. PROPAGA cualquier error.

    Cada proceso abre su propio cliente boto3 (no son seguros de compartir entre
    procesos) y su propio archivo temporal (el Pool corre varios a la vez).

    Lo usa el worker distribuido (services/silver-worker): un error debe llegar a RabbitMQ para que se reintente
    y, agotados los reintentos, falle el paso. Antes se devolvia `[]`, la particion se daba por "hecha" y el
    reduce escribia Silver con datos incompletos sin que nada fallara.
    """
    s3 = make_s3_client(ARGS)
    _, periodo_file = parse_key(key)
    local = os.path.join(tempfile.gettempdir(), f"digemid_det_{os.getpid()}.xlsx")
    try:
        s3.download_file(BUCKET, key, local)
        return key, read_detalle(local, periodo_file)
    finally:
        if os.path.exists(local):
            os.remove(local)


def process_key(key):
    """Worker del Pool (ejecucion en un solo contenedor): un fallo devuelve (key, None) para que main() lo cuente."""
    try:
        return process_key_strict(key)
    except Exception as exc:  # noqa: BLE001 -- el Pool no propaga excepciones tipadas; main() decide con el recuento
        log(f"FALLO {os.path.basename(key)}: {exc}")
        return key, None


def read_detalle(local, periodo_file):
    wb = openpyxl.load_workbook(local, read_only=True, data_only=True)
    det = [s for s in wb.sheetnames if s not in ("RESUMEN", "DESABASTECIDO", "SUBSTOCK")]
    if not det:
        wb.close()
        return []
    ws = wb[det[0]]
    idx = None
    out = []
    for row in ws.iter_rows(values_only=True):
        if idx is None:
            if row and str(row[0]).strip() == "codigo_eje":
                hdr = [str(c).strip() if c is not None else "" for c in row]
                idx = {c: hdr.index(c) for c in NEED if c in hdr}
            continue
        nom = str(row[idx["nombre_med"]] or "").strip() if "nombre_med" in idx else ""
        if not nom or not relevante(nom):
            continue
        def g(c, idx=idx, row=row):  # ligados: se usa dentro de esta misma iteracion
            i = idx.get(c)
            return row[i] if i is not None and i < len(row) else None
        cod = str(g("codigo_pre") or "").strip()
        if not cod:
            continue
        periodo = str(g("mesano") or periodo_file).strip()[:6] or periodo_file
        out.append({
            "codigo_renipress": cod,
            "establecimiento": str(g("establec") or "").strip(),
            "departamento": str(g("nomdisa") or "").strip(),
            "periodo": periodo,
            "codigo_med": str(g("codigo_med") or "").strip(),
            "nombre_med": nom,
            "forma_farmaceutica": str(g("formaf") or "").strip(),
            "categoria_med": categoria(nom),
            "es_petitorio": str(g("petitorio") or "").strip().upper() == "P",
            "es_estrategico": str(g("estrategic") or "").strip().upper() not in ("", "SD", "NONE"),
            "stock_total": num(g("stock_tot")),
            "consumo_total": num(g("cons_tot")),
            "cpa": num(g("cpa")),
            "meses_cobertura": num(g("disp")),
            "precio_unitario": num(g("precio")),
            "indicador": str(g("indicador") or "").strip(),
        })
    wb.close()
    return out


def main():
    files = select_files()
    workers = int(os.getenv("DIGEMID_WORKERS", "0")) or min(8, os.cpu_count() or 1)
    workers = max(1, min(workers, len(files)))
    log(f"Parseando con {workers} procesos en paralelo")

    t0 = time.time()
    records = []
    done = 0
    fallidos = []
    with Pool(workers) as pool:
        for key, recs in pool.imap_unordered(process_key, files):
            done += 1
            if recs is None:
                fallidos.append(key)
                log(f"[{done}/{len(files)}] {os.path.basename(key)}: FALLO (no se incluye)")
                continue
            records.extend(recs)
            log(f"[{done}/{len(files)}] {os.path.basename(key)}: {len(recs)} filas "
                f"({time.time() - t0:.0f}s, {len(records):,} acumuladas)")

    # Un archivo que falla se omitia y Silver se SOBRESCRIBIA con datos parciales sin ningun error.
    # Ahora el job falla si los archivos fallidos superan la tolerancia (por defecto 0).
    tolerancia = int(os.getenv("DIGEMID_MAX_FAILED_FILES", "0"))
    if len(fallidos) > tolerancia:
        log(f"ERROR: {len(fallidos)} archivo(s) fallaron (tolerancia {tolerancia}); no se sobrescribe Silver "
            f"con datos parciales: {[os.path.basename(k) for k in fallidos]}")
        sys.exit(1)
    finalize(records, t0)


def finalize(records, t0=None):
    """Fase reduce: une los registros de todos los archivos, valida y escribe Silver.

    La usa main() (Pool local) y también el silver-worker distribuido, que hace el
    "map" (process_key) repartido entre N contenedores vía RabbitMQ.
    """
    t0 = t0 or time.time()
    if not records:
        log("ERROR: no se extrajo ningún registro.")
        sys.exit(1)

    df = pd.DataFrame(records)
    df = df[df["codigo_med"].str.len() > 0]
    log(f"TOTAL Silver medicamentos: {len(df):,} filas | "
        f"{df['codigo_med'].nunique()} medicamentos distintos | "
        f"{df['departamento'].nunique()} regiones | "
        f"{df['periodo'].nunique()} periodos | {time.time() - t0:.0f}s")
    log(f"Por categoría:\n{df['categoria_med'].value_counts().to_string()}")

    # ── Quality Gate (Great Expectations) — aborta el job si no se supera el umbral ──
    run_quality_gate("stock_medicamentos", df)

    local = os.path.join(tempfile.gettempdir(), "stock_medicamentos.parquet")
    df.to_parquet(local, index=False)
    S3.upload_file(local, BUCKET, SILVER_KEY)
    log(f"Parquet escrito en s3://{BUCKET}/{SILVER_KEY}")
    log("Capa Silver (detalle de medicamentos) completada con éxito.")


if __name__ == "__main__":
    main()