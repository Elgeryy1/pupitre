"""Leer y escribir CSV de personas. Lo que se exporta no puede ejecutarse como fórmula al abrirlo en una hoja de cálculo."""
import csv, io, unicodedata
from .almacen import Problema

PELIGRO = ("=", "+", "-", "@", "\t", "\r", "\n")
COLUMNAS = {"usuario": ("usuario", "username", "user", "login"), "nombre": ("nombre", "name", "nombre completo", "nombre y apellidos"), "apellidos": ("apellidos", "apellido", "surname", "last name", "cognoms"), "grupo": ("grupo", "group", "clase"),
            "secundarios": ("secundarios", "grupos secundarios", "secondary_groups"), "categoria": ("categoria", "category"),
            "rol": ("rol", "role", "tipo", "tipo de cuenta"), "activa": ("activa", "activo", "active")}
ROL = {"alumno": ("alumno", "alumna", "alumnado", "estudiante", "user"), "docente": ("docente", "profesor", "profesora", "profesorado", "advanced"),
       "gestor": ("gestor", "gestora", "gestion", "manager"), "admin": ("admin", "administrador", "administradora", "administracion")}
SOBRAN = ("ultimo_acceso", "creada")        # las exporta el portal, pero no se cargan
SI, NO = ("si", "s", "1", "true", "yes", "activa", "activo"), ("no", "n", "0", "false", "inactiva", "inactivo")


def llano(t):
    return " ".join("".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c)).lower().split())


def cual(tabla, valor):
    v = llano(valor)
    return next((k for k, alias in tabla.items() if v in alias), None)


def escribir(cabecera, filas):
    f = io.StringIO()
    w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    for fila in (cabecera, *filas):
        w.writerow([("'" + t if t.startswith(PELIGRO) else t) for t in ("" if x is None else str(x) for x in fila)])
    return "\ufeff" + f.getvalue()


def _lector(texto):
    texto = texto.lstrip("\ufeff").lstrip()
    primera = texto.splitlines()[0]
    return csv.reader(io.StringIO(texto), delimiter=max(";,\t", key=primera.count), strict=True)


def ignoradas(texto):
    """Títulos que no se entienden, de un texto que «leer» ya ha dado por bueno: quien lo sube tiene que saber que esa columna no cuenta."""
    return [x.strip()[:40] for x in next(_lector(texto)) if x.strip() and not cual(COLUMNAS, x) and llano(x) not in SOBRAN][:20]


def leer(texto, obligatorias, maximo=200):
    """[(línea, {columna: texto})]. Admite coma, punto y coma o tabulador, y nuestros propios CSV exportados."""
    if not isinstance(texto, str) or not texto.strip():
        raise Problema("El archivo está vacío.")
    if len(texto) > 200_000 or "\0" in texto:
        raise Problema("El archivo no es válido o es demasiado grande.")
    lector = _lector(texto)
    try:
        cab = [cual(COLUMNAS, x) for x in next(lector)]
        faltan = [c for c in obligatorias if c not in cab]
        if faltan:
            raise Problema(f"En la primera línea falta la columna «{faltan[0]}».")
        if len({c for c in cab if c}) != len([c for c in cab if c]):
            raise Problema("Hay columnas repetidas en la primera línea.")
        res = []
        for fila in lector:
            if not any(x.strip() for x in fila):
                continue
            if len(res) >= maximo:
                raise Problema(f"Como máximo, {maximo} personas por archivo. Divídelo en varios.")
            if any(x.strip() for x in fila[len(cab):]):
                raise Problema(f"En la línea {lector.line_num} hay más datos que columnas. Si un nombre lleva una coma, escríbelo entre comillas.")
            d = {}
            for c, x in zip(cab, fila):
                x = x.strip()
                if c:
                    d[c] = x[1:] if x[:1] == "'" and x[1:2] in ("=", "+", "-", "@") else x
            apellidos = d.pop("apellidos", "")
            if apellidos and d.get("nombre") and not llano(d["nombre"]).endswith(llano(apellidos)):
                d["nombre"] += " " + apellidos
            res.append((lector.line_num, d))
    except (csv.Error, StopIteration):
        raise Problema(f"No se entiende la línea {lector.line_num}. Revisa las comillas y los separadores.")
    if not res:
        raise Problema("El archivo no tiene ninguna persona.")
    return res
