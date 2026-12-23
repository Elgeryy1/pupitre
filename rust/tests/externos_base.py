"""Dos portales, uno de cada, con sus propios navegadores y el mismo proveedor de acceso simulado. Se compara lo que se ve y lo que se guarda."""
import base64
from contextlib import asynccontextmanager, closing
import html
import json
import re
import sqlite3
import urllib.parse

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from yarl import URL

from cambiar_correo import CLAVE
from guardar_proveedor import con_secretos
from solo_base import rust
from vdi import web

AL_AZAR = {"state", "nonce", "code_challenge", "code", "RelayState", "SAMLRequest", "SAMLResponse", "Signature", "f"}
CABECERAS = (*web.CABECERAS, "Content-Type", "Cache-Control")


class Navegador:
    def __init__(self, base, sesion=None):
        self.base = base
        self.s = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), timeout=aiohttp.ClientTimeout(total=20))
        if sesion:
            self.poner("vdi_sesion", sesion)

    def poner(self, nombre, valor):
        self.s.cookie_jar.update_cookies({nombre: valor}, URL(self.base))

    def galleta(self, nombre):
        return {x.key: x.value for x in self.s.cookie_jar}.get(nombre)

    async def abre(self, url, metodo="GET", **x):
        url = str(url)
        if url.startswith("/"):
            url = self.base + url
        async with self.s.request(metodo, URL(url, encoded=True), allow_redirects=False, **x) as r:
            r.cuerpo = await r.read()
            return r

    async def pide(self, metodo, ruta, d=None, **cab):
        async with self.s.request(metodo, self.base + "/api/" + ruta, json=d, headers={"Origin": self.base, **cab}) as r:
            r.cuerpo = await r.read()
            return r

    async def quien(self):
        return json.loads((await self.pide("GET", "yo")).cuerpo)["persona"]


class Lado:
    def __init__(self, base, sesiones):
        self.base, self.sesiones, self.abiertos = base, sesiones, []
        self.admin, self.ids = self.nuevo("admin"), {}

    def nuevo(self, rol=None):
        n = Navegador(self.base, rol and self.sesiones[rol])
        self.abiertos.append(n)
        return n

    def igualar(self, t):
        """Lo que por fuerza cambia de un portal a otro."""
        t = t.replace(self.base, "PORTAL").replace(urllib.parse.quote(self.base, safe=""), "PORTAL")
        for nombre, i in self.ids.items():
            t = t.replace(i, "PROV-" + nombre)
        return t

    def lugar(self, t):
        u = urllib.parse.urlsplit(self.igualar(t))
        q = [(k, len(v) if k in ("state", "nonce", "code_challenge", "f") else "*" if k in AL_AZAR else v)
             for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)]
        return u._replace(query="").geturl(), sorted(q, key=str)

    async def ve(self, r):
        galletas = []
        for v in r.headers.getall("Set-Cookie", []):
            nombre, _, resto = v.partition("=")
            valor, _, resto = resto.partition(";")
            galletas.append((nombre, valor if valor == '""' else len(valor), resto))
        cuerpo = r.cuerpo
        if r.content_type == "application/json":
            d = json.loads(cuerpo)
            if "ir" in d:
                d["ir"] = self.lugar(d["ir"])
            d.pop("marca", None)
            cuerpo = self.igualar(json.dumps(d, sort_keys=True))
        return (r.status, self.lugar(r.headers["Location"]) if "Location" in r.headers else None, sorted(galletas), cuerpo,
                {k: r.headers.get(k) for k in CABECERAS})


def distinto(a, b):
    """Lo primero que no coincide, sin lo demás."""
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        a, b = list(a.items()), list(b.items())
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return next(distinto(x, y) for x, y in zip(a, b) if x != y)
    return "python", a, "rust", b


class Pareja:
    def __init__(self, a, *lados):
        self.a, self.lados, self.comparar = a, lados, True

    async def dos(self, f, que=""):
        """Hace lo mismo en los dos y exige lo mismo. f devuelve algo comparable."""
        py, rs = [await f(x) for x in self.lados]
        if py != rs:
            raise AssertionError((que, *distinto(py, rs)))
        return py

    async def admin(self, metodo, ruta, d=None, estado=200):
        async def f(x):
            r = await x.admin.pide(metodo, ruta.format(**x.ids), d)
            assert r.status == estado, (x.base, ruta, r.status, r.cuerpo)
            return await x.ve(r)
        return await self.dos(f, ruta)

    async def proveedor(self, nombre, d):
        for x in self.lados:
            r = await x.admin.pide("POST", "acceso/proveedores" + ("/" + x.ids[nombre] if nombre in x.ids else ""), d)
            assert r.status in (200, 201), (x.base, r.cuerpo)
            x.ids[nombre] = json.loads(r.cuerpo)["id"]


async def final(r):
    return r.headers.get("Location", ""), r.status


def tablas(db, igualar):
    f = lambda q: [tuple(x) for x in db.execute(q)]
    res = {
        "personas": f("SELECT usuario,nombre,rol,categoria,grupo,correo,clave='externa$$',activa,mudar>0,cambiar FROM personas ORDER BY id"),
        "identidades": f("SELECT v.nombre,i.externo,i.persona,i.visto IS NULL FROM identidades i JOIN proveedores v ON v.id=i.proveedor ORDER BY v.nombre,i.externo"),
        "docencia": f("SELECT persona,grupo FROM docencia ORDER BY 1,2"), "externa": f("SELECT persona,grupo FROM docencia_externa ORDER BY 1,2"),
        "registro": f("SELECT quien,que,persona,rol,categoria FROM registro ORDER BY rowid"),
        "plazos": sorted(((n, p, json.dumps(json.loads(s or "null"), sort_keys=True), v) for n, p, s, v in db.execute(
            "SELECT v.nombre,s.persona,z.salida,s.huella IS NOT NULL FROM plazos z LEFT JOIN proveedores v ON v.id=z.proveedor LEFT JOIN sesiones s ON s.huella=z.huella WHERE z.abierta IS NOT NULL")), key=str),
        "fichas": sorted((t, p, sorted(json.loads(d))) for t, p, d in db.execute("SELECT tipo,coalesce(persona,0),datos FROM fichas WHERE tipo IN('ida','llegada','alta')")),
        "usos": f("SELECT usos FROM inscripciones ORDER BY rowid"),
    }
    return json.loads(igualar(json.dumps(res)))


@asynccontextmanager
async def pareja():
    async with con_secretos() as (a, original, datos, sesiones):
        async with rust(datos) as base:
            p = Pareja(a, Lado(original, sesiones), Lado(base, sesiones))
            try:
                for x in p.lados:
                    r = await x.admin.pide("POST", "acceso/ajustes/direccion", {"direccion": x.base})
                    assert r.status == 200, r.cuerpo
                yield p
            finally:
                for x in p.lados:
                    for n in x.abiertos:
                        await n.s.close()
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            py, rs = tablas(a.db, p.lados[0].igualar), tablas(db, p.lados[1].igualar)
            for k in py if p.comparar else ():
                assert py[k] == rs[k], (k, "python", py[k], "rust", rs[k])
            p.tablas = rs


def comprobar_firma(url, campo, metadatos):
    """La firma de un mensaje SAML del portal, con el certificado que publica."""
    crudo = dict(c.split("=", 1) for c in urllib.parse.urlsplit(url).query.split("&"))
    firmado = "&".join(f"{k}={crudo[k]}" for k in (campo, "RelayState", "SigAlg"))
    cert = x509.load_der_x509_certificate(base64.b64decode(re.search(rb"<ds:X509Certificate>([^<]+)<", metadatos)[1]))
    cert.public_key().verify(base64.b64decode(urllib.parse.unquote(crudo["Signature"])), firmado.encode(), padding.PKCS1v15(), hashes.SHA256())


def formulario(t):
    t = html.unescape(t)
    return re.search('action="([^"]+)"', t)[1], {k: re.search(f'name="{k}" value="([^"]+)"', t)[1] for k in ("SAMLResponse", "RelayState")}
