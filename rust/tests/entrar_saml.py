"""Compara la entrada con SAML y sus ataques: firma, envoltura, comentarios, destino, plazos y repeticiones."""
import asyncio
import base64
import json
import re
import zlib
import urllib.parse

from externos_base import CLAVE, comprobar_firma, final, formulario, pareja
from pruebas.servicios import Saml



def ajustes(s, **mas):
    return dict(metadatos_url=s.url + "/metadatos", alta=True, rol="", atributo_grupos="grupos", reglas=[dict(valor="profes", rol="docente")], **mas)


async def ida(x, n, d=None):
    """(dirección, campos) del formulario con que contesta el proveedor."""
    d = d or (await n.abre(f"/api/acceso/ir/{x.ids['saml']}")).headers["Location"]
    return formulario((await n.abre(d)).cuerpo.decode())


async def manda(x, acs, campos, **mas):
    """Llega de otra web: sin galletas y con otro origen."""
    return await x.nuevo().abre(acs, "POST", data=campos, headers={"Origin": "https://idp.test", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", **mas})


async def entra(x, n=None, cambia=lambda acs, c: (acs, c)):
    n = n or x.nuevo()
    r = await manda(x, *cambia(*await ida(x, n)))
    if r.headers["Location"].startswith("/api/acceso/fin?"):
        r = await n.abre(r.headers["Location"])
    return r, n


async def casa(p, esperado, que="", cambia=lambda acs, c: (acs, c)):
    async def f(x):
        r, n = await entra(x, cambia=cambia)
        assert r.headers["Location"] == esperado, (que, x.base, r.headers["Location"])
        yo = await n.quien()
        assert bool(yo) == (esperado == "/"), (que, yo)
        return await x.ve(r), yo and {k: yo[k] for k in ("id", "usuario", "nombre", "rol", "grupo")}
    return await p.dos(f, que)


async def solo_rust(p, que, cambia=lambda acs, c: (acs, c)):
    """Python lo deja pasar o contesta otra cosa: aquí se exige rechazarlo."""
    x = p.lados[1]
    r, n = await entra(x, cambia=cambia)
    assert r.headers["Location"] == "/#entrada/proveedor" and not await n.quien(), (que, r.headers["Location"])


async def camino(p, s):
    async def f(x):
        n, visto = x.nuevo(), []
        r = await n.abre(f"/api/acceso/ir/{x.ids['saml']}?RelayState=https://malo.test")
        assert "malo.test" not in r.headers["Location"] and r.headers["Location"].startswith(s.url + "/sso?")
        visto.append(await x.ve(r))
        acs, campos = formulario((await n.abre(r.headers["Location"])).cuerpo.decode())
        r = await manda(x, acs, campos)
        assert r.headers["Location"].startswith("/api/acceso/fin?f=")
        visto.append(await x.ve(r))
        fin = r.headers["Location"]
        # La misma respuesta otra vez, y el último paso desde otro navegador: gastan lo suyo y no entran
        visto.append(await x.ve(await manda(x, acs, campos)))
        otro = x.nuevo()
        visto.append(await final(await otro.abre(fin)))
        visto.append(await final(await n.abre(fin)))
        assert not await otro.quien() and not await n.quien()
        assert [v[0] for v in visto[3:]] == ["/#entrada/caducado"] * 2 and visto[2][1][0] == "/#entrada/caducado"
        # Con otra ida abierta, la respuesta de la primera no vale aunque se cambie el RelayState
        (acs, uno), (_, dos) = await ida(x, n), await ida(x, n)
        visto.append(await final(await manda(x, acs, {**uno, "RelayState": dos["RelayState"]})))
        assert visto[-1][0] == "/#entrada/proveedor"
        # RelayState ajeno, campos que faltan, otro proveedor y otro tipo de cuerpo
        for datos in ({**uno, "RelayState": "https://malo.test"}, {"RelayState": uno["RelayState"]}, {}, {"SAMLResponse": uno["SAMLResponse"]}):
            visto.append(await final(await manda(x, acs, datos)))
        acs, campos = await ida(x, n)
        visto.append(await final(await manda(x, acs.replace(x.ids["saml"], x.ids["otro"]), campos)))
        visto.append(await final(await manda(x, acs, json.dumps(campos), **{"Content-Type": "application/json"})))
        assert {v[0] for v in visto[6:]} == {"/#entrada/caducado"}, visto[6:]
        r = await manda(x, acs, {"SAMLResponse": "A" * 300_000, "RelayState": "x"})
        assert r.status == 413
        # La excepción de origen es solo para esa ruta
        for ruta in ("salir", f"acceso/vincular/{x.ids['saml']}"):
            r = await x.nuevo("admin").abre("/api/" + ruta, "POST", json={}, headers={"Origin": "https://idp.test"})
            assert r.status == 403
        r = await n.abre(f"/api/acceso/saml/{x.ids['saml']}")
        assert r.status in (405, 501)
        # Vincular
        a = x.nuevo("admin")
        r = await a.pide("POST", f"acceso/vincular/{x.ids['saml']}", {"clave": CLAVE})
        visto.append(await x.ve(r))
        r, _ = await entra_en(x, a, json.loads(r.cuerpo)["ir"])
        assert r.headers["Location"] == "/#vinculada"
        visto.append(await x.ve(r))
        return visto
    await p.dos(f)
    _, yo = await casa(p, "/")
    assert yo["id"] == 1


async def entra_en(x, n, url):
    r = await manda(x, *await ida(x, n, url))
    return await n.abre(r.headers["Location"]), n


ATAQUES = {
    "sin firma": dict(sin_firma=True), "otra clave": dict(otra_clave=True), "nombre cambiado": dict(tocar=("id-mal", "id-jefa")), "rol cambiado": dict(tocar=("Mal Mal", "Otro")), "otro destinatario": dict(destinatario="https://otra.test"),
    "sin destinatario": dict(sin_destinatario=True), "otro emisor": dict(emisor="https://malo.test"), "caducada": dict(desfase=-3600), "futura": dict(desfase=3600), "otra petición": dict(peticion="_otra"), "sin petición": dict(peticion=""),
    "envuelta junta": dict(envolver="junta"), "envuelta en consejo": dict(envolver="consejo"), "entidades": dict(delante='<!DOCTYPE x [<!ENTITY a "b">]>'), "comentario puesto": dict(tocar=("id-mal", "id-m<!-- -->al x")),
    "pasajero": dict(formato="urn:oasis:names:tc:SAML:2.0:nameid-format:transient"),
}


def en_respuesta(de, a, veces=1):
    """Cambia lo que rodea a la aserción firmada."""
    def f(acs, c):
        x = base64.b64decode(c["SAMLResponse"]).decode()
        assert re.search(de, x), de
        return acs, {**c, "SAMLResponse": base64.b64encode(re.sub(de, a, x, count=veces).encode()).decode()}
    return f


async def ataques(p, s):
    antes, s.quien = s.quien, {"uid": "mal", "mail": "mal@centro.test", "displayName": "Mal Mal", "grupos": ["profes"]}
    for nombre, mal in ATAQUES.items():
        s.mal = mal
        await casa(p, "/#entrada/proveedor", nombre)
    s.mal = {}
    await casa(p, "/#entrada/proveedor", "destino", en_respuesta('Destination="[^"]+"', 'Destination="https://otra.test/acs"'))
    await casa(p, "/#entrada/proveedor", "emisor de fuera", en_respuesta("/idp</saml:Issuer>", "/otro</saml:Issuer>"))
    await casa(p, "/#entrada/proveedor", "no ha ido bien", en_respuesta("status:Success", "status:Requester"))
    await casa(p, "/#entrada/proveedor", "contesta a otra", en_respuesta('InResponseTo="[^"]+"', 'InResponseTo="_otra"'))
    await casa(p, "/#entrada/proveedor", "no es base64", lambda acs, c: (acs, {**c, "SAMLResponse": "$$$"}))
    await casa(p, "/#entrada/proveedor", "no es XML", lambda acs, c: (acs, {**c, "SAMLResponse": base64.b64encode(b"<a").decode()}))
    # Solo se acepta lo que ha firmado el proveedor. Estos se miran solo en Rust: Python usa otro mensaje o es más permisivo
    firma = r"(?s)(<ds:Signature .*?</ds:Signature>)"
    await solo_rust(p, "sin firma dentro", en_respuesta(firma, ""))
    await solo_rust(p, "firma fuera de su sitio", en_respuesta(r"(?s)<samlp:Status>(.*?)(<ds:Signature .*?</ds:Signature>)", r"\2<samlp:Status>\1"))
    await solo_rust(p, "dos firmas", en_respuesta(firma, r"\1\1"))
    await solo_rust(p, "firma sin referencia", en_respuesta('<ds:Reference URI="[^"]*"', '<ds:Reference URI=""'))
    await solo_rust(p, "HMAC", en_respuesta("2001/04/xmldsig-more#rsa-sha256", "2001/04/xmldsig-more#hmac-sha256"))
    await solo_rust(p, "SHA-1", en_respuesta("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "http://www.w3.org/2000/09/xmldsig#rsa-sha1"))
    await solo_rust(p, "identificador repetido", en_respuesta('<samlp:Status>', r'<samlp:Extensions><x ID="_a1"/><x ID="_a1"/></samlp:Extensions><samlp:Status>'))
    await solo_rust(p, "instrucción", en_respuesta('<samlp:Status>', '<?x y?><samlp:Status>'))
    await solo_rust(p, "certificado del atacante", en_falso(s))
    # Con el comentario firmado, el nombre es el entero y no el primer trozo
    s.quien, s.mal = antes, dict(nombre="id-jefa<!-- -->.malo")
    for x in p.lados:
        await entra(x)
    s.mal = {}
    await casa(p, "/")


def en_falso(s):
    """Firmada con la clave del atacante y con su certificado dentro, como si bastara con traerlo."""
    def f(acs, c):
        from onelogin.saml2.utils import OneLogin_Saml2_Utils as U
        x = base64.b64decode(c["SAMLResponse"]).decode()
        a = re.search(r"(?s)<saml:Assertion .*</saml:Assertion>", x)[0]
        limpia = re.sub(r"(?s)<ds:Signature .*?</ds:Signature>", "", a)
        k, cert = s.falso
        otra = U.add_sign(limpia, k, cert, sign_algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", digest_algorithm="http://www.w3.org/2001/04/xmlenc#sha256").decode()
        return acs, {**c, "SAMLResponse": base64.b64encode(x.replace(a, otra).encode()).decode()}
    return f


async def firmando(p, s):
    """La petición firmada se comprueba con el certificado de los metadatos."""
    await p.proveedor("saml", dict(nombre="Portal", activo=True, ajustes=ajustes(s, firmar=True)))

    async def f(x):
        n = x.nuevo()
        r = await n.abre(f"/api/acceso/ir/{x.ids['saml']}")
        url = r.headers["Location"]
        comprobar_firma(url, "SAMLRequest", (await n.abre(f"/api/acceso/saml/{x.ids['saml']}/metadatos")).cuerpo)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        xml = zlib.decompress(base64.b64decode(q["SAMLRequest"][0]), -15).decode()
        return await x.ve(r), set(re.findall(r"<(\w+:\w+)", xml))
    await p.dos(f)
    await casa(p, "/")


async def probar(parte):
    s = await Saml().abrir()
    try:
        async with pareja() as p:
            d = dict(tipo="saml", nombre="Portal", activo=True, ajustes=ajustes(s))
            await p.proveedor("saml", d)
            await p.proveedor("otro", {**d, "nombre": "Otro"})
            if parte == "ataques":
                await ataques(p, s)
            else:
                await camino(p, s)
                await firmando(p, s)
        externos = [x[1].partition("|")[2] for x in p.tablas["identidades"]]
        assert "id-jefa" not in externos and "id-mal" not in externos, externos
        assert ("id-jefa.malo" in externos) == (parte == "ataques"), externos
        assert not [x for x in p.tablas["personas"] if x[0].startswith("mal")]
    finally:
        await s.cerrar()


if __name__ == "__main__":
    asyncio.run(probar("camino"))
