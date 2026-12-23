"""Mata el portal a mitad de muchas órdenes, lo vuelve a arrancar y comprueba que no se ha perdido ni estropeado nada.

Cada cliente trabaja solo con lo suyo y lleva la cuenta de cómo tiene que estar. Así se sabe todo menos lo de su última orden, que con el
corte se queda sin respuesta: puede estar hecha entera o sin hacer, nunca a medias.

A MEDIAS: está escrita pero no se ha ejecutado nunca. Falta lanzarla, ajustar lo que espera y añadir los fallos de escritura.

Partes: «simulado» y «libvirt». Con LARGA=<cortes> y SEMILLA=<n> se alarga o se repite un caso."""
import asyncio
from contextlib import closing
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import random
import resource
import shutil
import signal
import sqlite3
import stat
import sys
import tempfile
import time
import warnings

import aiohttp
from PIL import Image
from papelera import preparar
from solo_base import portales
from vdi import copias
from vdi.tls import escribir

DE_PASO = ("creando", "arrancando", "restaurando", "borrando", "apagando", "desechando", "copiando", "guardando")
COLORES = {"rojo": (220, 30, 30), "verde": (30, 200, 40), "azul": (30, 40, 220)}
AJENO = {"saml:ajeno": "firma ficticia ajena"}
LARGA = int(os.environ.get("LARGA", 0))
SEMILLA = int(os.environ.get("SEMILLA", 0))
LIBVIRT = False


def imagen(color):
    b = io.BytesIO()
    # Con ruido para que escribirla lleve su tiempo.
    i = Image.blend(Image.new("RGB", (640, 360), COLORES[color]), Image.effect_noise((640, 360), 60).convert("RGB"), .1)
    i.save(b, "PNG")
    return b.getvalue()


def color(ruta):
    try:
        with Image.open(ruta) as i:
            c = i.convert("RGB").resize((1, 1)).getpixel((0, 0))
    except FileNotFoundError:
        return "falta"
    except OSError:
        return "rota"
    return min(COLORES, key=lambda k: sum((x - y) ** 2 for x, y in zip(c, COLORES[k])))


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET so='linux',tocado=1")
    a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla','debian13xfce','todos','')")
    a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',1000,0,1,5)")
    a.hacer("INSERT INTO ajustes VALUES('puntos',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", '{"auto":"","maximo":20}')


# Lo que hay de verdad, leído con el portal parado
class Foto:
    def __init__(self, datos):
        self.datos = datos
        self.db = sqlite3.connect(datos / "portal.db")

    def uno(self, sql, *p):
        f = self.db.execute(sql, p).fetchone()
        return f if f is None or len(f) > 1 else f[0]

    def todos(self, sql, *p):
        return self.db.execute(sql, p).fetchall()

    def ver(self, clave):
        que, n = clave
        return getattr(self, que)(n)

    def persona(self, n):
        return self.uno("SELECT grupo FROM personas WHERE usuario=?", n)

    def escritorio(self, n):
        f = self.uno("SELECT estado,generacion,ram,id IN(SELECT objeto FROM papelera WHERE tipo='escritorio') FROM escritorios WHERE nombre=?", n)
        if not f:
            return None
        assert (f[0] == "papelera") == bool(f[3]), (n, f)
        return ("encendido" if f[0] == "listo" else f[0], f[1], f[2])

    def puntos(self, n):
        return tuple(x for x, in self.todos("SELECT p.nombre FROM puntos p JOIN escritorios e ON e.id=p.escritorio WHERE e.nombre=? AND p.tipo='mano' ORDER BY 1", n))

    def retrato(self, n):
        f = self.uno("SELECT id,portada FROM escritorios WHERE nombre=?", n)
        return color(self.datos / "portadas" / f"{f[0]}.jpg") if f and f[1] else None

    def plantilla(self, n):
        return self.uno("SELECT estado FROM plantillas WHERE nombre=?", n)

    def portada(self, n):
        f = self.uno("SELECT id,portada FROM plantillas WHERE nombre=?", n)
        if not f or f[1] is None:
            return None
        nueva = self.datos / "portadas/.provisionales" / f"{f[0]}.{f[1]}"
        return color(nueva if nueva.exists() else self.datos / "portadas" / f"{f[0]}.jpg")

    def despliegue(self, n):
        f = self.uno("SELECT id FROM despliegues WHERE nombre=? AND NOT borrando", n)
        e = self.uno("SELECT count(*) FROM escritorios WHERE nombre=? AND estado NOT IN('papelera')", n)
        return (bool(f), e)

    def red(self, n):
        return self.uno("SELECT rango FROM redes WHERE nombre=?", n)

    def conectados(self, n):
        return self.uno("SELECT count(*) FROM tarjetas t JOIN redes r ON r.id=t.red WHERE r.nombre=?", n)

    def reserva(self, n):
        return self.uno("SELECT count(*) FROM reservas WHERE titulo=?", n)

    def tarea(self, n):
        return self.uno("SELECT estado FROM tareas WHERE titulo=?", n)

    def archivos(self, n):
        res = []
        for t, archivo, ruta, tamano in self.todos("SELECT a.tarea,a.archivo,a.ruta,a.tamano FROM tarea_archivos a JOIN tareas t ON t.id=a.tarea WHERE t.titulo=?", n):
            f = self.datos / "tareas" / t / "archivos" / archivo
            d = f.read_bytes() if f.exists() else b""
            assert len(d) == tamano, ("archivo a medias", n, ruta, len(d), tamano)
            res.append((ruta, hashlib.sha256(d).hexdigest()[:8]))
        return tuple(sorted(res))

    def secretos(self):
        return json.loads((self.datos / "secretos.json").read_text())

    def correo(self, _):
        f = json.loads(self.uno("SELECT valor FROM ajustes WHERE clave='correo'") or "{}")
        return (f.get("servidor"), self.secretos().get("correo"))

    def proveedor(self, n):
        f = self.uno("SELECT id,json_extract(ajustes,'$.servidor') FROM proveedores WHERE nombre=?", n)
        return f and (f[1], self.secretos().get(f[0]))

    def copia(self, n):
        return (self.datos.parent / "rust-copias" / n).is_dir()

    def apuntes(self, n):
        return self.uno("SELECT count(*) FROM registro WHERE instr(que,?) AND quien<>'portal'", n)


# Clientes
class Cortado(Exception):
    pass


class Cliente:
    def __init__(self, caso, n):
        self.caso, self.n, self.mundo, self.alternativas, self.veces = caso, n, {}, [], 0
        self.r = random.Random(f"{caso.semilla}-{n}")

    def nombre(self):
        self.veces += 1
        return f"z{self.n:02}{self.veces:04}"

    async def pide(self, metodo, ruta, d=None, crudo=None, rol="admin"):
        c = self.caso
        cab = {"Origin": c.base, "Cookie": "vdi_sesion=" + c.sesiones[rol]}
        try:
            async with c.http.request(metodo, f"{c.base}/api/{ruta}", headers=cab, **({"data": crudo} if crudo is not None else {"json": d})) as r:
                t = await r.read()
                return r.status, json.loads(t) if t[:1] in (b"{", b"[") else None
        except (aiohttp.ClientError, ConnectionError, asyncio.TimeoutError):
            raise Cortado from None

    async def haz(self, cambios, *orden, apunta=(), medias=(), **k):
        """Una orden y cómo queda todo si se hace. «medias» son los pasos intermedios que se admiten sin respuesta."""
        tras = {**self.mundo, **cambios}
        for n in apunta:
            tras["apuntes", n] = tras.get(("apuntes", n), 0) + 1
        for clave in tras.keys() - self.mundo.keys():
            self.mundo[clave] = {"conectados": 0, "reserva": 0, "apuntes": 0, "puntos": (), "archivos": (), "despliegue": (False, 0), "copia": False}.get(clave[0])
        # El orden importa: hasta que contesta, no se sabe.
        self.alternativas = [tras, *({**self.mundo, **m} for m in medias), *({**tras, **m} for m in medias)]
        self.orden = orden
        s, x = await self.pide(*orden, **k)
        self.caso.cuenta[orden[0] + " " + orden[1].split("/")[0].split("?")[0], s] = self.caso.cuenta.get((orden[0] + " " + orden[1].split("/")[0].split("?")[0], s), 0) + 1
        self.alternativas = []
        if s < 300:
            self.mundo = tras
        else:
            self.caso.negadas.setdefault((orden[0], *(p for p in orden[1].split("?")[0].split("/") if p.isalpha())), (s, x))
        return s < 300, x

    async def ciclo(self):
        try:
            while True:
                await self.paso()
        except Cortado:
            pass

    def comprobar(self, foto):
        vistos = {c: foto.ver(c) for c in {*self.mundo, *(c for a in self.alternativas for c in a)}}
        posibles = [self.mundo, *self.alternativas]
        if LIBVIRT:         # el controlador de pruebas pierde las máquinas con el proceso
            posibles = [{c: ("apagado", *v[1:]) if c[0] == "escritorio" and v and v[0] == "encendido" else v for c, v in p.items()} for p in posibles]
        if not any(all(p.get(c, v) == v for c, v in vistos.items()) for p in posibles):
            dif = [{c: (p.get(c), v) for c, v in vistos.items() if p.get(c, v) != v} for p in posibles]
            self.caso.falla(f"{type(self).__name__}: (esperado, visto)", dif, "sin respuesta" if self.alternativas else "todo respondido", getattr(self, "orden", ""))
        self.mundo, self.alternativas = vistos, []

    def viejo(self, *claves):
        """Lo que ya no está deja de mirarse después de unas cuantas vueltas."""
        for c in claves:
            self.mundo.pop(c, None)


class Escritorios(Cliente):
    id = None

    async def paso(self):
        r, m = self.r, self.mundo
        e = getattr(self, "e", None)
        ve = m.get(("escritorio", e)) if e else None
        if not ve:
            if e:
                self.viejo(("escritorio", e), ("puntos", e), ("retrato", e), ("apuntes", e))
            self.e = e = self.nombre()
            await self.haz({("escritorio", e): ("apagado", 0, 1024)}, "POST", "escritorios",
                           dict(nombre=e, plantilla="debian13xfce", ram=1024, cpu=1, red="aislada", dueno=4), apunta=[e])
            return
        i = await self.buscar(e)
        if ve[0] == "papelera":
            _, l = await self.pide("GET", "papelera")
            x = next((x["id"] for x in l if x["nombre"] == e), None)
            if x is None:
                return self.caso.falla("no está en la papelera", e)
            if r.random() < .5:
                await self.haz({("escritorio", e): ("apagado", *ve[1:])}, "POST", f"papelera/{x}/restaurar", {}, apunta=[e])
            else:
                await self.haz({("escritorio", e): None, ("puntos", e): (), ("retrato", e): None}, "DELETE", f"papelera/{x}", apunta=[e])
                await self.esperar(e, None)
            return
        if not i:
            return self.caso.falla("no sale en la lista", e, ve)
        puntos, orden = m.get(("puntos", e), ()), f"escritorios/{i}"
        que = r.choices(("marcha", "restaurar", "punto", "volver", "quitar", "foto", "borrar"), (4, 3, 3, 2, 2, 3 if not LIBVIRT else 0, 2))[0]
        if que == "marcha":
            if ve[0] == "encendido":
                await self.haz({("escritorio", e): ("apagado", *ve[1:])}, "POST", f"{orden}/{r.choice(('apagar', 'forzar'))}", {}, apunta=[e])
                await self.esperar(e, "apagado")
            else:
                await self.haz({("escritorio", e): ("encendido", *ve[1:])}, "POST", f"{orden}/encender", {}, apunta=[e])
                await self.esperar(e, "listo")
        elif que == "restaurar":
            await self.haz({("escritorio", e): (ve[0], ve[1] + 1, ve[2])}, "POST", f"{orden}/restaurar", {}, apunta=[e])
            await self.esperar(e)
        elif que == "punto" and len(puntos) < 4:
            p = self.nombre()
            await self.haz({("puntos", e): tuple(sorted((*puntos, p)))}, "POST", f"discos/{i}/puntos", dict(nombre=p, parar=True), apunta=[e])
            await self.esperar(e)
        elif que in ("volver", "quitar") and puntos:
            _, d = await self.pide("GET", f"discos/{i}")
            p = r.choice(puntos)
            x = next((x["id"] for x in d["puntos"] if x["nombre"] == p), None)
            if x is None:
                return self.caso.falla("falta el punto", e, p)
            if que == "volver":
                await self.haz({("escritorio", e): (ve[0], ve[1] + 1, ve[2])}, "POST", f"discos/{i}/puntos/{x}/volver", {}, apunta=[e])
                await self.esperar(e)
            else:
                await self.haz({("puntos", e): tuple(y for y in puntos if y != p)}, "DELETE", f"discos/{i}/puntos/{x}", apunta=[e])
        elif que == "foto":
            if m.get(("retrato", e)) and r.random() < .3:
                await self.haz({("retrato", e): None}, "DELETE", f"equipos/{i}/portada")
            else:
                c = r.choice(list(COLORES))
                await self.haz({("retrato", e): c}, "PUT", f"equipos/{i}/portada", crudo=self.caso.fotos[c])
        elif que == "borrar":
            await self.haz({("escritorio", e): ("papelera", *ve[1:])}, "DELETE", orden, apunta=[e])
            await self.esperar(e, None)

    async def buscar(self, e):
        _, x = await self.pide("GET", "estado")
        return next((y["id"] for y in x["escritorios"] if y["nombre"] == e), None)

    async def esperar(self, e, estado=""):
        """Unas veces espera a que termine y otras no: la siguiente orden puede encontrarlo ocupado."""
        if self.r.random() < .3 and not LIBVIRT:
            return
        for _ in range(200):
            _, x = await self.pide("GET", "estado")
            v = next((y["estado"] for y in x["escritorios"] if y["nombre"] == e), None)
            if v not in DE_PASO and (estado == "" or v == estado or v == "error"):
                return
            await asyncio.sleep(.02)


class Plantillas(Cliente):
    async def paso(self):
        r, m = self.r, self.mundo
        t = getattr(self, "t", None)
        v = m.get(("plantilla", t)) if t else None
        if not v:
            if t:
                self.viejo(("plantilla", t), ("portada", t), ("apuntes", t))
            self.t = t = self.nombre()
            await self.haz({("plantilla", t): "lista", ("portada", t): None}, "POST", "plantillas/base/duplicar", dict(nombre=t), apunta=[t])
            return
        if v == "papelera":
            _, l = await self.pide("GET", "papelera")
            x = next((x["id"] for x in l if x["nombre"] == t), None)
            if x is None:
                return self.caso.falla("la plantilla no está en la papelera", t)
            if r.random() < .5:
                await self.haz({("plantilla", t): "lista"}, "POST", f"papelera/{x}/restaurar", {}, apunta=[t])
            else:
                await self.haz({("plantilla", t): None, ("portada", t): None}, "DELETE", f"papelera/{x}", apunta=[t])
                await asyncio.sleep(.05)
            return
        _, x = await self.pide("GET", "estado")
        i = next((y["id"] for y in x["plantillas"] if y["nombre"] == t), None)
        if not i:
            return self.caso.falla("la plantilla no sale en la lista", t)
        que = r.random()
        if que < .6:
            c = r.choice(list(COLORES))
            await self.haz({("portada", t): c}, "PUT", f"plantillas/{i}/portada", crudo=self.caso.fotos[c])
        elif que < .75 and m.get(("portada", t)):
            await self.haz({("portada", t): None}, "DELETE", f"plantillas/{i}/portada")
        else:
            await self.haz({("plantilla", t): "papelera"}, "DELETE", f"plantillas/{i}", apunta=[t])


class Personas(Cliente):
    async def paso(self):
        r = self.r
        vivas = [c[1] for c, v in self.mundo.items() if c[0] == "persona" and v]
        for c, v in list(self.mundo.items()):
            if c[0] == "persona" and v is None:
                self.viejo(c, ("apuntes", c[1]))
        que = r.random()
        if que < .25 or not vivas:
            u = self.nombre()
            await self.haz({("persona", u): "P"}, "POST", "personas", dict(usuario=u, nombre="Alguien", grupo="P", rol="alumno"), apunta=[u])
        elif que < .5 and len(vivas) < 40:
            us = [self.nombre() for _ in range(4)]
            texto = "usuario;nombre;grupo\n" + "".join(f"{u};Persona {u};P\n" for u in us)
            await self.haz({("persona", u): "P" for u in us}, "POST", "personas/csv", dict(texto=texto, crear=True))
        elif que < .7:
            us = r.sample(vivas, min(3, len(vivas)))
            g = r.choice("PQR")
            texto = "usuario;grupo\n" + "".join(f"{u};{g}\n" for u in us)
            await self.haz({("persona", u): g for u in us}, "POST", "personas/csv/cambios", dict(texto=texto, aplicar=True))
        else:
            _, l = await self.pide("GET", "personas")
            u = r.choice(vivas)
            i = next((p["id"] for p in l if p["usuario"] == u), None)
            if i is None:
                return self.caso.falla("no sale en la lista", u)
            if r.random() < .5:
                await self.haz({("persona", u): None}, "DELETE", f"personas/{i}", apunta=[u])
            else:
                await self.haz({("persona", u): None}, "POST", f"personas/{i}/borrar", dict(escritorios=True), apunta=[u])


class Clase(Cliente):
    """Despliegues, redes, reservas y tareas."""
    async def paso(self):
        r, m = self.r, self.mundo
        for c, v in list(m.items()):
            if c[0] in ("red", "tarea") and v is None or c[0] == "reserva" and not v or c[0] == "despliegue" and v == (False, 0):
                self.viejo(c, ("conectados", c[1]), ("archivos", c[1]), ("apuntes", c[1]))
        await getattr(self, "con_" + r.choice(("despliegue", "red", "reserva", "tarea", "tarea", "tarea")))([c[1] for c in m if c[0] != "apuntes"])

    def mio(self, que):
        l = [c[1] for c, v in self.mundo.items() if c[0] == que]
        return self.r.choice(l) if l and (len(l) > 3 or self.r.random() < .75) else None

    async def id(self, lista, n, campo="nombre", clave=None):
        _, l = await self.pide("GET", lista)
        l = l[clave] if clave else l
        x = next((x["id"] for x in l if x[campo] == n), None)
        if x is None:
            self.caso.falla("no sale en la lista", lista, n)
        return x

    async def con_despliegue(self, _):
        n = self.mio("despliegue")
        if not n:
            n = self.nombre()
            await self.haz({("despliegue", n): (True, 1)}, "POST", "despliegues",
                           dict(nombre=n, detalle="", para=[dict(con="persona", valor=6)], piezas=[dict(nombre=n, plantilla="debian13xfce", ram=1024, cpu=1, red="aislada")]), apunta=[n])
        elif i := await self.id("despliegues", n):
            await self.haz({("despliegue", n): (False, 0)}, "DELETE", f"despliegues/{i}", apunta=[n])

    async def con_red(self, _):
        n, r = self.mio("red"), self.r
        if not n:
            n = self.nombre()
            await self.haz({("red", n): "10.101.0.0/24"}, "POST", "redes", dict(nombre=n, grupo="A", rango="10.101.0.0/24"), apunta=[n])
        elif i := await self.id("redes", n, clave="redes"):
            que = r.random()
            if que < .4:
                x = f"10.{r.randrange(102, 250)}.0.0/24"
                await self.haz({("red", n): x}, "POST", f"redes/{i}", dict(rango=x), apunta=[n])
            elif que < .7 and not self.mundo.get(("conectados", n)):
                await self.haz({("conectados", n): 2}, "POST", f"redes/{i}/conectar", dict(escritorios=["e", "f"]), apunta=[n])
            else:
                await self.haz({("red", n): None, ("conectados", n): 0}, "DELETE", f"redes/{i}", apunta=[n])

    @staticmethod
    def dia(n):
        return datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=20 + n % 7), datetime.time())

    async def con_reserva(self, _):
        n, r = self.mio("reserva"), self.r
        if n:
            desde = int(self.dia(int(n[3:])).timestamp())
            _, l = await self.pide("GET", f"reservas?recurso=lic&desde={desde}&hasta={desde + 86400}")
            x = next((x["id"] for x in l["reservas"] if x["titulo"] == n), None)
            if x is None:
                return self.caso.falla("no sale la reserva", n, l)
            await self.haz({("reserva", n): 0}, "DELETE", f"reservas/{x}?serie=1")
        else:
            n = self.nombre()
            # Cada una a su hora: dos de la misma persona no se pueden pisar.
            m = self.veces * 7 % 1300
            await self.haz({("reserva", n): 3}, "POST", "reservas", dict(recurso="lic", ambito="persona", objeto=6, titulo=n, unidades=1, semanas=3,
                           fecha=f"{self.dia(self.veces):%Y-%m-%d}", desde=f"{m // 60:02}:{m % 60:02}", hasta=f"{(m + 6) // 60:02}:{(m + 6) % 60:02}"), apunta=[n])

    async def con_tarea(self, _):
        n, r = self.mio("tarea"), self.r
        if not n:
            n = self.nombre()
            await self.haz({("tarea", n): "borrador"}, "POST", "tareas", dict(titulo=n, detalle="", escritorios=["g"], recoge=True))
            return
        i = await self.id("estado", n, "titulo", "tareas")
        if not i:
            return
        v, ya = self.mundo["tarea", n], self.mundo.get(("archivos", n), ())
        que = r.random()
        if que < .65 and v == "borrador" and len(ya) < 12:
            d, a = r.randbytes(r.choice((10, 5000, 400000))), f"a{len(ya):02}.bin"
            await self.haz({("archivos", n): tuple(sorted((*ya, (a, hashlib.sha256(d).hexdigest()[:8]))))}, "PUT", f"tareas/{i}/archivos?nombre={a}", crudo=d)
        elif que < .8 and v == "borrador":
            await self.haz({("tarea", n): "activa"}, "POST", f"tareas/{i}/repartir", {}, apunta=[n])
        else:
            await self.haz({("tarea", n): None, ("archivos", n): ()}, "DELETE", f"tareas/{i}", apunta=[] if v == "borrador" else [n])


class Acceso(Cliente):
    """Credenciales. Si se cambia de servidor, sin respuesta puede faltar la clave, pero nunca puede llegar al otro."""
    async def paso(self):
        r, m = self.r, self.mundo
        clave = f"clave ficticia {self.nombre()}"
        if r.random() < .4:
            antes = m.get(("correo", "")) or (None, None)
            s = r.choice(("uno.example.test", "dos.example.test"))
            await self.haz({("correo", ""): (s, clave)}, "POST", "acceso/ajustes/correo",
                           dict(servidor=s, cifrado="starttls", puerto=587, usuario="cuenta", remitente="aula@example.test", clave=clave),
                           medias=[{("correo", ""): (x, None)} for x in {s, antes[0]}] if s != antes[0] else [{("correo", ""): (s, antes[1])}])
            return
        n = next((c[1] for c, v in m.items() if c[0] == "proveedor" and v), None)
        s = r.choice(("uno.centro.test", "dos.centro.test"))
        d = dict(tipo="ldap", nombre=n or self.nombre(), activo=True, secreto=clave, ajustes=dict(
            servidor=s, cifrado="ldaps", base="dc=centro,dc=test", cuenta="cn=servicio,dc=centro,dc=test", atributo_id="objectGUID", categoria="general", grupo="A", alta=True, rol="alumno"))
        k = ("proveedor", d["nombre"])
        if not n:
            for c in [c for c in m if c[0] == "proveedor" or c[0] == "apuntes"]:
                self.viejo(c)
            await self.haz({k: (s, clave)}, "POST", "acceso/proveedores", d, apunta=[d["nombre"]], medias=[{k: (s, None)}])
            return
        _, l = await self.pide("GET", "acceso/ajustes")
        i, antes = next(p["id"] for p in l["proveedores"] if p["nombre"] == n), m[k]
        if r.random() < .3:
            # La credencial se retira antes que el proveedor: es a propósito.
            await self.haz({k: None}, "DELETE", f"acceso/proveedores/{i}", apunta=[n], medias=[{k: (antes[0], None)}])
        else:
            await self.haz({k: (s, clave)}, "POST", f"acceso/proveedores/{i}", d, apunta=[n], medias=[{k: (x, None)} for x in {s, antes[0]}] if s != antes[0] else [{k: antes}])


class Copias(Cliente):
    async def paso(self):
        r = self.r
        for c, v in list(self.mundo.items()):
            if not v:
                self.viejo(c, ("apuntes", c[1]))
        _, v = await self.pide("GET", "copias")
        for x in v["copias"]:
            if x.get("mal"):
                self.caso.falla("copia estropeada", x)
            self.mundo.setdefault(("copia", x["id"]), True)
        for (_, n) in [c for c in self.mundo if c[0] == "copia"]:
            if n not in [x["id"] for x in v["copias"]] and self.mundo["copia", n]:
                self.viejo(("copia", n), ("apuntes", n))        # al pasar de las que se conservan se va la más vieja
        que = r.random()
        if v["trabajo"]:
            if que < .1:
                await self.pide("POST", "copias/parar", {})
        elif que < .7 or not v["copias"]:
            await self.pide("POST", "copias", {})
        else:
            n = r.choice(v["copias"])["id"]
            await self.haz({("copia", n): False}, "DELETE", f"copias/{n}", medias=[{("copia", n): False}])
        await asyncio.sleep(.03)

    def comprobar(self, foto):
        sobran = [x.name for x in self.caso.copias.iterdir() if x.name.startswith(".copia")] if self.caso.copias.exists() else []
        if sobran:
            self.caso.falla("copias a medias sin recoger", sobran)
        for d in self.caso.copias.glob("copia-*"):
            if mal := copias.comprobar(d):
                self.caso.falla("copia dañada", d.name, mal)
        super().comprobar(foto)


# Un portal al que se le cae encima de todo
class Caso:
    def __init__(self, semilla, datos, sesiones, http, clientes):
        self.semilla, self.datos, self.sesiones, self.http = semilla, datos, sesiones, http
        self.r, self.cortes, self.vuelta = random.Random(semilla), 0, 0
        self.fallos, self.cuenta, self.negadas = [], {}, {}
        self.fotos = {c: imagen(c) for c in COLORES}
        self.copias = datos.parent / "rust-copias"
        self.clientes = [c(self, n) for n, c in enumerate(clientes)]
        self.entorno = {}

    def falla(self, *que):
        self.fallos.append((f"semilla {self.semilla}, vuelta {self.vuelta}", *que))

    async def abrir(self):
        """SIGXFSZ sigue ignorada: así el tope de escritura es un disco que no admite más, no una señal."""
        self.p = await asyncio.create_subprocess_exec(sys.argv[1], env={**os.environ, "VDI_PUERTO": "0", "VDI_ESCUCHA": "127.0.0.1", "VDI_DATOS": str(self.datos),
            "PUPITRE_MODO": "solo", "PUPITRE_PUERTO_PYTHON": "0", "VDI_RAM_MAX": "50000", "VDI_PRUEBA_PRISA": "1", "VDI_COPIAS": str(self.copias), **self.entorno},
            stdout=asyncio.subprocess.PIPE, stderr=open(self.datos.parent / "errores.txt", "ab"), restore_signals=False)
        linea = (await asyncio.wait_for(self.p.stdout.readline(), 30)).decode().strip()
        if not linea.startswith("Pupitre en http://127.0.0.1:"):
            raise AssertionError(("no arranca", self.semilla, self.vuelta, linea, (self.datos.parent / "errores.txt").read_text()[-3000:], self.fallos))
        self.base = linea.removeprefix("Pupitre en ")

    async def cerrar(self, senal=signal.SIGTERM):
        if self.p.returncode is None:
            self.p.send_signal(senal)
        try:
            await asyncio.wait_for(self.p.wait(), 20)
        except asyncio.TimeoutError:
            self.falla("no se para con la señal", senal)
            self.p.kill()
            await self.p.wait()

    async def reposo(self):
        """Espera a que no quede nada de paso. Si no llega, es que se ha quedado así para siempre."""
        cab, fin = {"Cookie": "vdi_sesion=" + self.sesiones["admin"]}, time.monotonic() + 20
        while True:
            async with self.http.get(self.base + "/api/estado", headers=cab) as r:
                quedan = [(e["nombre"], e["estado"], e["aviso"]) for e in (await r.json())["escritorios"] if e["estado"] in DE_PASO]
            async with self.http.get(self.base + "/api/despliegues", headers=cab) as r:
                quedan += [(d["nombre"], "borrando") for d in await r.json() if d.get("borrando")]
            if not quedan:
                return
            if time.monotonic() > fin:
                return self.falla("sigue de paso", quedan)
            await asyncio.sleep(.03)

    async def vuelta_entera(self, senal, hasta):
        """Órdenes, corte, arranque y comprobación."""
        self.vuelta += 1
        await self.abrir()
        tareas = [asyncio.create_task(c.ciclo()) for c in self.clientes]
        await asyncio.wait(tareas, timeout=hasta, return_when=asyncio.FIRST_EXCEPTION)
        await self.cerrar(senal)
        self.cortes += 1
        await asyncio.gather(*tareas)
        self.crudo()
        await self.abrir()
        await self.reposo()
        await self.cerrar()
        self.revisar()
        if self.vuelta % 4 == 1:
            antes = self.volcado()
            await self.abrir()
            await self.cerrar()
            if dif := [(t, sorted(antes[t] ^ x, key=repr)[:6]) for t, x in self.volcado().items() if antes[t] != x]:
                self.falla("arrancar otra vez cambia algo", dif)

    def crudo(self):
        """Nada más caer, sin que el portal haya podido arreglar nada."""
        c = self.datos.parent / "caida"
        shutil.rmtree(c, ignore_errors=True)
        c.mkdir()
        for f in self.datos.glob("portal.db*"):
            shutil.copy(f, c)
        with closing(sqlite3.connect(c / "portal.db")) as db:
            if (x := db.execute("PRAGMA integrity_check").fetchall()) != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchall():
                self.falla("base estropeada tras el corte", x[:3])
        self.credenciales()

    def credenciales(self):
        f = self.datos / "secretos.json"
        try:
            d = json.loads(f.read_text())
        except ValueError:
            return self.falla("secretos.json roto")
        if stat.S_IMODE(f.stat().st_mode) != 0o600 or not AJENO.items() <= d.items():
            self.falla("secretos.json", oct(f.stat().st_mode), sorted(d))

    def volcado(self):
        with closing(sqlite3.connect(self.datos / "portal.db")) as db:
            tablas = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN('sesiones','muestras','sqlite_stat1')")]
            return {t: set(db.execute(f'SELECT * FROM "{t}"')) for t in tablas}

    def revisar(self):
        self.credenciales()
        foto = Foto(self.datos)
        with closing(foto.db):
            t = foto.todos
            if (x := t("PRAGMA integrity_check")) != [("ok",)]:
                self.falla("base estropeada", x[:3])
            if x := t("PRAGMA foreign_key_check"):
                self.falla("referencias rotas", x[:3])
            if x := t(f"SELECT nombre,estado,aviso FROM escritorios WHERE estado IN {DE_PASO} OR estado='error' UNION ALL SELECT nombre,estado,'' FROM plantillas WHERE estado NOT IN('lista','papelera')"
                      " UNION ALL SELECT nombre,'borrando','' FROM despliegues WHERE borrando UNION ALL SELECT clave,tipo,aviso FROM bajas"):
                self.falla("se queda a medias", x)
            discos = "SELECT volumen v FROM escritorios UNION ALL SELECT disco2 FROM escritorios UNION ALL SELECT volumen FROM puntos"
            if x := t(f"SELECT v,count(*) FROM ({discos}) WHERE v<>'' GROUP BY v HAVING count(*)>1"):
                self.falla("disco con dos dueños", x)
            if x := t(f"SELECT volumen FROM sobrantes WHERE volumen IN({discos})"):
                self.falla("disco en uso entre los que sobran", x)
            if x := t("SELECT e.nombre FROM escritorios e WHERE e.volumen='' OR NOT EXISTS(SELECT 1 FROM plantillas p WHERE p.id=e.plantilla)"):
                self.falla("escritorio sin disco o sin plantilla", x)
            if x := t("SELECT escritorio FROM usos u WHERE abierto AND NOT EXISTS(SELECT 1 FROM escritorios e WHERE e.id=u.escritorio AND e.estado IN('listo','arrancando'))"
                      " UNION ALL SELECT id FROM escritorios e WHERE estado='listo' AND 1<>(SELECT count(*) FROM usos WHERE escritorio=e.id AND abierto)"):
                self.falla("uso mal contado", x)
            if x := t("SELECT tipo,objeto FROM papelera WHERE tipo='escritorio' AND objeto NOT IN(SELECT id FROM escritorios WHERE estado='papelera')"):
                self.falla("papelera sin su escritorio", x)
            for c in self.clientes:
                c.comprobar(foto)
            self.temporales(foto)

    def temporales(self, foto):
        """Recién arrancado y parado no puede quedar ningún archivo que no sea de nadie."""
        d = self.datos
        sobran = [f.name for f in d.iterdir() if f.name.startswith(".") and f.name != ".en-uso"]
        suyas = {x for x, in foto.todos("SELECT id FROM plantillas WHERE portada IS NOT NULL UNION SELECT id FROM escritorios")}
        for f in (d / "portadas").rglob("*"):
            if f.is_file() and f.name.removesuffix(".jpg") not in suyas:
                sobran.append(str(f.relative_to(d)))
        de = set(foto.todos("SELECT tarea,archivo FROM tarea_archivos"))
        tareas = {x for x, in foto.todos("SELECT id FROM tareas")}
        for f in (d / "tareas").rglob("*"):
            p = f.relative_to(d / "tareas").parts
            if p[0] not in tareas or f.is_file() and (p[0], p[-1]) not in de:
                sobran.append("tareas/" + "/".join(p))
        if sobran:
            self.falla("archivos sin recoger", sobran[:8])

    def fin(self, que):
        print(f"{que}: semilla {self.semilla}, {self.cortes} cortes, {sum(self.cuenta.values())} órdenes respondidas, {len(self.fallos)} fallos", flush=True)
        if os.environ.get("DETALLE"):
            print(json.dumps({f"{k[0]} {k[1]}": v for k, v in sorted(self.cuenta.items())}, ensure_ascii=False), *self.negadas.items(), sep="\n", flush=True)
        return [(que, *f) for f in self.fallos]


async def con_portal(http, semilla, clientes, f, **entorno):
    async with portales(inicio) as (a, _, datos, sesiones):
        escribir(datos / "secretos.json", json.dumps(AJENO).encode())
        caso = Caso(semilla, datos, sesiones, http, clientes)
        caso.entorno = entorno
        try:
            await f(caso)
        finally:
            if caso.p.returncode is None:
                caso.p.kill()
                await caso.p.wait()
        return caso.fin(f.__name__)


async def simulado(http, vueltas, semillas):
    async def cortes(c):
        for n in range(vueltas):
            await c.vuelta_entera(signal.SIGTERM if n % 4 == 3 else signal.SIGKILL, c.r.choice((.05, .2, .4, .8)) * (.5 + c.r.random()))
    todos = (Escritorios, Escritorios, Escritorios, Plantillas, Personas, Clase, Clase, Acceso, Copias)
    return sum(await asyncio.gather(*(con_portal(http, s, todos, cortes) for s in semillas)), [])


async def libvirt(http, vueltas, semillas):
    global LIBVIRT
    LIBVIRT = True
    async def faenas(c):
        for n in range(vueltas):
            await c.vuelta_entera(signal.SIGTERM if n % 4 == 3 else signal.SIGKILL, c.r.choice((.2, .5, 1.2)) * (.5 + c.r.random()))
    return sum(await asyncio.gather(*(con_portal(http, s, (Escritorios,) * 5 + (Clase, Personas), faenas, PUPITRE_LIBVIRT="test:///default") for s in semillas)), [])


async def main():
    warnings.simplefilter("ignore")
    parte = sys.argv[2] if len(sys.argv) > 2 else "simulado"
    n, semillas = (LARGA, 4) if LARGA else ({"simulado": 9, "libvirt": 6}[parte], 2)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30), connector=aiohttp.TCPConnector(limit=0)) as http:
        fallos = await PARTES[parte](http, n, [SEMILLA + i for i in range(1, semillas + 1)])
    for f in fallos[:40]:
        print("FALLO", *f, flush=True)
    assert not fallos, len(fallos)


PARTES = {"simulado": simulado, "libvirt": libvirt}
if __name__ == "__main__":
    asyncio.run(main())
