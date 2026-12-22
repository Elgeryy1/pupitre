#!/usr/bin/env python3
"""Dibuja el logotipo de arranque (web/icono.svg + «Pupitre» en Montserrat) sobre negro. Solo hace falta si cambia la marca: necesita Pillow.
Uso: dibujar.py montserrat.woff2 logo.bmp [bootsplash.bmp]"""
import sys
from PIL import Image, ImageDraw, ImageFont

ICONO, HUECO, LETRA, E = 96, 27, 57, 8          # mismas proporciones que .logo en web/estilo.css (38 px de icono y letra de 22,4 px); E: sobremuestreo
NARANJA, CREMA = "#ec7144", "#fbf8ec"


def icono():
    """web/icono.svg, trazo a trazo, en una cuadrícula de 40×40."""
    k = ICONO * E / 40
    im = Image.new("RGB", (ICONO * E,) * 2); d = ImageDraw.Draw(im)
    caja = lambda x, y, x2, y2: [x * k, y * k, x2 * k - 1, y2 * k - 1]
    d.rounded_rectangle([0, 0, 40 * k - 1, 40 * k - 1], 11 * k, NARANJA)
    r = 1.7
    d.rounded_rectangle(caja(7 - r, 25 - r, 33 + r, 25 + r), r * k, CREMA)              # tablero
    for x in (11, 29):
        d.rounded_rectangle(caja(x - r, 25 - r, x + r, 33 + r), r * k, CREMA)           # patas
    d.rounded_rectangle(caja(13, 8, 30, 20), 2.5 * k, CREMA)                            # pantalla
    d.rectangle(caja(21.5 - r, 20 - .1, 21.5 + r, 24), CREMA)                           # pie
    return im.resize((ICONO, ICONO), Image.LANCZOS)


def logo(fuente):
    f = ImageFont.truetype(fuente, LETRA * E); f.set_variation_by_axes([750])
    x0, _, x1, _ = f.getbbox("Pupitre"); asc = f.getbbox("P")
    ancho = ICONO + HUECO + round((x1 - x0) / E); ancho += -ancho % 4                   # múltiplo de 4: filas sin relleno
    t = Image.new("RGB", (ancho * E, ICONO * E)); medio = (asc[1] + asc[3]) / 2
    ImageDraw.Draw(t).text(((ICONO + HUECO) * E - x0, ICONO * E / 2 - medio), "Pupitre", CREMA, f)
    im = t.resize((ancho, ICONO), Image.LANCZOS); im.paste(icono(), (0, 0))
    return im


im = logo(sys.argv[1]); im.save(sys.argv[2])                                            # BMP de 24 bits sin comprimir
if len(sys.argv) > 3:
    p = Image.new("RGB", (640, 480)); p.paste(im, ((640 - im.width) // 2, (480 - im.height) // 2)); p.save(sys.argv[3])
