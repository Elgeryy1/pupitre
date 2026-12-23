"""Las mismas peticiones al azar, con semillas fijas, a Python y a Rust en modo solo: ningún 500 ni pánico en Rust y la misma respuesta y las mismas tablas.

    python3 tests/regresion_azar.py <pupitre>                                corta, la del repaso
    python3 tests/regresion_azar.py <pupitre> --largo 200 [--desde 1000]     muchas semillas: recoge todo y lo resume
    python3 tests/regresion_azar.py <pupitre> --semilla 7 [--ver]            una sola, para mirarla
"""
import asyncio
from collections import Counter
from contextlib import closing
import hashlib
import inspect
import json
import logging
import random
import re
import sqlite3
import sys
import time
from urllib.parse import quote, urlencode

import aiohttp
import estado_partes                    # calla los repasos de Python y siembra la base rica
from api_claves import clave, poner
from aula_solo import sesiones_de
from autonomo import inventario
from solo_base import Falso, portales, rust, web
import vdi.partes

logging.disable(logging.CRITICAL)


async def quieta(self):
    pass


# Los repasos periódicos de Python cambian tablas cuando les toca. Aquí solo cambian las cosas al pedirlas.
for nombre in vdi.partes.NOMBRES:
    __import__("vdi.partes." + nombre).partes.__dict__[nombre].Modulo.tarea = quieta

# ── Qué no se pide, y por qué ────────────────────────────────────────────────
DE_THIAGO = {"practicas", "examen", "moodle", "entregas"}
FUERA = {
    # Saldrían a la red o dejarían algo en marcha por su cuenta. Tienen sus propias pruebas.
    "POST /api/windows/controladores", "POST /api/cuidado/comprobar", "POST /api/cuidado/avisos/probar",
    "POST /api/acceso/correo/probar", "POST /api/acceso/proveedores/{prov}/probar", "POST /api/acceso/recuperar",
    "GET /api/acceso/ir/{prov}", "GET /api/acceso/vuelta/{prov}", "GET /api/acceso/fin", "POST /api/acceso/saml/{prov}",
    "GET /api/acceso/saml/{prov}/salida",
    # WebSocket
    "GET /api/escritorios/{id}/pantalla", "GET /api/escritorios/{id}/sonido", "GET /api/enlace/pantalla", "GET /api/enlace/sonido",
    "GET /api/escritorios/{id}/aula", "GET /api/aula/emision", "GET /api/entradas/{id}/rdp", "GET /api/entradas/clase/{puerto}",
}

# ── Quién pide ───────────────────────────────────────────────────────────────
CON_CUENTA = ("admin", "gestor", "docente", "alumno", "ajena", "libre", "codo", "suelto", "examinada", "vecino", "suplente")
CLAVES = tuple(f"{r}-{p}" for r in ("admin", "gestor", "docente", "alumno") for p in ("lectura", "asistente", "todo"))
QUIEN = ("admin",) * 8 + ("docente",) * 4 + ("gestor",) * 3 + CON_CUENTA + (None,) + CLAVES

# ── Con qué ──────────────────────────────────────────────────────────────────
ESCRITORIOS = ["e", "f", "g", "m", "s", "l", "b", "p", "o", "x", "y"]
PERSONAS = [1, 2, 3, 4, 4, 5, 6, 6, 7, 8, 9, 10, 11, 12, 13]
IDS = {"escritorio": ESCRITORIOS, "plantilla": ["base", "debian13xfce", "linux"], "despliegue": ["d1", "d2", "d3", "d4", "d5", "d6"],
       "tarea": ["de-doc", "de-admin", "borrador", "de-otra", "sin-autor"], "recurso": ["lic", "otro", "viejo", "suyo"],
       "numero": [1, 2, 3, 4, 5, 6, 8], "medio": ["iso", "virtio"]}
RARO_ID = ["nada", "99999", "aaaaaaaaaaaa", "..", "%2e%2e", "..%2fportal.db", "e%00", "0", "-1", "1.5", "%F0%9F%98%80", "x" * 300, "E"]
ACCIONES = ("encender apagar forzar reiniciar reset restaurar editar iniciar parar borrar reintentar recoger entregar repartir "
            "anadir quitar ocultar mostrar visible cancelar aprobar rechazar descargar nada").split()
PARAM = {"cid": ["general", "otra", "nada"], "prov": ["ldap", "oidc", "google", "nada"], "punto": ["doc", "man", "nada", "1"],
         "rol": ["alumno", "docente", "gestor", "admin"], "respuesta": ["aprobar", "rechazar", "nada"],
         "copia": ["nada", "2026-01-01_03-00", "..%2fx"], "aid": [1, 2, 3], "iid": [1, 2], "kid": [1, 2, 13], "mid": [1, 2],
         "puerto": [22, 8080], "n": [1, 2, 3, 4, 8, 50, 100], "pid": PERSONAS, "escritorio": ESCRITORIOS}
QUE = {"/api/recursos/": ["redes", "usos", "limites"], "/api/acceso/": ["local", "condiciones", "correo", "mantenimiento", "direccion", "sesion", "claves", "correo_obligatorio", "nada"]}

GRUPO = {"con": "grupo", "valor": "general/A"}
PIEZA = {"nombre": "Aula", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "aislada"}
AMBITO = [{"tipo": "grupo", "valor": "general/A"}, {"tipo": "grupo", "valor": "general/B"}, {"tipo": "despliegue", "valor": "d1"}, {"tipo": "grupo", "valor": "otra/B"}]
# Valores que valen para cada campo. Las direcciones, siempre locales o imposibles: nada sale a la red.
VALOR = {
    "nombre": ["Uno", "Dos", "Aula 1", "A", "B", "Nuevo"], "titulo": ["Taller", "Uno"], "detalle": ["", "Para hoy"], "texto": ["Hola", "Reglas"],
    "usuario": ["nuevo", "otra", "ana", "jefa", "alumno", "propio"], "clave": ["una clave larga", "otra contraseña larga", "1234"], "actual": ["una clave larga"],
    "nueva": ["otra contraseña larga"], "codigo": ["0000-0000-0000-0000"], "rol": ["alumno", "docente", "gestor", "admin"],
    "categoria": ["general", "otra", ""], "grupo": ["A", "B", "S", "", "C"], "grupos": [["A"], ["A", "B"]], "nombres": [["Ana Pérez"], ["Luis", "Marta"]],
    "dueno": PERSONAS, "persona": PERSONAS, "personas": [[4], [4, 6]], "quien": PERSONAS, "de": PERSONAS, "a": PERSONAS,
    "ids": [[1], [2, 3], [4, 6], ["e", "f"]], "plantilla": ["base", "debian13xfce", "linux"], "escritorio": ESCRITORIOS, "escritorios": [["e"], ["e", "f"]],
    "ram": [1024, 2048, 4096], "cpu": [1, 2, 4], "red": ["internet", "aislada", "grupo", "personal", 1], "encender": [True, False],
    "so": ["linux", "windows", "otro"], "disco": [20, 40], "disco_gb": [20, 40], "disco2_gb": [0, 20], "gib": [30, 64], "medio": [None, "iso"],
    "firmware": ["bios", "uefi"], "tpm": [True, False], "medios": [["iso"], []], "activa": [True, False], "activo": [True, False],
    "visible": [True, False], "restaurable": [True, False], "pedir": [True, False], "si": [True, False], "encendido": [True, False],
    "para": [[GRUPO], [{"con": "persona", "valor": 4}]], "piezas": [[PIEZA], [PIEZA, {**PIEZA, "nombre": "Dos"}]], "con": ["grupo", "persona", "todos", "categoria", "rol", "sin"],
    "valor": ["general/A", "general/B", "otra/B", 4, "alumno", "general"], "compartida": [[{"con": "todos", "valor": ""}], [GRUPO], []],
    "ambito": AMBITO, "tipo": ["grupo", "persona", "despliegue", "categoria", "global", "escritorio", "smb", "nfs", "disco", "ldap", "oidc", "google"],
    "objeto": ["e", "general", "d1", "4"], "destinos": [["alumno"], ["general"], []], "donde": ["portal", "entrada", "todos"], "tono": ["info", "aviso", "error"],
    "enlace": ["", "https://127.0.0.1:9/x"], "url": ["https://127.0.0.1:9/a.iso", "ftp://x", ""], "servidor": ["127.0.0.1"], "uri": ["ldap://127.0.0.1:9"],
    "emisor": ["https://127.0.0.1:9"], "direccion": ["https://pupitre.example.test", ""], "puerto": [22, 80, 8080, 9], "cifrado": ["ninguno", "tls", "starttls"],
    "desde": ["", "2027-01-04T10:00", 0, 1800000000], "hasta": ["", "2027-01-04T12:00", 1800003600], "empieza": [1800000000, "2027-01-04T10:00"],
    "fin": [1800003600, "2027-01-04T12:00"], "inicio": [1800000000], "caduca": [None, 1, 24, 1900000000], "dias": [[0], [0, 2], 1, 30], "horas": [0, 24, 168],
    "hora": ["03:00", "10:30"], "hora_fin": ["12:00"], "minutos": [10, 60], "repetir": [1, 4], "semanas": [1, 4], "fecha": ["2027-01-04"], "fechas": [["2027-01-03"]],
    "maximo": [1, 5, 100], "tope": [1, 5], "conservar": [1, 7], "cada": ["dia", "semana"], "dia": [0, 3], "carpeta": ["", "/nonexistent-pupitre", "relativa", "docs"],
    "confirma": [True, "e"], "crear": [True, False], "csv": ["nombre,usuario,grupo\nEva,eva,A\n", "usuario;rol\nnuevo;alumno\n", "﻿", ""],
    "accion": ["encender", "apagar", "borrar", "activar", "desactivar", "claves", "grupo", "categoria", "rol", "iniciar", "parar"],
    "nuevo": ["C", "Nuevo"], "destino": ["B", "general", "otra"], "grupo_nuevo": ["C"], "heredero": PERSONAS, "docentes": [[3], []], "secundarios": [["S"], []],
    "docencia": [["A"], []], "limite": [0, 1, 10], "cuota": [{}, {"escritorios": 1}], "escritorios_max": [1], "plantillas": [1, 3], "ram_max": [4096],
    "apagar_tras": [0, 60], "tras": [0, 60], "inactivo": [0, 30], "auto": ["", "dia", "semana"], "puntos": [{"maximo": 3, "auto": ""}], "categorias": [{"general": 24}],
    "disco_maximo": [200], "version": [1, 2], "idioma": ["es", "ca", "en"], "so_pide": ["linux"], "visores": [["navegador"], ["navegador", "rdp"]],
    "pantallas": [1, 2], "portapapeles": [True, False], "usb": [True, False], "permite": [{}], "ficha": ["nada", "x" * 43], "orden": ["ls", "echo hola"],
    "pide": ["encender", "volver", "ordenes", "repartir", "clase"], "peticion": ["encender", "volver"], "motivo": ["Porque sí"], "comando": ["ls"],
    "ordenes": [["ls"]], "segundos": [5, 60], "lista": [["e"]], "n": [1], "id": ["lic", "iso", "nuevo1"], "puntos_max": [3], "reparto": [True], "recoge": [True],
    "ruta": ["/api/x"], "permiso": ["lectura", "asistente", "todo"], "correo": ["ana@127.0.0.1", ""], "version_pide": [1], "visto": [True], "saltar": [True, False],
    "estrenar": [True], "global": [False, True], "pedida": [True], "so_nombre": ["linux"], "maquinas": [["e"]], "leidos": [[100]], "mensaje": ["Hola"], "quitar": [True],
}
# Campos que el código lee sin nombrarlos así en la función que atiende la ruta
MAS = {"/api/despliegues": ["nombre", "detalle", "para", "piezas"], "/api/escritorios": ["nombre", "dueno", "plantilla", "ram", "cpu", "red", "encender", "medio", "so", "disco_gb"],
       "/api/clase": ["grupo", "nombres", "plantilla", "ram", "cpu", "red", "encender"], "/api/personas": ["usuario", "nombre", "grupo", "rol", "categoria"],
       "/api/reservas": ["tipo", "objeto", "desde", "hasta", "repetir", "titulo", "ambito", "ram", "cpu", "escritorios"], "/api/horarios": ["ambito", "objeto", "dias", "inicio", "fin", "hora", "hora_fin"],
       "/api/reglas": ["ambito", "objeto", "valor", "desde", "hasta"], "/api/recursos": ["id", "nombre", "detalle", "tope", "compartida", "activo"], "/api/redes": ["nombre", "rango", "dhcp", "escritorio", "con", "valor"],
       "/api/tareas": ["titulo", "detalle", "carpeta", "limite", "recoge", "despliegue", "escritorios"], "/api/equipos": ["ram", "cpu", "red", "nombre", "apagar_tras", "detalle", "dueno"],
       "/api/aula": ["ambito", "activo", "texto", "escritorio"], "/api/mensajes": ["para", "texto", "ambito"], "/api/asistente/peticiones": ["pide", "escritorio", "escritorios", "motivo", "ordenes"],
       "/api/acceso/proveedores": ["tipo", "nombre", "activo", "url", "servidor", "emisor"], "/api/acceso/inscripciones": ["categoria", "grupo", "rol", "dias", "maximo"]}
# Para que desde el principio haya de todo. Se piden tal cual.
PRELUDIO = [("admin", "POST", r, d) for r, d in (
    ("categorias", {"nombre": "Tercera", "detalle": ""}), ("grupos", {"categoria": "general", "nombre": "C", "detalle": ""}),
    ("acceso/avisos", {"donde": "portal", "titulo": "Aviso", "texto": "Hola", "tono": "info", "enlace": "", "desde": "", "hasta": "", "destinos": []}),
    ("acceso/inscripciones", {"categoria": "general", "grupo": "A", "rol": "alumno", "dias": 5, "maximo": 3}),
    ("reglas", {"ambito": "categoria", "objeto": "general", "desde": "08:00", "hasta": "20:00", "tipo": "ram", "valor": 8192}),
    ("recursos", {"id": "r1", "nombre": "Recurso", "detalle": "", "tope": 2, "compartida": [{"con": "todos", "valor": ""}], "activo": True}),
    ("redes", {"nombre": "Red nueva", "grupo": "A", "categoria": "general"}), ("conservacion", {"dias": 30}),
    ("acceso/claves", {"nombre": "Mi clave", "dias": 30, "permiso": "todo"}))]


def campos_de(f, clase, vistos):
    """Las palabras entre comillas de quien atiende la ruta y de lo que llama, que sean nombres de campo conocidos."""
    f = inspect.unwrap(f)
    if f in vistos or len(vistos) > 8:
        return set()
    vistos.add(f)
    try:
        t = inspect.getsource(f)
    except (OSError, TypeError):
        return set()
    res = {x for x in re.findall(r"[\"'](\w+)[\"']", t) if x in VALOR}
    for n in re.findall(r"self\.(\w+)\(", t):
        if clase and inspect.isfunction(g := getattr(clase, n, None)):
            res |= campos_de(g, clase, vistos)
    return res


def rutas():
    """(método, ruta, campos) de todo lo que atiende el portal de Python."""
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        app = web.montar(t, Falso())
        try:
            partes = dict((r, p) for p, r in inventario(app))
            res = []
            for x in app.router.routes():
                if x.method == "HEAD" or not x.resource or not x.resource.canonical.startswith("/api/"):
                    continue
                m, r = x.method, x.resource.canonical
                if partes[m, r] in DE_THIAGO or f"{m} {r}" in FUERA:
                    continue
                due = getattr(inspect.unwrap(x.handler), "__self__", None)
                due = due if due is not None else getattr(x.handler, "__self__", None)
                c = campos_de(x.handler, type(due) if due is not None else None, set())
                if m == "POST":
                    for prefijo, mas in MAS.items():
                        if r == prefijo or r.startswith(prefijo + "/") and r.count("/") <= 3 and prefijo != "/api/escritorios":
                            c |= set(mas)
                res.append((m, r, sorted(c)))
            return sorted(res)
        finally:
            app[web.PORTAL].a.db.close()


def familia(r):
    for trozo, f in (("plantillas", "plantilla"), ("medios", "medio"), ("despliegues", "despliegue"), ("tareas", "tarea"),
                     ("redes", "numero"), ("reservas", "numero"), ("recados", "numero"), ("reglas", "numero"), ("horarios", "numero")):
        if r.startswith("/api/" + trozo + "/"):
            return f
    return "recurso" if re.match(r"/api/recursos/\{id", r) else "escritorio"


# ── Cuerpos ──────────────────────────────────────────────────────────────────
def otra_cosa(z):
    return z.choice((None, True, False, 0, 1, -1, 2**31, 2**53 + 1, 2**63, 2**64, 10**30, -10**30, 1.5, -0.0, 1024.0, 1e308,
                     "", " ", "a" * 5000, "ñ" * 201, "a\x00b", "a\nb", "\x1b[31m", "a‮b", "a​b", "😀" * 60, "ﷺ", "İ", "../../etc/passwd", "4", "04", "١",
                     "' OR 1=1--", "<script>", [], {}, [[]], [None], [1] * 500, [[[[[[[[1]]]]]]]], {"a": {"b": []}}, ["e", "e"], {"tipo": None}))


def cuerpo(z, campos):
    """El texto de un cuerpo: válido, estropeado o ni siquiera un objeto."""
    d = {k: z.choice(VALOR[k]) for k in campos if k in VALOR and z.random() < .93}
    que = z.random()
    if que < .55:
        pass
    elif que < .80 and d:
        for k in z.sample(sorted(d), z.randint(1, min(2, len(d)))):
            y = z.random()
            if y < .2:
                del d[k]
            elif y < .3 and isinstance(d[k], (dict, list)) and d[k]:
                v = json.loads(json.dumps(d[k]))
                en = v[0] if isinstance(v, list) else v
                if isinstance(en, dict) and en:
                    en[z.choice(sorted(en))] = otra_cosa(z)
                else:
                    v = v + [otra_cosa(z)]
                d[k] = v
            else:
                d[k] = otra_cosa(z)
    elif que < .88:
        d[z.choice(sorted(VALOR))] = otra_cosa(z)
        d["de_mas"] = otra_cosa(z)
    elif que < .93:
        return z.choice(("", "{", "[]", "[1]", "null", "1", '"a"', "true", '{"a":1,}', '{"nombre":NaN}', '{"ram":Infinity}', '{"texto":"\\ud800"}',
                         "[" * 3000 + "]" * 3000, '{"a":' + "[" * 200 + "]" * 200 + "}", "﻿{}", "{}" + " " * 10))
    elif que < .96 and d:
        k = z.choice(sorted(d))             # claves repetidas: manda la última
        return json.dumps(d)[:-1] + f",{json.dumps(k)}:{json.dumps(z.choice((otra_cosa(z), z.choice(VALOR[k]))))}}}"
    elif que < .965:
        return json.dumps({**d, "relleno": "x" * 270000})
    else:
        d = {}
    return json.dumps(d, ensure_ascii=z.random() < .5)


# ── La secuencia ─────────────────────────────────────────────────────────────
def peticion(z, rutas_, probables):
    m, ruta, campos = z.choice(rutas_)
    quien = z.choice(QUIEN)

    def pon(c):
        n = c[1].split(":")[0]
        if z.random() < .1:
            return str(z.choice(RARO_ID))
        if n == "accion":
            return z.choice(ACCIONES)
        if n == "que":
            return z.choice(next((v for k, v in QUE.items() if ruta.startswith(k)), ["sesion"]))
        if n == "id":
            return str(z.choice(IDS[familia(ruta)]))
        return str(z.choice(PARAM.get(n, ["1"])))
    camino = re.sub(r"{(\w+)[^}]*(?:}[^}/]*)*}", pon, ruta)[len("/api/"):]
    datos = None
    if m == "POST":
        datos = cuerpo(z, campos)
    elif m == "PUT":
        datos = "bytes:" + z.choice(("", "hola", "PK\x05\x06" + "\x00" * 18, "\x89PNG\r\n\x1a\n" + "x" * 20, "a" * 70000))
        if z.random() < .8:
            camino += "?" + urlencode({"nombre": z.choice(("a.txt", "../a", "a/b", "", "x" * 300, "ñ.iso", "a\x00", "CON")), "desde": z.choice((0, 0, 5, -1, "x"))})
    elif m == "GET" and campos and z.random() < .35:
        k = z.choice(campos)
        camino += "?" + urlencode({k: z.choice((z.choice(VALOR[k]), otra_cosa(z)))})[:500]
    cab = None
    if z.random() < .03:
        cab = z.choice((("Origin", "http://otro.test"), ("Origin", None), ("Sec-Fetch-Site", "cross-site"), ("Content-Type", "text/plain"), ("X-Pupitre-Sesion", "distinta")))
    return (quien, m, camino, datos, cab, ruta)


def secuencia(semilla, todas, pasos):
    z = random.Random(semilla)
    # Cada tanda se centra en unas cuantas partes, para que lo creado se vuelva a tocar
    partes = sorted({r.split("/")[2] for _, r, _ in todas})
    foco = set(z.sample(partes, 4))
    cerca = [x for x in todas if x[1].split("/")[2] in foco]
    res = []
    for _ in range(pasos):
        res.append(peticion(z, cerca if z.random() < .75 else todas, None))
    return [(q, m, r, None if d is None else json.dumps(d), None, "/api/" + r) for q, m, r, d in PRELUDIO] + res


# ── Los dos portales ─────────────────────────────────────────────────────────
class Motor(estado_partes.Motor):
    def __init__(self):
        super().__init__()
        self.nuevo("vdi-doc")
        self.nuevo("vdi-man")


def sembrar(a):
    estado_partes.sembrar(a)
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,quien,disco) VALUES('doc','e','Docente','vdi-doc',30,'mano',2,20),('man','f','Mío','vdi-man',40,'mano',4,20)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('t','Tirado',4,4,'base','t','vdi-t',1024,1,'aislada','papelera',0)")
    a.hacer("INSERT INTO papelera VALUES(1,'escritorio','t','Tirado',4,4,'Alumno',1,4000000000,'base')")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('linux','Linux','vdi-base','lista',1,3)")
    a.hacer("INSERT INTO proveedores VALUES('ldap','ldap','Directorio',0,'{}',1)")


class Par:
    def __init__(self, cliente):
        self.cliente = cliente

    async def pedir(self, lado, p):
        quien, metodo, camino, datos, cab, _ = p
        url = self.urls[lado]
        h = {}
        if quien in CLAVES:
            h["Authorization"] = "Bearer " + clave(quien)
        else:
            h["Origin"] = url
            if quien:
                h["Cookie"] = "vdi_sesion=" + self.sesiones[quien]
        if datos is not None:
            h["Content-Type"] = "application/json"
        if cab:
            if cab[1] is None:
                h.pop(cab[0], None)
            else:
                h[cab[0]] = cab[1]
        for py, rs in self.ids.items() if lado else ():
            camino, datos = camino.replace(rs, py), datos and datos.replace(rs, py)
        cuerpo_ = None if datos is None else datos[6:].encode("latin-1") if datos.startswith("bytes:") else datos.encode("utf-8", "surrogatepass")
        async with self.cliente.request(metodo, url + "/api/" + camino, headers=h, data=cuerpo_, allow_redirects=False,
                                        skip_auto_headers=("Content-Type",), timeout=aiohttp.ClientTimeout(total=20)) as r:
            cabeceras = {k: r.headers.getall(k, []) for k in (*web.CABECERAS, "Content-Type", "Cache-Control", "Set-Cookie", "Location", "Content-Disposition")}
            b = await r.read()
            if r.content_type == "application/json" and b:
                return r.status, cabeceras, json.loads(b)
            return r.status, cabeceras, b if r.status < 400 else b.decode(errors="replace")

    async def quieto(self):
        """Python termina algunas cosas después de responder."""
        for _ in range(300):
            self.a.clase.seguir_borrando()
            if not self.a.servicio.ocupados and not self.a.uno(f"SELECT 1 FROM escritorios WHERE estado IN{estado_partes.DE_PASO} AND estado<>'esperando'"):
                return
            await asyncio.sleep(.01)


AZAR = re.compile(r"(?<![0-9A-Za-z])(?:[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-f]{8}|[0-9a-f]{12}|[0-9a-f]{16,64}|[A-Za-z0-9_-]{43})(?![0-9A-Za-z])")
SECRETOS = {"clave", "codigo", "ficha", "token", "marca", "senal", "secreto", "final", "enlace", "url"}


def distintos(py, rs, ids, camino=()):
    """En qué se diferencian dos respuestas. `ids` apunta a qué equivale en Rust cada identificador al azar de Python."""
    k = camino[-1] if camino else ""
    if isinstance(py, dict) and isinstance(rs, dict):
        res = []
        ajenas = estado_partes.AJENAS["portal"] if not camino else estado_partes.AJENAS["escritorios"] if len(camino) == 2 and camino[0] == "escritorios" else ()
        if len(camino) == 2 and camino[0] == "escritorios" and py.get("dentro") == [] and "dentro" not in rs:
            py = {x: y for x, y in py.items() if x not in ("dentro", "en_uso")}
        for x in sorted(py.keys() | rs.keys()):
            if x in py and x in rs:
                res += distintos(py[x], rs[x], ids, (*camino, x))
            elif x not in ajenas:
                res.append(((*camino, x), "solo Python" if x in py else "solo Rust", py.get(x, rs.get(x))))
        return res
    if isinstance(py, list) and isinstance(rs, list):
        if len(py) != len(rs):
            return [((*camino, "largo"), py, rs)]
        if k in ("para", "codocentes", "recursos", "grupos", "docencia"):
            py, rs = (sorted(v, key=lambda x: json.dumps(x, sort_keys=True)) for v in (py, rs))
        return [d for n, (x, y) in enumerate(zip(py, rs)) for d in distintos(x, y, ids, (*camino, n))]
    if type(py) in (int, float) and type(rs) in (int, float):
        if py > 10**9 and abs(py - rs) < 90 or py == rs and type(py) == type(rs):
            return []
        return [] if k in ("quedan", "restan", "faltan", "segundos", "espera", "queda", "hace") and abs(py - rs) < 3 else [(camino, py, rs)]
    if type(py) != type(rs):
        return [(camino, py, rs)]
    if py == rs:
        return []
    if isinstance(py, str):
        a, b = AZAR.findall(py), AZAR.findall(rs)
        if a and len(a) == len(b):
            for x, y in zip(a, b):
                if x != y and len(x) == len(y):
                    ids.setdefault(x, y)
            if AZAR.sub("#", py) == AZAR.sub("#", rs) and all(ids.get(x, x) == y or x == y for x, y in zip(a, b)):
                return []
        if k in SECRETOS or k == "clave" and len(py) == len(rs):
            return []
        if re.sub(r"\d\d:\d\d(:\d\d)?", "#", py) == re.sub(r"\d\d:\d\d(:\d\d)?", "#", rs):
            return []
    return [(camino, py, rs)]


def sin_fechas(v):
    return [re.sub(r"=[^;]{20,}", "=#", re.sub(r"(expires|Max-Age)=[^;]+", r"\1=#", x)) for x in v]


def diferencia(p, py, rs, ids):
    """None si las dos respuestas dicen lo mismo."""
    if py[0] != rs[0]:
        return "código"
    for k in py[1]:
        a, b = py[1][k], rs[1][k]
        if k == "Set-Cookie":
            a, b = sin_fechas(a), sin_fechas(b)
        if k == "Content-Type":
            a, b = ([x.replace(" ", "").lower() for x in v] for v in (a, b))
        if a != b:
            return f"cabecera {k}: {a} / {b}"
    a, b = py[2], rs[2]
    if p[2].startswith("servidor") and py[0] == 200:        # con el motor falso cada uno cuenta su máquina
        return None
    if isinstance(a, (dict, list)):
        if isinstance(a, dict) and "error" in a and py[0] == 429:
            a, b = ({**x, "error": re.sub(r"\d+", "#", x["error"])} for x in (a, b))
        d = distintos(a, b, ids)
        return None if not d else "datos " + "; ".join(f"{'.'.join(map(str, c))}: {str(x)[:80]} / {str(y)[:80]}" for c, x, y in d[:4])
    if py[0] >= 400 or any(x in "".join(py[1]["Content-Type"]) for x in ("image", "zip")):
        return None
    return None if a == b else f"cuerpo {len(a)} / {len(b)}: {a[:80]!r} / {b[:80]!r}"


def conocida(p, py, rs):
    """Las «Diferencias con Python» de ESTADO.md que se pueden dar aquí. Cada una, a propósito."""
    quien, metodo, camino, datos = p[:4]
    e = rs[2].get("error", "") if isinstance(rs[2], dict) else ""
    dp = py[2].get("error", "") if isinstance(py[2], dict) else ""
    llave = quien in CLAVES
    # Con clave de API, cambiar la contraseña propia o ver como otra persona no se puede
    if llave and rs[0] == 403 and (camino == "clave" or camino.endswith("/ver-como")):
        return True
    # Sin cuerpo válido y con algo que no existe, Rust puede decir 400 donde Python dice 404 (y al revés según quién mire antes)
    if rs[0] == 400 and e == "Petición no válida." and py[0] in (403, 404, 409, 415) and datos is not None:
        return True
    # NaN, Infinity, sustitutos sueltos o demasiados niveles no son JSON para Rust
    if rs[0] == 400 and datos and (re.search(r"NaN|Infinity|\\ud[89a-f]", datos) or datos.count("[") > 100 or datos.startswith("﻿")):
        return True
    # Los números de equipo tienen que ser enteros
    if camino.startswith("equipos/") and rs[0] == 400 and datos and re.search(r"true|false|\d\.\d|e\+", datos):
        return True
    # Despliegues: el mantenimiento se mira antes y los datos de tipo raro dan 400
    if camino.startswith("despliegues") and rs[0] == 400 and py[0] in (500, 404, 409, 503):
        return True
    # Una reserva en el año 1
    if camino.startswith("reservas") and rs[0] == 400 and py[0] == 500:
        return True
    return False


TABLAS_FUERA = {"sesiones", "accesos", "muestras", "conexiones", "problemas", "plazos", "suplencias", "sqlite_sequence", "usos"}


def filas(db, tabla, ids):
    res = []
    for f in db.execute(f"SELECT * FROM {tabla}"):
        fila = []
        for k, v in zip((c[1] for c in db.execute(f"PRAGMA table_info({tabla})").fetchall()), f):
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 10**9:
                v = "hora"
            elif isinstance(v, str):
                v = "cifrada" if v.startswith(("scrypt", "pbkdf2")) else AZAR.sub("#", re.sub(r"\d{9,}\.\d+", "hora", v))
            elif k in SECRETOS and isinstance(v, bytes):
                v = "#"
            if tabla == "claves_api" and k == "final" or tabla == "ajustes" and f[0] in ("sello_equipos", "copias_ultima", "moodle_secreto"):
                v = "#"
            fila.append(v)
        res.append(tuple(fila))
    return sorted(res, key=repr)


def tablas(a, datos):
    res = []
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        nombres = [x for x, in a.db.execute("SELECT name FROM sqlite_master WHERE type='table'") if x not in TABLAS_FUERA]
        for t in nombres:
            py, rs = filas(a.db, t, None), filas(db, t, None)
            if py != rs:
                res.append((t, [x for x in py if x not in rs][:3], [x for x in rs if x not in py][:3], len(py), len(rs)))
    return res


class Tanda:
    def __init__(self):
        self.hallazgos, self.cuenta, self.pendientes = [], Counter(), set()

    async def correr(self, cliente, pasos, ver=False, mirar_tablas=True):
        """Devuelve [(firma, paso, texto)] de una secuencia sobre dos bases recién sembradas."""
        x, extra, hallazgos = Par(cliente), {}, []
        motor = Motor()
        motor.carpeta = None

        def inicio(a):
            sembrar(a)
            a.crear_persona("vecino", "Vecino", "", "docente", categoria="otra", cifrada="externa$$")        # 11
            a.crear_persona("propio", "Propio", "A", "alumno", "una clave larga")                            # 12
            a.hacer("UPDATE personas SET cambiar=0 WHERE usuario='propio'")
            sesiones_de(a, extra)
            extra["vecino"] = a.abrir_sesion(11)
            extra["suplente"] = a.abrir_sesion(4)
            a.hacer("INSERT INTO suplencias VALUES(?,1,'x')", hashlib.sha256(extra["suplente"].encode()).hexdigest())
            for quien in CLAVES:
                poner(a, quien, ("admin", "gestor", "docente", "alumno").index(quien.split("-")[0]) + 1, quien.split("-")[1])
            motor.vivos |= {v["uuid"] for v in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'")}
        async with portales(inicio, motor) as (a, original, datos, sesiones):
            sesiones.update(extra)
            motor.carpeta = datos.parent / "pantallas"
            x.a, x.sesiones, x.ids = a, sesiones, {}
            proceso = await asyncio.create_subprocess_exec(sys.argv[1], env={**__import__("os").environ, "VDI_PUERTO": "0", "VDI_ESCUCHA": "127.0.0.1",
                "VDI_DATOS": str(datos), "PUPITRE_MODO": "solo", "PUPITRE_PUERTO_PYTHON": "0"}, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            errores = bytearray()

            async def leer():
                while linea := await proceso.stderr.read(4096):
                    errores.extend(linea)
            lector = asyncio.create_task(leer())
            n, p = -1, None
            try:
                linea = (await asyncio.wait_for(proceso.stdout.readline(), 20)).decode().strip()
                assert linea.startswith("Pupitre en "), (linea, errores)
                x.urls = (original, linea.removeprefix("Pupitre en "))
                for n, p in enumerate(pasos):
                    quien, metodo, camino, datos_, cab, ruta = p
                    if (metodo, ruta) in self.pendientes:
                        continue
                    rs = await x.pedir(1, p)
                    if rs[0] == 501:        # lo que Rust aún no hace no se prueba en Python: podría hacerlo de verdad
                        self.pendientes.add((metodo, ruta))
                        continue
                    py = await x.pedir(0, p)
                    await x.quieto()
                    self.cuenta[metodo, ruta, rs[0] // 100] += 1
                    dif = diferencia(p, py, rs, x.ids)
                    if ver:
                        print(n, quien, metodo, camino, (datos_ or "")[:200], "→", py[0], rs[0], str(rs[2])[:150], dif or "")
                    tipo = "500" if rs[0] == 500 else None
                    if dif and not tipo:
                        if conocida(p, py, rs):
                            dif = None
                        else:
                            tipo = "Python 500" if py[0] == 500 else "diferencia"
                    if tipo:
                        dice = [(v[2].get("error", "") if isinstance(v[2], dict) else str(v[2])[:60]) for v in (py, rs)]
                        firma = (tipo, metodo, ruta, py[0], rs[0], re.sub(r"\d+", "#", " | ".join(dice)), "" if py[0] != rs[0] else re.sub(r"[\d#].*", "", dif or "")[:60])
                        hallazgos.append((firma, n, f"{quien} {metodo} {camino} {(datos_ or '')[:400]!r}\n      Python {py[0]} {str(py[2])[:300]}\n      Rust   {rs[0]} {str(rs[2])[:300]}\n      {dif or ''}"))
                    # Si una orden solo ha salido bien en un lado, las bases ya no son iguales: aquí se acaba la tanda.
                    if metodo != "GET" and (py[0] < 300) != (rs[0] < 300):
                        mirar_tablas = False
                        break
                await asyncio.sleep(.05)
                await x.quieto()
            except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError) as err:
                hallazgos.append((("sin respuesta", p and p[1], p and p[5], 0, 0, type(err).__name__, ""), n, str(p)[:500]))
                mirar_tablas = False
            finally:
                if proceso.returncode is None:
                    proceso.terminate()
                await asyncio.wait_for(proceso.wait(), 30)
                await lector
            if b"panicked" in errores:
                hallazgos.append((("pánico", "", "", 0, 0, errores.decode(errors="replace").split("panicked")[1][:200], ""), n, errores.decode(errors="replace")[-600:]))
            if mirar_tablas:
                for t, py_, rs_, a_, b_ in tablas(a, datos):
                    hallazgos.append((("tablas", "", t, 0, 0, "", ""), len(pasos) - 1, f"{t}: {a_} y {b_} filas. Solo Python {py_}. Solo Rust {rs_}"))
        return hallazgos


async def reducir(tanda, cliente, pasos, firma, hasta, tope=60):
    """La secuencia más corta que sigue dando el mismo fallo, quitando trozos cada vez más pequeños."""
    pasos = pasos[:hasta + 1]
    trozo, veces = max(1, len(pasos) // 2), 0
    while veces < tope:
        i, quitado = 0, False
        while i < len(pasos) and veces < tope:
            menos = pasos[:i] + pasos[i + trozo:]
            veces += 1
            if menos and any(h[0] == firma for h in await tanda.correr(cliente, menos)):
                pasos, quitado = menos, True
            else:
                i += trozo
        if trozo == 1 and not quitado:
            break
        trozo = max(1, trozo // 2)
    return pasos


def escrito(pasos):
    return "\n".join(f"    {q} {m} {r} {(d or '')[:300]!r} {c or ''}" for q, m, r, d, c, _ in pasos)


def opcion(nombre, si_no=None):
    return int(sys.argv[sys.argv.index(nombre) + 1]) if nombre in sys.argv else si_no


async def principal():
    todas, pasos = rutas(), opcion("--pasos", 120)
    assert len(todas) > 230, len(todas)
    tanda, t0 = Tanda(), time.monotonic()
    largo, una = opcion("--largo"), opcion("--semilla")
    semillas = [una] if una is not None else range(opcion("--desde", 1), opcion("--desde", 1) + (largo or 10**6))
    vistos = {}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        hechas = 0
        for semilla in semillas:
            s = secuencia(semilla, todas, pasos)
            h = await tanda.correr(cliente, s, ver="--ver" in sys.argv)
            hechas += 1
            for firma, n, texto in h:
                if firma not in vistos:
                    vistos[firma] = [0, semilla, n, texto]
                vistos[firma][0] += 1
            graves = [v for v in h if v[0][0] != "Python 500"]
            if graves and not largo and una is None:
                firma, n, texto = graves[0]
                corta = await reducir(tanda, cliente, s, firma, n)
                raise AssertionError(f"Semilla {semilla}, paso {n}: {firma}\n{texto}\nSecuencia mínima:\n{escrito(corta)}")
            if not largo and una is None and (time.monotonic() - t0 > 30 or hechas >= 24):
                break
        if largo or una is not None:
            for firma, (veces, semilla, n, texto) in sorted(vistos.items(), key=str):
                print(f"\n### {firma}  ×{veces}  (semilla {semilla}, paso {n})\n    {texto}")
                if "--reducir" in sys.argv:
                    print(escrito(await reducir(tanda, cliente, secuencia(semilla, todas, pasos), firma, n)))
    peticiones = sum(tanda.cuenta.values())
    tocadas = {(m, r) for m, r, _ in tanda.cuenta}
    bien = {(m, r) for m, r, c in tanda.cuenta if c == 2}
    print(f"\nAl azar: {hechas} semillas, {peticiones} peticiones a cada portal, {len(tocadas)} rutas de {len(todas)}, {len(bien)} con alguna respuesta 2xx, "
          f"{len(tanda.pendientes)} sin hacer en Rust, {len(vistos)} hallazgos distintos, {time.monotonic() - t0:.0f} s")
    if "--rutas" in sys.argv:
        print("Sin ningún 2xx:", *sorted(f"{m} {r}" for m, r, _ in todas if (m, r) not in bien and (m, r) not in tanda.pendientes), sep="\n  ")
        print("Sin hacer en Rust:", *sorted(f"{m} {r}" for m, r in tanda.pendientes), sep="\n  ")


if __name__ == "__main__":
    asyncio.run(principal())
