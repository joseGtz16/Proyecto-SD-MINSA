"""
pdf_report.py — Genera el PDF descargable del Informe Ejecutivo (Predicciones ML).

Usa reportlab (pure-Python, sin dependencias de sistema — apto para Windows
local, ya que el dashboard nunca se despliega en servidor). Degrada con
gracia: si no hay texto de Gemini (API key no configurada o informe no
generado todavía), el PDF se arma igual solo con KPIs y tablas Top-10.
"""
from __future__ import annotations

import io
import re
from datetime import datetime

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

MINSA_BLUE = colors.HexColor("#0B4C84")
MINSA_RED = colors.HexColor("#D32F2F")
MINSA_GRAY = colors.HexColor("#F4F6F9")


def _inline(texto: str) -> str:
    """Convierte el Markdown en línea a la marcación que SÍ entiende reportlab.

    reportlab.Paragraph acepta un subconjunto de HTML (<b>, <i>, <br/>) pero NO
    Markdown, así que **negrita** aparecía con los asteriscos crudos en el PDF.
    Se escapan primero los caracteres especiales de XML (&, <, >) para que un
    nombre de medicamento con '&' no rompa el parser, y luego se traduce.
    """
    t = texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)   # **negrita**
    t = re.sub(r"__(.+?)__", r"<b>\1</b>", t)        # __negrita__
    t = re.sub(r"(?<!\*)\*(?!\*)([^*]+)\*(?!\*)", r"<i>\1</i>", t)  # *cursiva*
    return t.replace("*", "")                        # limpia asteriscos sueltos


def _markdown_a_flowables(texto: str, cuerpo, subtitulo) -> list:
    """Convierte el texto Markdown de Gemini en flowables de reportlab con
    encabezados, viñetas y negritas reales (no símbolos crudos)."""
    flowables = []
    vinetas: list[str] = []

    def _cerrar_vinetas():
        for v in vinetas:
            flowables.append(Paragraph(f"•&nbsp;&nbsp;{_inline(v)}", cuerpo))
        vinetas.clear()

    for cruda in texto.split("\n"):
        linea = cruda.strip()
        if not linea:
            _cerrar_vinetas()
            continue
        if linea.startswith("---") or set(linea) <= {"-", "─", "—"} and len(linea) > 2:
            _cerrar_vinetas()
            flowables.append(Spacer(1, 0.2 * cm))
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", linea)
        if h:                                        # ### Encabezado
            _cerrar_vinetas()
            flowables.append(Paragraph(_inline(h.group(2)), subtitulo))
            continue
        vin = re.match(r"^[-*•]\s+(.*)$", linea)
        if vin:                                      # - viñeta
            vinetas.append(vin.group(1))
            continue
        num = re.match(r"^(\d+[.)])\s+(.*)$", linea)
        if num:                                      # 1. lista numerada
            _cerrar_vinetas()
            flowables.append(Paragraph(f"<b>{num.group(1)}</b>&nbsp;{_inline(num.group(2))}", cuerpo))
            continue
        _cerrar_vinetas()
        flowables.append(Paragraph(_inline(linea), cuerpo))
        flowables.append(Spacer(1, 0.1 * cm))
    _cerrar_vinetas()
    return flowables


def _df_to_table(df: pd.DataFrame, max_rows: int = 10) -> Table:
    data = [list(df.columns)] + df.head(max_rows).astype(str).values.tolist()
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), MINSA_BLUE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, MINSA_GRAY]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return table


def generar_pdf(informe_texto: str | None, kpis: dict[str, str],
                tablas_top10: dict[str, pd.DataFrame]) -> bytes:
    """
    Arma el PDF del informe ejecutivo.

    - informe_texto: texto narrado por Gemini, o None si no está disponible.
    - kpis: dict {etiqueta: valor} mostrado como resumen numérico.
    - tablas_top10: dict {titulo: DataFrame} con las tablas Top-10 de cada
      tab (anemia, cobertura, anomalías).
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                            leftMargin=1.5 * cm, rightMargin=1.5 * cm)

    styles = getSampleStyleSheet()
    titulo_style = ParagraphStyle("MinsaTitulo", parent=styles["Title"],
                                  textColor=MINSA_BLUE, fontSize=18)
    subtitulo_style = ParagraphStyle("MinsaSubtitulo", parent=styles["Heading2"],
                                     textColor=MINSA_BLUE, spaceBefore=12)
    cuerpo_style = ParagraphStyle("MinsaCuerpo", parent=styles["Normal"],
                                  fontSize=9.5, leading=13)

    story = [
        Paragraph("MINSA — Informe Ejecutivo de Predicciones ML", titulo_style),
        Paragraph(f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')}",
                  cuerpo_style),
        Spacer(1, 0.6 * cm),
    ]

    # ── KPIs ──
    if kpis:
        story.append(Paragraph("Resumen numérico", subtitulo_style))
        kpi_rows = [[k, v] for k, v in kpis.items()]
        kpi_table = Table(kpi_rows, colWidths=[10 * cm, 5 * cm])
        kpi_table.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9.5),
            ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#333333")),
            ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
            ("TEXTCOLOR", (1, 0), (1, -1), MINSA_RED),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(kpi_table)
        story.append(Spacer(1, 0.6 * cm))

    # ── Análisis narrado con IA ──
    story.append(Paragraph("Análisis del analista IA (Gemini)", subtitulo_style))
    if informe_texto:
        # Se interpreta el Markdown de Gemini (###, **, listas) en vez de volcar
        # los símbolos crudos al PDF.
        story.extend(_markdown_a_flowables(informe_texto, cuerpo_style, subtitulo_style))
    else:
        story.append(Paragraph(
            "Análisis narrado con IA no disponible (GEMINI_API_KEY no "
            "configurada o informe no generado todavía). El resto del "
            "reporte se generó igual con los KPIs y tablas Top-10.",
            cuerpo_style))
    story.append(Spacer(1, 0.6 * cm))

    # ── Tablas Top-10 ──
    for titulo, df in tablas_top10.items():
        if df is None or df.empty:
            continue
        story.append(Paragraph(titulo, subtitulo_style))
        story.append(_df_to_table(df))
        story.append(Spacer(1, 0.5 * cm))

    doc.build(story)
    return buffer.getvalue()
