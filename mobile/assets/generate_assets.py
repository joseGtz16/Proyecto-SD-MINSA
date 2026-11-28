#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_assets.py — Genera el set de iconos y splash de la app MINSA.

Marca ORIGINAL, no el emblema oficial del Ministerio de Salud: se usa la paleta
institucional (rojo #D32F2F, ya presente en el tema de App.tsx) con un motivo
propio de gota + cruz sanitaria, que es exactamente el dominio de la app (anemia
infantil + stock de medicamentos). Reproducir la insignia oficial en un APK
instalable sería suplantación de identidad institucional.

Regenerar:  python mobile/assets/generate_assets.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

AQUI = Path(__file__).resolve().parent

ROJO = (211, 47, 47)          # #D32F2F — primary del tema (App.tsx)
ROJO_OSCURO = (183, 28, 28)   # #B71C1C
BLANCO = (255, 255, 255)


def _gota(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, color) -> None:
    """Gota de sangre: círculo + triángulo superior, centrada en (cx, cy)."""
    draw.ellipse([cx - r, cy - r + r // 3, cx + r, cy + r + r // 3], fill=color)
    draw.polygon([(cx, cy - r - r // 2), (cx - r, cy + r // 4),
                  (cx + r, cy + r // 4)], fill=color)


def _cruz(draw: ImageDraw.ImageDraw, cx: int, cy: int, largo: int, grosor: int, color) -> None:
    """Cruz sanitaria centrada en (cx, cy)."""
    draw.rectangle([cx - grosor // 2, cy - largo // 2,
                    cx + grosor // 2, cy + largo // 2], fill=color)
    draw.rectangle([cx - largo // 2, cy - grosor // 2,
                    cx + largo // 2, cy + grosor // 2], fill=color)


def _marca(size: int, fondo, tinta, escala: float = 1.0, transparente: bool = False) -> Image.Image:
    """Lienzo cuadrado con la gota + cruz al centro. 4x supersampling para bordes suaves."""
    ss = 4
    lienzo = (0, 0, 0, 0) if transparente else (*fondo, 255)
    img = Image.new("RGBA", (size * ss, size * ss), lienzo)
    d = ImageDraw.Draw(img)
    c = size * ss // 2
    r = int(size * ss * 0.26 * escala)
    _gota(d, c, c + int(r * 0.10), r, tinta)
    _cruz(d, c, c + int(r * 0.28), int(r * 0.85), int(r * 0.26),
          fondo if not transparente else (0, 0, 0, 0))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    # 1. Icono de la app (1024x1024, fondo rojo sólido — iOS no admite transparencia)
    _marca(1024, ROJO, BLANCO).save(AQUI / "icon.png")

    # 2. Icono adaptativo de Android: el sistema recorta a círculo/squircle, así
    #    que la marca va al 60% para no perder los bordes en la máscara.
    _marca(1024, ROJO, BLANCO, escala=0.60).save(AQUI / "adaptive-icon.png")

    # 3. Splash: marca centrada sobre fondo rojo (el resto lo pinta backgroundColor).
    splash = Image.new("RGBA", (1284, 2778), (*ROJO, 255))
    marca = _marca(560, ROJO, BLANCO)
    splash.paste(marca, ((1284 - 560) // 2, (2778 - 560) // 2), marca)
    splash.save(AQUI / "splash.png")

    # 4. Icono de notificación Android: silueta blanca sobre transparente
    #    (Android lo pinta de un color plano; cualquier color se descarta).
    _marca(96, ROJO_OSCURO, BLANCO, transparente=True).save(AQUI / "notification-icon.png")

    # 5. Favicon web
    _marca(48, ROJO, BLANCO).save(AQUI / "favicon.png")

    for f in ("icon.png", "adaptive-icon.png", "splash.png",
              "notification-icon.png", "favicon.png"):
        p = AQUI / f
        print(f"  {f:24} {Image.open(p).size!s:14} {p.stat().st_size / 1024:6.1f} KB")


if __name__ == "__main__":
    main()
