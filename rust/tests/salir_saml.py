"""Compara el cierre de sesión con SAML, pedido desde el portal y pedido por el proveedor."""
import asyncio
import json

from yarl import URL

from entrar_saml import ajustes, entra
from externos_base import comprobar_firma, pareja
from pruebas.servicios import Saml


async def salir(x, n):
    r = await n.pide("POST", "salir", {})
    assert r.status == 200 and not n.galleta("vdi_sesion"), r.status
    return json.loads(r.cuerpo).get("ir"), await x.ve(r)


async def desde_aqui(p, s):
    async def f(x):
        s.sp = f"{x.base}/api/acceso/saml/{x.ids['saml']}/metadatos"
        s.salidas.clear()
        r, n = await entra(x)
        ir, visto = await salir(x, n)
        assert ir.startswith(s.url + "/slo?") and not await n.quien()
        r = await n.abre(ir)                                # el simulado comprueba la firma
        assert r.status == 302 and s.salidas == [("id-gil", "_s-gil", s.sp)], (r.status, s.salidas)
        r = await n.abre(r.headers["Location"])
        assert r.headers["Location"] == "/"
        fin = await x.ve(r)
        # Con contraseña o viendo como otra persona, solo aquí
        ir, otro = await salir(x, x.nuevo("alumno"))
        assert not ir
        r, n = await entra(x)
        gil, a = await n.quien(), x.nuevo("admin")
        r = await a.pide("POST", f"personas/{gil['id']}/ver-como", {})
        assert r.status == 200
        ir, viendo = await salir(x, a)
        assert not ir
        return visto, fin, otro, viendo
    await p.dos(f)


async def sin_permiso(p, s):
    """No se va al proveedor en mantenimiento, con la opción quitada o si no sabe cerrar."""
    navegadores = [[(await entra(x))[1] for _ in range(3)] for x in p.lados]

    async def fuera(i):
        async def f(x):
            ir, visto = await salir(x, navegadores[p.lados.index(x)][i])
            assert not ir, ir
            return visto
        await p.dos(f, i)
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": True})
    await fuera(0)
    await p.admin("POST", "acceso/ajustes/mantenimiento", {"global": False})
    await p.proveedor("saml", dict(nombre="Portal", activo=True, ajustes=ajustes(s, salir=False)))
    await fuera(1)
    s.sin_salida = True
    await p.proveedor("saml", dict(nombre="Portal", activo=True, ajustes=ajustes(s)))
    await fuera(2)
    s.sin_salida = False
    await p.proveedor("saml", dict(nombre="Portal", activo=True, ajustes=ajustes(s)))


async def desde_alli(p, s):
    async def f(x):
        vuelta = f"{x.base}/api/acceso/saml/{x.ids['saml']}/salida"
        (_, n), docente, otro, visto = await entra(x), x.nuevo("docente"), x.nuevo(), []
        bueno = s.pide_salir(vuelta, "id-gil")
        malos = {
            "sin firma": s.pide_salir(vuelta, "id-gil", sin_firma=True), "otra clave": s.pide_salir(vuelta, "id-gil", clave=s.falso[0]), "caducada": s.pide_salir(vuelta, "id-gil", caduca=-600),
            "tocada": bueno.replace("RelayState=r", "RelayState=x"), "rota": vuelta + "?SAMLRequest=x&Signature=x", "larga": vuelta + "?SAMLRequest=" + "A" * 3000,
        }
        if x is p.lados[1]:         # más estricto que Python
            malos |= {
                "repetida": bueno + "&SAMLRequest=x", "disfrazada": bueno + "&SAML%52equest=x", "dos mensajes": bueno + "&SAMLResponse=x",
                "SHA-1": bueno.replace("xmldsig-more%23rsa-sha256", "xmldsig-more%23rsa-sha1"),
                "para otro": s.pide_salir(vuelta + "x", "id-gil").replace(vuelta + "x?", vuelta + "?"),
            }
        for nombre, url in malos.items():
            r = await otro.abre(url)
            assert r.status == 403, (nombre, x.base, r.status)
            if nombre != "larga" and len(visto) < 5:
                visto.append(await x.ve(r))
        for nada in (s.pide_salir(vuelta, "id-otro"), s.pide_salir(vuelta, "id-gil", "_s-otra")):
            r = await otro.abre(nada)
            assert r.headers["Location"].startswith(s.url + "/slo?SAMLResponse=")
            visto.append(await x.ve(r))
        assert (await n.quien())["usuario"] == "gil"
        r = await otro.abre(s.pide_salir(vuelta, "id-gil", "_s-gil"))
        q = URL(r.headers["Location"], encoded=True).query
        assert q["RelayState"] == "r" and q["Signature"] and not await n.quien() and await docente.quien()
        visto.append(await x.ve(r))
        comprobar_firma(r.headers["Location"], "SAMLResponse", (await otro.abre(f"/api/acceso/saml/{x.ids['saml']}/metadatos")).cuerpo)
        for nada in (vuelta, vuelta + "?SAMLResponse=x", vuelta.replace(x.ids["saml"], "nada") + "?SAMLRequest=x"):
            r = await otro.abre(nada)
            assert r.headers["Location"] == "/"
            visto.append(await x.ve(r))
        # Sin índice, todas las suyas
        dos = [(await entra(x))[1] for _ in range(2)]
        await otro.abre(s.pide_salir(vuelta, "id-gil"))
        assert not any([await m.quien() for m in dos])
        return visto
    await p.dos(f)


async def probar():
    s = await Saml().abrir()
    try:
        async with pareja() as p:
            await p.proveedor("saml", dict(tipo="saml", nombre="Portal", activo=True, ajustes=ajustes(s)))
            await sin_permiso(p, s)
            await desde_alli(p, s)
            await desde_aqui(p, s)         # al final: deja a administración sin sesión
        assert [x for x in p.tablas["registro"] if x[1] == "Sale desde Portal"], p.tablas["registro"]
    finally:
        await s.cerrar()


if __name__ == "__main__":
    asyncio.run(probar())
