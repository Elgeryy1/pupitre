"""«Hora punta». Solo la tiene Rust, así que no se compara con Python: se comprueba lo que promete, contra webs de mentira en 127.0.0.1.
El portal llega a ellas como con el motor simulado: «pasos/<uuid>» dice a qué puerto lleva cada puerto de la máquina."""
import asyncio
from contextlib import closing
import json
import os
import sqlite3
import ssl
import subprocess
import time

import aiohttp

os.environ.update(VDI_PRUEBA_COMPARTIDA="1", VDI_PRUEBA_PRISA="10", VDI_PRUEBA_SIN_REPASOS="1")
from solo_base import portales, rust                       # borra las variables VDI_ de fuera al importarse
os.environ.update(VDI_PRUEBA_COMPARTIDA="1", VDI_PRUEBA_PRISA="10", VDI_PRUEBA_SIN_REPASOS="1")


async def tardar(lee, segundos):
    """Espera, salvo que quien pide cuelgue antes."""
    try:
        if await asyncio.wait_for(lee.read(1), segundos) == b"":
            raise ConnectionError
    except TimeoutError:
        pass


class Web:
    """Una web que se porta como diga «modo». Apunta todo lo que le llega."""
    def __init__(self):
        self.modo, self.cabe, self.fuera = "rapido", 5, 0
        self.pedidas, self.activas, self.maximo = [], 0, 0

    def de_cero(self, modo):
        self.modo, self.pedidas, self.maximo = modo, [], 0

    async def atender(self, lee, escribe):
        self.activas += 1
        try:
            cabecera = await lee.readuntil(b"\r\n\r\n")
            self.pedidas.append(cabecera.decode("latin-1"))
            self.maximo = max(self.maximo, self.activas)
            ok = b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nhola"
            if self.modo == "lento":
                await tardar(lee, 2.4)
            elif self.modo == "satura":
                await tardar(lee, 2.4 if self.activas > self.cabe else 1)
            elif self.modo == "fuera":
                ok = f"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:{self.fuera}/\r\nContent-Length: 0\r\n\r\n".encode()
            elif self.modo == "falta":
                ok = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"
            elif self.modo == "corta":
                return
            elif self.modo == "no_cierra":
                escribe.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\nalgo")
                await lee.read()
                return
            elif self.modo == "infinita":
                escribe.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
                trozo = b"4000\r\n" + b"x" * 0x4000 + b"\r\n"
                while not escribe.is_closing():
                    escribe.write(trozo)
                    await escribe.drain()
                return
            escribe.write(ok)
            await escribe.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.activas -= 1
            escribe.close()


async def abrir(web, **k):
    s = await asyncio.start_server(web.atender, "127.0.0.1", 0, **k)
    return s, s.sockets[0].getsockname()[1]


ESCRITORIOS = (("uno", 4, "listo"), ("dos", 4, "listo"), ("quieto", 4, "apagado"), ("ajeno", 5, "listo"), ("profe", 3, "listo"), ("vecino", 6, "listo"))


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("ajena", "Ajena", "B", "alumno", cifrada="externa$$")
    a.crear_persona("vecina", "Vecina", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,3)")
    for i, dueno, estado in ESCRITORIOS:
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,encendido) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada',?,0,1)",
                i, i.title(), dueno, dueno, "u-" + i, "vdi-" + i, estado)


class Portal:
    def __init__(self, cliente, base, sesiones, datos):
        self.c, self.base, self.sesiones, self.datos = cliente, base, sesiones, datos

    async def pedir(self, rol, metodo, ruta, s=200, d=None, **cab):
        h = {"Origin": self.base, **cab}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        if metodo == "POST" and d is None:
            d = {}
        async with self.c.request(metodo, self.base + "/api/" + ruta, headers=h, json=d) as r:
            cuerpo = await r.read()
            assert s is None or r.status == s, (rol, metodo, ruta, r.status, cuerpo[:400])
            return r.status, json.loads(cuerpo) if cuerpo else None

    def sql(self, sql, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=10)) as db, db:
            return db.execute(sql, args).fetchall()

    def uso(self, nombre, **x):
        (self.datos / "uso" / (".nuevo")).write_text(json.dumps(x))
        os.replace(self.datos / "uso" / ".nuevo", self.datos / "uso" / nombre)

    async def topes(self, visitas=50, por_segundo=200, segundos=3):
        await self.pedir("admin", "POST", "hora-punta/topes", d=dict(visitas=visitas, por_segundo=por_segundo, segundos=segundos))

    async def lanzar(self, rol="alumno", i="uno", nivel="punta", puerto=8000, ruta="/"):
        """Espera a que acabe el descanso de la prueba anterior."""
        fin = time.time() + 30
        while True:
            s, x = await self.pedir(rol, "POST", "hora-punta/" + i, None, dict(nivel=nivel, puerto=puerto, ruta=ruta))
            if s != 429 or time.time() > fin:
                assert s == 200, (s, x)
                return
            await asyncio.sleep(.2)

    async def ver(self, rol="alumno", i="uno"):
        return (await self.pedir(rol, "GET", "hora-punta/" + i))[1]

    async def terminada(self, rol="alumno", i="uno", plazo=90):
        fin = time.time() + plazo
        while (x := await self.ver(rol, i))["en_curso"]:
            assert time.time() < fin, x["en_curso"]
            await asyncio.sleep(.2)
        return x["pruebas"][0]

    async def prueba(self, **k):
        await self.lanzar(**k)
        return await self.terminada(k.get("rol", "alumno"), k.get("i", "uno"))


async def permisos(p, web):
    await p.topes()
    for rol, s in ((None, 401), ("alumno", 200), ("docente", 200), ("gestor", 200), ("admin", 200), ("vecina", 404), ("ajena", 404)):
        await p.pedir(rol, "GET", "hora-punta/uno", s)
    for rol, s in ((None, 401), ("vecina", 404), ("ajena", 404)):
        await p.pedir(rol, "POST", "hora-punta/uno", s, dict(nivel="punta", puerto=8000))
        await p.pedir(rol, "POST", "hora-punta/uno/parar", s)
    await p.pedir("alumno", "POST", "hora-punta/profe", 404, dict(nivel="punta", puerto=8000))
    await p.pedir("docente", "POST", "hora-punta/ajeno", 404, dict(nivel="punta", puerto=8000))
    await p.pedir("alumno", "POST", "hora-punta/nada", 404, dict(nivel="punta", puerto=8000))
    await p.pedir("alumno", "POST", "hora-punta/uno", 403, dict(nivel="punta", puerto=8000), Origin="http://otra.invalid")
    await p.pedir("alumno", "POST", "hora-punta/quieto", 409, dict(nivel="punta", puerto=8000))
    # El destino no se escribe: solo puerto de la lista y ruta corta.
    for mala in (dict(puerto=22), dict(puerto=3389), dict(puerto=10022), dict(puerto="8000"), dict(puerto=8000, url="http://otra.invalid/"),
                 dict(puerto=8000, host="169.254.169.254"), dict(puerto=8000, ruta="//otra.invalid/"), dict(puerto=8000, ruta="http://otra.invalid/"),
                 dict(puerto=8000, ruta="/a b"), dict(puerto=8000, ruta="/\r\nX: y"), dict(puerto=8000, ruta="/" + "a" * 100),
                 dict(puerto=8000, metodo="POST"), dict(puerto=8000, visitas=9999), dict(puerto=8000, nivel="bestia"), {}):
        await p.pedir("alumno", "POST", "hora-punta/uno", 400, {"nivel": "punta", **mala} if mala else mala)
    # Topes: solo administración y solo hacia abajo.
    for rol in ("alumno", "docente", "gestor"):
        await p.pedir(rol, "POST", "hora-punta/topes", 403, dict(visitas=1, por_segundo=1, segundos=3))
        await p.pedir(rol, "GET", "hora-punta/topes", 403)
    for x in (dict(visitas=51, por_segundo=1, segundos=3), dict(visitas=1, por_segundo=201, segundos=3), dict(visitas=1, por_segundo=1, segundos=61), dict(visitas=0, por_segundo=1, segundos=3)):
        await p.pedir("admin", "POST", "hora-punta/topes", 400, x)
    p.sql("UPDATE ajustes SET valor=? WHERE clave='hora_punta'", json.dumps(dict(visitas=9999, por_segundo=9999, segundos=9999)))
    assert (await p.pedir("admin", "GET", "hora-punta/topes"))[1] == dict(visitas=50, por_segundo=200, segundos=60)
    await p.pedir("alumno", "GET", "hora-punta", 403)
    assert not web.pedidas, web.pedidas[:2]
    assert not p.sql("SELECT * FROM pruebas_carga")


async def webs(p, web, fuera):
    await p.topes(segundos=3)
    web.de_cero("rapido")
    r = await p.prueba(ruta="/index.html?x=1")
    assert r["fin"] == "completa" and r["aguanta"] > 20 and "Aguanta bien las" in r["resumen"], r
    assert r["totales"]["bien"] == len(web.pedidas) or len(web.pedidas) - r["totales"]["bien"] <= 50, (r["totales"], len(web.pedidas))
    assert all(x.startswith("GET /index.html?x=1 HTTP/1.1\r\n") and "host: localhost:8000\r\n" in x.lower() for x in web.pedidas)
    assert web.maximo <= 50 and len(web.pedidas) <= 200 * 4, (web.maximo, len(web.pedidas))
    assert r["serie"] and r["serie"][0]["cpu"] == 100 and r["serie"][0]["ram"] == 40 and r["serie"][0]["mitad"] is not None, r["serie"]
    assert p.sql("SELECT que FROM registro ORDER BY rowid DESC LIMIT 1")[0][0] == "Lanza una prueba «Hora punta» al puerto 8000 de «Uno» de alumno"

    # Topes bajados: se notan en la web.
    await p.topes(visitas=4, por_segundo=10, segundos=3)
    web.de_cero("lento")
    r = await p.prueba()
    assert web.maximo <= 4 and r["visitas"] == 4 and r["por_segundo"] == 10, (web.maximo, r)
    web.de_cero("rapido")
    await p.prueba()
    assert len(web.pedidas) <= 10 * 3 + 6, len(web.pedidas)
    await p.topes(segundos=3)

    # Redirige fuera: se cuenta y no se sigue.
    web.de_cero("fuera")
    r = await p.prueba()
    assert r["totales"]["redirigidas"] > 0 and r["totales"]["bien"] == 0 and "redirecciones" in r["resumen"] and fuera.pedidas == [], (r, fuera.pedidas)

    web.de_cero("corta")
    r = await p.prueba()
    assert r["aguanta"] == 0 and r["totales"]["cortadas"] > 0 and "cortafuegos" in r["resumen"] and "8000" in r["resumen"], r
    web.de_cero("falta")
    r = await p.prueba()
    assert "404" in r["resumen"], r
    web.de_cero("infinita")
    inicio = time.time()
    r = await p.prueba()
    assert r["totales"]["bien"] > 0 and time.time() - inicio < 40, r

    await p.topes(segundos=7)
    web.de_cero("no_cierra")
    r = await p.prueba()
    assert r["totales"]["tarde"] > 0 and r["totales"]["bien"] == 0, r
    await asyncio.sleep(.5)
    assert web.activas == 0, web.activas

    # Se satura a partir de cinco, con el procesador al máximo: dice hasta dónde y por qué.
    await p.topes(segundos=10)
    web.de_cero("satura")
    r = await p.prueba(nivel="clase")
    assert 3 <= r["aguanta"] <= 10 and "más de 2 segundos" in r["resumen"] and "procesador del escritorio está al 100 %" in r["resumen"], r
    p.uso("u-uno", cpu=20, ram=40)
    r2 = await p.prueba(nivel="clase")
    assert "no se puede saber la causa" in r2["resumen"], r2
    web.de_cero("rapido")
    r3 = await p.prueba(nivel="clase")
    assert r3["comparacion"].startswith("Ahora aguanta al menos 30"), (r3["comparacion"], r3["aguanta"])
    p.uso("u-uno", cpu=100, ram=40)


async def cifrada(p, tls):
    await p.topes()
    tls.de_cero("rapido")
    r = await p.prueba(puerto=443)
    assert r["totales"]["bien"] > 0, r


async def parar_y_cortes(p, web):
    await p.topes(segundos=60)
    web.de_cero("lento")
    await p.lanzar()
    await asyncio.sleep(2)
    assert (await p.ver())["en_curso"]["serie"]
    inicio = time.time()
    await p.pedir("docente", "POST", "hora-punta/uno/parar")
    while web.activas:
        assert time.time() - inicio < 1, web.activas
        await asyncio.sleep(.02)
    n = len(web.pedidas)
    r = await p.terminada(plazo=2)
    await asyncio.sleep(1.5)
    assert len(web.pedidas) == n and r["fin"] == "parada" and r["aviso"], (n, len(web.pedidas), r)

    # Dos a la vez en el servidor, una por persona y una por escritorio.
    web.de_cero("rapido")
    await p.lanzar()
    s, x = await p.pedir("alumno", "POST", "hora-punta/dos", 429, dict(nivel="punta", puerto=8000))
    assert "Ya tienes" in x["error"], x
    s, x = await p.pedir("docente", "POST", "hora-punta/uno", 429, dict(nivel="punta", puerto=8000))
    assert "este escritorio" in x["error"], x
    await p.lanzar("ajena", "ajeno")
    s, x = await p.pedir("docente", "POST", "hora-punta/profe", 429, dict(nivel="punta", puerto=8000))
    assert "servidor" in x["error"], x
    for rol, i in (("alumno", "uno"), ("ajena", "ajeno")):
        await p.pedir(rol, "POST", f"hora-punta/{i}/parar")
        await p.terminada(rol, i)
    s, x = await p.pedir("alumno", "POST", "hora-punta/uno", 429, dict(nivel="punta", puerto=8000))
    assert "descansar" in x["error"], x

    async def cortada(que, fin, **k):
        web.de_cero("rapido")
        await p.lanzar(**k)
        await asyncio.sleep(1.5)
        inicio = time.time()
        await que()
        while True:
            filas = p.sql("SELECT json_extract(datos,'$.fin'),json_extract(datos,'$.cargado') FROM pruebas_carga WHERE escritorio=? AND cuando>? ORDER BY id", k.get("i", "uno"), inicio - .1)
            if filas:
                break
            assert time.time() - inicio < 8, fin
            await asyncio.sleep(.1)
        assert filas[0][0] == fin, filas
        n = len(web.pedidas)
        await asyncio.sleep(1)
        assert len(web.pedidas) == n
        return filas[0]

    async def apagar():
        await p.pedir("alumno", "POST", "escritorios/uno/apagar", None)
    await cortada(apagar, "escritorio")
    p.sql("UPDATE escritorios SET estado='listo',encendido=2 WHERE id='uno'")

    async def otro_dueno():
        p.sql("UPDATE escritorios SET dueno=5 WHERE id='dos'")
    await cortada(otro_dueno, "escritorio", i="dos")
    assert (await p.ver("ajena", "dos"))["pruebas"] == [], "no se ven las pruebas de quien lo tenía antes"
    p.sql("UPDATE escritorios SET dueno=4 WHERE id='dos'")

    # Servidor cargado: baja, se corta o ni empieza.
    async def cargar():
        p.uso("servidor", cpu=90, libre=60000)
        await asyncio.sleep(1.5)
        x = (await p.ver())["en_curso"]
        assert "bajado el ritmo" in x["aviso"] and x["serie"][-1]["a_la_vez"] < 50, x
        p.uso("servidor", cpu=99, libre=60000)
    assert (await cortada(cargar, "servidor"))[1] == 1
    s, x = await p.pedir("alumno", "POST", "hora-punta/dos", None, dict(nivel="punta", puerto=8000))
    while s == 429:
        await asyncio.sleep(.3)
        s, x = await p.pedir("alumno", "POST", "hora-punta/dos", None, dict(nivel="punta", puerto=8000))
    assert s == 503 and "cargado" in x["error"], (s, x)
    p.uso("servidor", cpu=10, libre=60000)

    # Examen: ni empieza ni sigue.
    def examen():
        p.sql("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)")
        p.sql("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','uno',4,'E',?,'dentro')", time.time() + 86400)

    async def empieza():
        examen()
    await cortada(empieza, "examen", rol="docente")
    for rol, i in (("alumno", "uno"), ("docente", "uno"), ("alumno", "dos")):
        s, x = await p.pedir(rol, "POST", "hora-punta/" + i, None, dict(nivel="punta", puerto=8000))
        assert s in (403, 409) and "examen" in x["error"].lower(), (s, x)
    p.sql("DELETE FROM examen_puestos")
    p.sql("DELETE FROM examenes")


async def guardadas(p, web):
    await p.topes()
    web.de_cero("rapido")
    for n in range(14):
        p.sql("INSERT INTO pruebas_carga(escritorio,dueno,cuando,datos) VALUES('uno',4,?,?)", n, json.dumps(dict(cuando=n)))
    await p.prueba()
    assert p.sql("SELECT count(*) FROM pruebas_carga WHERE escritorio='uno'")[0][0] == 10
    assert len((await p.ver())["pruebas"]) == 10
    await p.lanzar("vecina", "vecino")
    await p.terminada("vecina", "vecino")
    await p.lanzar("ajena", "ajeno")
    await p.terminada("ajena", "ajeno")
    l = (await p.pedir("docente", "GET", "hora-punta"))[1]
    assert sorted({x["id"] for x in l} - {"dos"}) == ["uno", "vecino"] and all(x["resumen"] for x in l), l
    assert "ajeno" in [x["id"] for x in (await p.pedir("admin", "GET", "hora-punta"))[1]]


async def principal(cliente, carpeta):
    web, fuera, tls = Web(), Web(), Web()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", carpeta / "c.key", "-out", carpeta / "c.pem",
                    "-days", "2", "-subj", "/CN=otra-cosa"], check=True, capture_output=True)
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(carpeta / "c.pem", carpeta / "c.key")
    (s1, p1), (s2, p2), (s3, p3) = await abrir(web), await abrir(fuera), await abrir(tls, ssl=contexto)
    web.fuera = p2
    async with portales(preparar) as (a, _, datos, sesiones):
        for n, nombre in ((5, "ajena"), (6, "vecina")):
            sesiones[nombre] = a.abrir_sesion(n)
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            for n in ("ajena", "vecina"):
                for f in a.db.execute("SELECT * FROM sesiones WHERE persona=?", ({"ajena": 5, "vecina": 6}[n],)):
                    db.execute("INSERT OR REPLACE INTO sesiones VALUES(?,?,?)", tuple(f))
        (datos / "pasos").mkdir()
        (datos / "uso").mkdir()
        for i, _, _ in ESCRITORIOS:
            (datos / "pasos" / ("u-" + i)).write_text(json.dumps({"8000": p1, "443": p3}))
        async with rust(datos) as base:
            p = Portal(cliente, base, sesiones, datos)
            p.uso("servidor", cpu=10, libre=60000)
            p.uso("u-uno", cpu=100, ram=40)
            for parte, args in ((permisos, (web,)), (webs, (web, fuera)), (cifrada, (tls,)), (parar_y_cortes, (web,)), (guardadas, (web,))):
                await parte(p, *args)
                print("hora punta:", parte.__name__, "bien", flush=True)
    for s in (s1, s2, s3):
        s.close()


async def main():
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            await principal(cliente, Path(t))


asyncio.run(main())
