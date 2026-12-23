"""Qué versión es esta y qué dejó escrito actualizar.sh. No importa nada del portal: también lo lee quien actualiza, antes de cambiar nada."""
import json, pathlib

VERSION = "0.9.0"
FECHA = "2026-12-22"
# Sube uno cada vez que cambien las tablas o sus columnas, o lo que significan: una versión anterior no abre una base con un número mayor.
# «pruebas/test_cuidado.py» avisa si se te olvida.
ESQUEMA = 5

VERSIONES = pathlib.Path(__file__).resolve().parents[2] / "versiones"


def ficha(carpeta=VERSIONES):
    """Para «Servidor» y la API: la que hay, desde cuándo, las guardadas y la última vez que se intentó cambiar."""
    def leer(n, vacio):
        try:
            return json.loads((carpeta / n).read_text("utf-8"))
        except (OSError, ValueError):
            return vacio
    h = leer("historial.json", [])
    guardadas = [leer(f"{d.name}/ficha.json", {}) for d in sorted(carpeta.glob("[!.]*"), reverse=True) if (d / "ficha.json").is_file()] if carpeta.is_dir() else []
    puesta = next((x["cuando"] for x in reversed(h) if x.get("a") == VERSION and x.get("bien")), None)
    return {"version": VERSION, "fecha": FECHA, "esquema": ESQUEMA, "instalada": puesta, "ultimo_cambio": h[-1] if h else None,
            "anteriores": [{"version": x.get("version", ""), "hasta": x.get("hasta")} for x in guardadas]}
