"""Todas las rutas del catálogo niegan en Rust lo mismo que en Python: sin sesión, con un rol que no llega,
con la contraseña por cambiar, viendo el portal como otra persona, con la cuenta desactivada, con las
condiciones sin aceptar y con una clave de API que solo deja leer. Solo se pide lo que hay que negar."""
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

import aiohttp
from solo_base import ROLES, portales, rust
from vdi import web

CATALOGO = Path(__file__).resolve().parents[1] / "src/bin/pupitre/solo/referencia_api.json"
# Aquí, quien no alcanza el objeto recibe 404 antes de mirar el papel, o la parte entera no existe para él.
ESCONDIDAS = ("/api/cuidado/discos/", "/api/cuidado/plantillas/", "/api/graficas")
# Lo que hace falta para leerlas y aceptarlas, o para irse.
ANTES_DE_ACEPTAR = ("/api/clave", "/api/acceso/condiciones", "/api/acceso/cuenta")
RANGO = {"alumno": 0, "docente": 1, "gestor": 2, "admin": 3}


def extras(sesiones):
    """Una cuenta de cada rol con la contraseña por cambiar, y administración viendo como cada rol."""
    def preparar(a):
        admin = a.uno("SELECT id FROM personas WHERE usuario='admin'")["id"]
        sesiones_admin = a.abrir_sesion(admin)
        for rol in ROLES:
            i = a.crear_persona("nueva-" + rol, rol.title(), "A", rol, cifrada="externa$$")[0]
            a.hacer("UPDATE personas SET cambiar=1 WHERE id=?", i)
            sesiones["cambiar", rol] = a.abrir_sesion(i)
            ficha = a.abrir_sesion(a.uno("SELECT id FROM personas WHERE usuario=?", rol)["id"])
            a.hacer("INSERT INTO suplencias VALUES(?,?,?)", hashlib.sha256(ficha.encode()).hexdigest(), admin, hashlib.sha256(sesiones_admin.encode()).hexdigest())
            sesiones["como", rol] = ficha
        a.hacer("INSERT INTO ajustes(clave,valor) VALUES('condiciones',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
                json.dumps({"activas": True, "version": 2, "texto": "Normas"}))
        a.hacer("UPDATE personas SET condiciones=2")

        def clave(numero, persona, permiso):
            texto = f"pup_prueba_{numero:04}"
            a.hacer("INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(?,?,'G',?,?,?,?,?)",
                    numero, persona, hashlib.sha256(("api:" + texto).encode()).hexdigest(), texto[-4:], permiso, time.time(), time.time() + 3600)
            return texto

        for n, rol in enumerate(ROLES):
            baja = a.crear_persona("baja-" + rol, rol.title(), "A", rol, cifrada="externa$$")[0]
            sesiones["baja", rol] = a.abrir_sesion(baja)
            sesiones["baja con clave", rol] = clave(10 + n, baja, "todo")
            a.hacer("UPDATE personas SET condiciones=2,activa=0 WHERE id=?", baja)
            falta = a.crear_persona("falta-" + rol, rol.title(), "A", rol, cifrada="externa$$")[0]
            a.hacer("UPDATE personas SET condiciones=1 WHERE id=?", falta)
            sesiones["falta", rol] = a.abrir_sesion(falta)
            sesiones["clave", rol] = clave(20 + n, a.uno("SELECT id FROM personas WHERE usuario=?", rol)["id"], "lectura")
    return preparar


# De lo más corriente a lo más raro: el primero que encaje con el patrón de la ruta en Python.
VALORES = ("no-existe", "0" * 32, "0" * 16, "0" * 12, "0" * 8, "999999", "9999", "1", "a")


# Las que piden algo distinto en cada hueco.
APARTE = {"/api/escritorios/{id}/{accion}": "/api/escritorios/no-existe/encender", "/api/nodos/{id}": "/api/nodos/999999", "/api/nodos/{id}/confirmar": "/api/nodos/999999/confirmar",
          "/api/recursos/escritorio/{id}/{que}": "/api/recursos/escritorio/no-existe/redes",
          "/api/examenes/grabacion/{pase}/{n}": "/api/examenes/grabacion/" + "x" * 24 + "/1"}


def concreta(ruta, valor):
    return re.sub(r"\{[^}]*\}", valor, ruta)


def vedadas():
    """Lo que Python no deja hacer mirando como otra persona, y un valor que encaje en cada hueco de sus rutas."""
    import tempfile
    from pruebas.test_portal import Falso
    with tempfile.TemporaryDirectory() as t:
        app = web.montar(Path(t), Falso())
        salida = {(r.method, r.resource.canonical) for r in app.router.routes()
                  if r.handler.__name__ in web.VEDADO or getattr(r.handler, "en_persona", False)}
        huecos = {}
        for r in app.router.routes():
            patron = r.resource.get_info().get("pattern")
            if patron:
                huecos[r.resource.canonical] = APARTE.get(r.resource.canonical) or next((c for c in (concreta(r.resource.canonical, v) for v in VALORES) if patron.fullmatch(c)), None)
        app[web.PORTAL].a.db.close()
    return salida, huecos


async def pedir(cliente, url, ficha, metodo, ruta):
    cabeceras = {"Origin": url}
    if ficha and ficha.startswith("pup_"):
        cabeceras["Authorization"] = "Bearer " + ficha
    elif ficha:
        cabeceras["Cookie"] = "vdi_sesion=" + ficha
    datos = None if metodo == "GET" else {}
    async with cliente.request(metodo, url + ruta, headers=cabeceras, json=datos, allow_redirects=False) as r:
        cuerpo = await r.text()
        try:
            cuerpo = json.loads(cuerpo)
        except ValueError:
            pass
        return r.status, {k: r.headers.getall(k, []) for k in (*web.CABECERAS, "Content-Type", "Cache-Control", "Set-Cookie")}, cuerpo


async def main():
    catalogo = [f for f in json.loads(CATALOGO.read_text(encoding="utf-8")) if f["rol"]]
    nuevas = [f for f in catalogo if f.get("solo_rust")]
    comunes = [f for f in catalogo if not f.get("solo_rust")]
    personales, huecos = vedadas()
    sin_valor = [r for r, c in huecos.items() if c is None]
    assert not sin_valor, sin_valor
    assert personales
    sesiones, fallos, cuenta = {}, [], 0
    preparar = extras(sesiones)
    fichas = {}
    def todo(a):
        preparar(a)
    async with portales(todo) as (_, original, datos, base_sesiones), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        fichas.update(base_sesiones)
        fichas.update(sesiones)
        async with rust(datos) as base:
            async def mirar(quien, f, codigo, python=True):
                nonlocal cuenta
                cuenta += 1
                ruta = huecos.get(f["ruta"]) or APARTE.get(f["ruta"]) or concreta(f["ruta"], VALORES[0])
                rs = await pedir(cliente, base, fichas.get(quien), f["metodo"], ruta)
                # Las que solo tiene Rust no tienen patrón en Python: se prueba con otro valor hasta que una la reconozca.
                for v in VALORES[1:]:
                    if python or rs[0] != 501:
                        break
                    rs = await pedir(cliente, base, fichas.get(quien), f["metodo"], concreta(f["ruta"], v))
                if python:
                    py = await pedir(cliente, original, fichas.get(quien), f["metodo"], ruta)
                    if py != rs:
                        fallos.append((quien, f["metodo"], f["ruta"], "python", py[0], py[2], "rust", rs[0], rs[2]))
                        return
                if rs[0] != codigo and not (codigo == 403 and rs[0] == 404 and f["ruta"].startswith(ESCONDIDAS)):
                    fallos.append((quien, f["metodo"], f["ruta"], "se esperaba", codigo, "rust", rs[0], rs[2]))
            for f, python in [(f, True) for f in comunes] + [(f, False) for f in nuevas]:
                await mirar(None, f, 401, python)
                for rol in ROLES:
                    if RANGO[rol] < RANGO[f["rol"]]:
                        await mirar(rol, f, 403, python)
                    # la única que se puede con la contraseña por cambiar es la de cambiarla
                    if f["ruta"] != "/api/clave":
                        await mirar(("cambiar", rol), f, 403, python)
                for rol in ROLES:
                    await mirar(("baja", rol), f, 401, python)
                    await mirar(("baja con clave", rol), f, 401, python)
                    # administración no tiene que aceptarlas
                    if rol != "admin" and f["ruta"] not in ANTES_DE_ACEPTAR:
                        await mirar(("falta", rol), f, 403, python)
                    if rol == "alumno":
                        await mirar(("clave", rol), f, 401, python)
                    elif f["metodo"] != "GET" and f["permiso"] != "lectura":
                        await mirar(("clave", rol), f, 403, python)
                if (f["metodo"], f["ruta"]) in personales:
                    for rol in ROLES:
                        await mirar(("como", rol), f, 403, python)
    resumen = {}
    for quien, metodo, ruta, contra, *resto in fallos:
        resumen.setdefault((metodo, ruta, contra, str(resto)[:200]), []).append(quien)
    for (metodo, ruta, contra, resto), quienes in resumen.items():
        print(metodo, ruta, contra, resto, quienes[:6])
    print(f"{len(catalogo)} rutas, {cuenta} peticiones negadas, {len(personales)} solo en persona, {len(fallos)} distintas")
    assert not fallos


asyncio.run(main())
