"""Fallos de acceso encontrados al revisar: cada parte falla sin su arreglo. Solo Rust, porque Python los tiene casi todos."""
import asyncio
from contextlib import closing
import json
import re
import sqlite3
import sys
import time

import aiohttp

from cambiar_correo import ANTERIOR, BASE, CLAVE as SUYA, CONFIRMAR, NUEVO, OTRO, RUTA, ajustar, codigo, correo, pedir
from carreras_externas import Lento
from correo_smtp import ajuste, relay
import entrar_ldap
import entrar_oidc
import entrar_saml
from externos_base import CLAVE, Lado, pareja
from pruebas.servicios import Ldap, Saml
from solo_base import portales, rust

RECUPERAR = "acceso/recuperar"


async def alta_proveedor(x, tipo, ajustes, **mas):
    r = await x.admin.pide("POST", "acceso/proveedores", dict(tipo=tipo, nombre="Centro", activo=True, ajustes=ajustes, **mas))
    assert r.status == 201, r.cuerpo
    x.ids[tipo] = json.loads(r.cuerpo)["id"]


async def vinculo():
    """Cambiar la contraseña a medio vincular anula el vínculo: si no, quien la tenía se queda con otra puerta."""
    o = await Lento().abrir()
    try:
        async with pareja() as p:
            p.comparar, x = False, p.lados[1]
            await alta_proveedor(x, "oidc", {**entrar_oidc.ajustes(o), "alta": False}, secreto=o.secreto)
            r = await x.admin.pide("POST", "personas", dict(usuario="leo", nombre="Leo", grupo="A", rol="alumno"))
            leo, n = json.loads(r.cuerpo), x.nuevo()
            for ruta, d in (("entrar", dict(usuario="leo", clave=leo["clave"])), ("clave", dict(actual=leo["clave"], nueva=SUYA))):
                assert (await n.pide("POST", ruta, d)).status == 200
            r = await n.pide("POST", "acceso/vincular/" + x.ids["oidc"], dict(clave=SUYA))
            vuelta = (await n.abre(json.loads(r.cuerpo)["ir"])).headers["Location"]

            async def renueva():
                assert (await x.admin.pide("POST", f"personas/{leo['id']}/clave", {})).status == 200
            o.antes = renueva
            r = await n.abre(vuelta)
            assert not o.antes and r.headers["Location"] == "/#entrada/caducado", r.headers["Location"]
        assert not p.tablas["identidades"], p.tablas["identidades"]
    finally:
        await o.cerrar()


class Pausado(Ldap):
    parado = None

    async def _cliente(self, lee, escribe):
        await self.parado.wait()
        await super()._cliente(lee, escribe)


async def freno():
    """El freno al probar contraseñas del directorio cuenta también las peticiones que esperaban turno."""
    sim = Pausado()
    sim.parado = asyncio.Event()
    await sim.abrir()
    try:
        async with pareja() as p:
            p.comparar, x = False, p.lados[1]
            await alta_proveedor(x, "ldap", entrar_ldap.ajustes(sim, "", cifrado="no"), secreto=sim.SERVICIO[1])
            n, ruta = x.nuevo("admin"), "acceso/vincular/" + x.ids["ldap"]
            prueba = lambda i: n.pide("POST", ruta, dict(clave=CLAVE, usuario="ana", clave_externa=f"mala {i}"))
            todas = [asyncio.create_task(prueba(i)) for i in range(24)]
            await asyncio.sleep(4)          # las que caben ya han pasado su contraseña y esperan al directorio
            sim.parado.set()
            estados = [(await t).status for t in todas]
            probadas = sum(b[0].startswith("uid=ana,") for b in sim.binds)
            # Cinco y, como mucho, las otras tres que ya estaban preguntando
            assert 5 <= probadas <= 8, (probadas, estados)
            assert estados.count(403) == probadas and estados.count(429) == 24 - probadas, estados
    finally:
        await sim.cerrar()


async def repetida():
    """Dos navegadores con la misma cuenta externa sin registrar: el segundo recibe un aviso, no una avería."""
    o = await Lento().abrir()
    try:
        async with pareja() as p:
            p.comparar, x = False, p.lados[1]
            await alta_proveedor(x, "oidc", {**entrar_oidc.ajustes(o), "alta": False}, secreto=o.secreto)
            r = await x.admin.pide("POST", "acceso/inscripciones", dict(grupo="A", rol="alumno", dias=1, maximo=5))
            d = dict(clave=json.loads(r.cuerpo)["clave"], externo=True)
            dos = [await entrar_oidc.entra(x) for _ in range(2)]
            assert {r.headers["Location"] for r, _ in dos} == {"/#registro/externo"}
            fin = [(await n.pide("POST", "acceso/registro", d)).status for _, n in dos]
            assert fin == [200, 409], fin
        assert p.tablas["usos"] == [[1]] and len(p.tablas["identidades"]) == 1, p.tablas
    finally:
        await o.cerrar()


async def enlace(s, n):
    """El mensaje n, cuando llega: la recuperación se envía después de contestar."""
    async with asyncio.timeout(6):
        while len(s.mensajes) < n:
            await asyncio.sleep(.02)
    return s.mensajes[n - 1][0]


async def buzones(cliente):
    """Quien quita o cambia su correo deja sin valor lo enviado al buzón de antes."""
    for quitar in (True, False):
        with relay() as s:
            async with portales(lambda a: ajustar(a, ajuste(s, "no"))) as (_, _, datos, sesiones):
                async with rust(datos) as base:
                    yo = sesiones["alumno"]
                    assert (await pedir(cliente, base, {"cuenta": "alumno"}, ruta=RECUPERAR))[0] == 200
                    m = await enlace(s, 1)
                    assert str(m["To"]) == ANTERIOR
                    ficha = re.search(r"/#recuperar/([\w-]{43})", m.get_body().get_content())[1]
                    assert (await pedir(cliente, base, {"correo": NUEVO, "clave": SUYA}, yo))[0] == 200
                    confirmar = {"ficha": codigo(await enlace(s, 2), NUEVO, "alumno")}
                    if quitar:
                        assert (await pedir(cliente, base, {"correo": "", "clave": SUYA}, yo))[0] == 200
                    estado = (await pedir(cliente, base, confirmar, ruta=CONFIRMAR))[0]
                    assert estado == (410 if quitar else 200), ("confirmar", quitar, estado)
                    estado = (await pedir(cliente, base, {"ficha": ficha, "nueva": "Otra clave 12 de prueba"}, ruta=RECUPERAR + "/poner"))[0]
                    assert estado == 410, ("recuperar", quitar, estado)
                with closing(sqlite3.connect(datos / "portal.db")) as bd:
                    assert correo(bd) == ("" if quitar else NUEVO)


async def suplente(cliente):
    """Cerrar las sesiones de administración cierra también lo que tuviera abierto como otra persona."""
    def preparar(a):
        a.crear_persona("otra", "Otra", "", "admin", cifrada="externa$$")
        a.otra = a.abrir_sesion(5)

    async with portales(preparar) as (a, _, datos, sesiones):
        async with rust(datos) as base:
            async def pide(ficha, metodo, ruta):
                async with cliente.request(metodo, base + "/api/" + ruta, headers={"Origin": base, "Cookie": "vdi_sesion=" + ficha}, json={}) as r:
                    return r.status, r.cookies.get("vdi_sesion")
            estado, galleta = await pide(sesiones["admin"], "POST", "personas/4/ver-como")
            assert estado == 200
            assert (await pide(galleta.value, "GET", "cuota"))[0] == 200
            assert (await pide(a.otra, "POST", "personas/1/sesiones"))[0] == 200
            assert (await pide(sesiones["admin"], "GET", "cuota"))[0] == 401
            estado = (await pide(galleta.value, "GET", "cuota"))[0]
            assert estado == 401, estado
            assert (await pide(sesiones["alumno"], "GET", "cuota"))[0] == 200


class Rota(Saml):
    """Cambia de certificado y, si se le pide, de nombre."""
    pedidos, nombre = 0, None

    async def metadatos(self, r):
        self.pedidos += 1
        return await super().metadatos(r)

    def xml(self):
        x = super().xml()
        return x.replace(self.url + "/idp", self.nombre) if self.nombre else x


async def metadatos():
    """Una vez al día se vuelven a leer los metadatos: un certificado retirado por el proveedor deja de valer."""
    s = await Rota().abrir()

    def envejecer(ruta):
        with closing(sqlite3.connect(ruta)) as bd:
            aj = json.loads(bd.execute("SELECT ajustes FROM proveedores").fetchone()[0])
            bd.execute("UPDATE proveedores SET ajustes=?", (json.dumps({**aj, "idp_cuando": time.time() - 90000}),))
            bd.commit()
            return aj["idp"]

    async def leidos(antes):
        async with asyncio.timeout(20):
            while s.pedidos == antes:
                await asyncio.sleep(.05)
        await asyncio.sleep(.5)

    try:
        async with portales() as (_, _, datos, sesiones):
            ids = {}

            async def portal(f):
                async with rust(datos) as base:
                    x = Lado(base, sesiones)
                    x.ids = ids
                    try:
                        assert (await x.admin.pide("POST", "acceso/ajustes/direccion", {"direccion": base})).status == 200
                        await f(x)
                    finally:
                        for n in x.abiertos:
                            await n.s.close()

            async def entra(x, esperado):
                r, _ = await entrar_saml.entra(x)
                assert r.headers["Location"] == esperado, r.headers["Location"]

            async def primera(x):
                await alta_proveedor(x, "saml", entrar_saml.ajustes(s))
                await entra(x, "/")
            await portal(primera)
            viejo = envejecer(datos / "portal.db")
            (s.k, s.cert), s.falso, n = s.falso, (s.k, s.cert), s.pedidos

            async def cambiado(x):
                await leidos(n)
                await entra(x, "/")
                s.mal = dict(otra_clave=True)       # la de antes
                await entra(x, "/#entrada/proveedor")
                s.mal = {}
            await portal(cambiado)
            nuevo = envejecer(datos / "portal.db")
            assert nuevo != viejo
            # Con otro nombre no es el mismo proveedor: se queda como estaba
            s.nombre, n = "https://malo.test/idp", s.pedidos
            (s.k, s.cert), s.falso = s.falso, (s.k, s.cert)

            async def ajeno(_):
                await leidos(n)
            await portal(ajeno)
            assert envejecer(datos / "portal.db") == nuevo
    finally:
        await s.cerrar()


PARTES = (vinculo, freno, repetida, buzones, suplente, metadatos)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=15)) as cliente:
        fallos = []
        for f in PARTES:
            if sys.argv[2:] and f.__name__ not in sys.argv[2:]:
                continue
            try:
                await (f(cliente) if f.__code__.co_argcount else f())
                print(f.__name__, "bien")
            except (AssertionError, TimeoutError) as e:
                fallos.append(f.__name__)
                print(f.__name__, "MAL", type(e).__name__, str(e)[:400])
        assert not fallos, fallos


if __name__ == "__main__":
    asyncio.run(principal())
