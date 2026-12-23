"""Compara el correo obligatorio con el SMTP local de las pruebas."""
import asyncio
from contextlib import closing
import sqlite3
import time

import aiohttp
from cambiar_correo import BASE, CLAVE, NUEVO, codigo
from correo_smtp import REMITENTE, ajuste, relay
from solo_base import igual, portales, registro, rust
from vdi.almacen import cifrar


AJUSTE = "acceso/ajustes/correo_obligatorio"
LUEGO = "acceso/cuenta/correo/luego"
ADMIN = "admin@example.test"
DIA = 86400


async def pedir(cliente, portal, ruta, sesion=None, datos=None):
    cab = {"Origin": portal}
    if sesion:
        cab["Cookie"] = "vdi_sesion=" + sesion
    async with cliente.request("GET" if datos is None else "POST", portal + "/api/" + ruta,
                               headers=cab, json=datos) as r:
        return r.status, await r.json(), r.cookies.get("vdi_sesion")


async def pendiente(cliente, portal, sesion, falta):
    estado, cuerpo, _ = await pedir(cliente, portal, "yo", sesion)
    assert estado == 200 and cuerpo["persona"] and cuerpo["pendiente"] == ("correo" if falta else None), cuerpo
    estado, cuerpo, _ = await pedir(cliente, portal, "estado", sesion)
    if falta:
        assert estado == 403 and cuerpo == {
            "error": "Hay algo que debes aceptar en el portal antes de seguir.", "pendiente": "correo",
        }, (estado, cuerpo)
    else:
        assert estado == 200, (estado, cuerpo)


async def roles(cliente, portal, sesiones, esperados):
    estado, cuerpo, _ = await pedir(cliente, portal, "acceso/ajustes", sesiones["admin"])
    assert estado == 200 and cuerpo["correo_obligatorio"] == esperados, (estado, cuerpo)


def correo(a, smtp, admin=ADMIN):
    a.ajustar("direccion", BASE)
    a.ajustar("correo", ajuste(smtp, "no"))
    a.hacer("UPDATE personas SET correo=? WHERE usuario='admin'", admin)
    a.hacer("UPDATE personas SET clave=? WHERE usuario='alumno'", cifrar(CLAVE))


async def validacion(cliente):
    async with portales() as (_, original, datos, sesiones):
        async with rust(datos) as base:
            for rol, estado in ((None, 401), ("alumno", 403), ("docente", 403), ("gestor", 403), ("admin", 409)):
                await igual(cliente, original, base, sesiones, rol, "POST", AJUSTE, {"roles": ["alumno"]}, estado)
            for incorrecto in ("alumno", ["admin"], ["alumno", "admin"], [1], [["alumno"]], None):
                await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE, {"roles": incorrecto}, 400)
            await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE, {"roles": []}, 200)
            for url in (original, base):
                codigo, _, suplencia = await pedir(cliente, url, "personas/4/ver-como", sesiones["admin"], {})
                assert codigo == 200
                codigo, cuerpo, _ = await pedir(cliente, url, AJUSTE, suplencia.value, {"roles": ["alumno"]})
                assert codigo == 403 and cuerpo == {
                    "error": "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
                }
    with relay() as smtp:
        async with portales(lambda a: correo(a, smtp, admin="")) as (_, original, datos, sesiones):
            async with rust(datos) as base:
                await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE, {"roles": ["alumno"]}, 409)
        assert not smtp.ordenes


async def activar(cliente):
    with relay() as smtp:
        ahora = time.time()
        vencido, futuro = ahora - 8 * DIA, ahora + 3600

        def preparar(a):
            correo(a, smtp)
            a.hacer("UPDATE personas SET correo_pedido=? WHERE rol='docente'", vencido)
            a.hacer("UPDATE personas SET correo_pedido=?,correo_luego=? WHERE rol IN ('gestor','admin')",
                    vencido, futuro)

        async with portales(preparar) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                for url in (original, base):
                    await pendiente(cliente, url, sesiones["alumno"], False)
                    await pendiente(cliente, url, sesiones["docente"], False)
                await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE,
                            {"roles": ["docente", "alumno", "docente"]}, 200)
                for url in (original, base):
                    await roles(cliente, url, sesiones, ["alumno", "docente"])
                    await pendiente(cliente, url, sesiones["admin"], False)
                    await pendiente(cliente, url, sesiones["alumno"], False)
                    await pendiente(cliente, url, sesiones["docente"], True)
                    estado, cuerpo, _ = await pedir(cliente, url, LUEGO, sesiones["docente"], {})
                    assert estado == 409 and cuerpo == {
                        "error": "Ya no se puede dejar para luego. Si no te llega el enlace, pide a tu docente que ponga tu correo.",
                    }
                    estado, _, sesion = await pedir(cliente, url, "entrar", datos={"usuario": "alumno", "clave": CLAVE})
                    assert estado == 200 and sesion
                    await pendiente(cliente, url, sesion.value, True)
                    estado, cuerpo, _ = await pedir(cliente, url, LUEGO, sesion.value, {})
                    assert (estado, cuerpo) == (200, {"ok": True})
                    await pendiente(cliente, url, sesion.value, False)
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                for b in (a.db, bd):
                    plazos = {rol: (pedido, luego) for rol, pedido, luego in
                              b.execute("SELECT rol,correo_pedido,correo_luego FROM personas")}
                    pedido, luego = plazos["alumno"]
                    assert ahora <= pedido <= time.time() and pedido + DIA / 2 <= luego <= time.time() + DIA / 2
                    assert plazos["docente"] == (vencido, 0)
                    assert plazos["gestor"] == plazos["admin"] == (None, 0)

            async with rust(datos) as base:
                await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE, {"roles": []}, 200)
                for url in (original, base):
                    await roles(cliente, url, sesiones, [])
                    await pendiente(cliente, url, sesiones["docente"], False)
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                for b in (a.db, bd):
                    assert b.execute("SELECT COUNT(*) FROM personas WHERE correo_pedido IS NOT NULL OR correo_luego<>0").fetchone()[0] == 0
                    assert sum(f[1] == "Cambia a quién se pide el correo" for f in registro(b)) == 2
        assert len(smtp.mensajes) == 2
        for mensaje, cifrado in smtp.mensajes:
            assert not cifrado and str(mensaje["From"]) == f"Pupitre <{REMITENTE}>"
            assert str(mensaje["To"]) == ADMIN and mensaje["Subject"] == "Correo obligatorio en Pupitre"
            assert mensaje.get_body().get_content().strip() == (
                "Has activado el correo obligatorio. Si lees esto, los enlaces de confirmación llegan."
            )


async def caida(cliente):
    with relay(rechaza="mensaje") as smtp:
        obligados = ["alumno", "docente"]

        def preparar(a):
            correo(a, smtp)
            a.ajustar("correo_obligatorio", obligados)
            a.hacer("UPDATE personas SET correo_pedido=? WHERE rol IN ('alumno','docente')", time.time() - DIA)

        async with portales(preparar) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                for url in (original, base):
                    await pendiente(cliente, url, sesiones["alumno"], True)
                    await pendiente(cliente, url, sesiones["docente"], True)
                for url in (original, base):
                    estado, cuerpo, _ = await pedir(cliente, url, AJUSTE, sesiones["admin"],
                                                    {"roles": ["docente"]})
                    assert (estado, cuerpo) == (502, {"error": "El servidor de correo no ha aceptado el mensaje."})
                    await roles(cliente, url, sesiones, obligados)
                    # Un envío fallido deja entrar y no gasta la posibilidad de confirmar.
                    estado, cuerpo, _ = await pedir(cliente, url, "acceso/cuenta/correo", sesiones["alumno"],
                                                    {"correo": NUEVO, "clave": CLAVE})
                    assert (estado, cuerpo) == (200, {"ok": True, "enviado": False, "fallo": True})
                    await pendiente(cliente, url, sesiones["alumno"], False)
                    await pendiente(cliente, url, sesiones["docente"], False)
                assert not smtp.mensajes
                smtp.rechaza = ""
                await igual(cliente, original, base, sesiones, "admin", "POST", AJUSTE, {"roles": obligados}, 200)
                for url in (original, base):
                    await pendiente(cliente, url, sesiones["alumno"], True)
                    estado, cuerpo, _ = await pedir(cliente, url, "acceso/cuenta/correo", sesiones["alumno"],
                                                    {"correo": NUEVO, "clave": CLAVE})
                    assert (estado, cuerpo) == (200, {"ok": True, "enviado": True})
                    ficha = codigo(smtp.mensajes[-1][0], NUEVO, "alumno")
                    estado, cuerpo, _ = await pedir(cliente, url, "acceso/correo/confirmar", datos={"ficha": ficha})
                    assert (estado, cuerpo) == (200, {"ok": True})
                    await pendiente(cliente, url, sesiones["alumno"], False)
                    await pendiente(cliente, url, sesiones["docente"], True)
            with closing(sqlite3.connect(datos / "portal.db")) as bd:
                for b in (a.db, bd):
                    assert b.execute("SELECT COUNT(*) FROM fichas WHERE tipo='correo'").fetchone()[0] == 0


async def probar():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=10)) as cliente:
        await validacion(cliente)
        await activar(cliente)
        await caida(cliente)


if __name__ == "__main__":
    asyncio.run(probar())
