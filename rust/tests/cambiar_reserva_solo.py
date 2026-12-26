"""Cambiar una reserva sin anularla, reservar un despliegue y avisar por correo. Solo Rust."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import datetime
from email import policy
from email.parser import BytesParser
import socketserver
import sqlite3
import threading
import time

import aiohttp
from recursos import DIA, con_f, fecha, inicio, pedido
from solo_base import ROLES, arrancar, portales, rust


class Buzon(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 buzon\r\n")
        while linea := self.rfile.readline():
            orden = linea[:4].upper()
            if orden == b"DATA":
                self.wfile.write(b"354 sigue\r\n")
                cuerpo = []
                while (x := self.rfile.readline()) not in (b".\r\n", b""):
                    cuerpo.append(x)
                if self.server.rechaza:
                    self.wfile.write(b"554 no\r\n")
                    continue
                self.server.llegados.append(BytesParser(policy=policy.default).parsebytes(b"".join(cuerpo)))
            if orden == b"QUIT":
                self.wfile.write(b"221 adios\r\n")
                return
            self.wfile.write(b"250 bien\r\n")


def buzon():
    s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Buzon)
    s.daemon_threads, s.llegados, s.rechaza = True, [], False
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def en_punto(ahora):
    """Hace media hora, al minuto."""
    return int(ahora // 60 * 60) - 1800


def preparar(puerto):
    def f(a):
        inicio(a)
        a.ajustar("correo", {"servidor": "127.0.0.1", "puerto": puerto, "cifrado": "no", "usuario": "",
                             "remitente": "portal@centro.test", "ca": ""})
        for rol in ("alumno", "docente"):
            a.hacer("UPDATE personas SET correo=? WHERE rol=?", rol + "@centro.test", rol)
        # Un despliegue de la docente: dos escritorios del alumnado y otro que ya está en la papelera.
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d1','Redes',3,'general',1)")
        for i, dueno, ram, estado in (("h", 4, 2048, "apagado"), ("j", 6, 1024, "apagado"), ("k", 6, 4096, "papelera")):
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue) "
                    "VALUES(?,?,?,3,'base',?,?,?,1,'aislada',?,0,'d1')", i, i, dueno, i, "vdi-" + i, ram, estado)
        a.hacer("INSERT INTO usa(escritorio,recurso) VALUES('h','lic')")
        a.hacer("INSERT INTO compartido VALUES('recurso','lic','rol','alumno')")
        # Una ya empezada hace media hora y otra que terminó hace una hora.
        ahora = time.time()
        a.hacer("INSERT INTO reservas(id,serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) "
                "VALUES(900,'curso','memoria','En curso',3,'general','grupo','general/A',1024,?,?,50,0,1)", en_punto(ahora), en_punto(ahora) + 3600)
        a.hacer("INSERT INTO reservas(id,serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) "
                "VALUES(901,'hecha','memoria','Hecha',3,'general','grupo','general/A',1024,?,?,50,0,1)", ahora - 7200, ahora - 3600)
    return f


class Portal:
    def __init__(self, cliente, base, datos, sesiones):
        self.cliente, self.base, self.datos, self.sesiones = cliente, base, datos, sesiones
        hoy = datetime.datetime.combine(datetime.date.today(), datetime.time())
        self.ventanas = {int((hoy - datetime.timedelta(2)).timestamp())}

    def mirar_tambien(self, dia):
        self.ventanas.add(int(datetime.datetime.combine(dia - datetime.timedelta(20), datetime.time()).timestamp()))

    async def __call__(self, rol, metodo, ruta, d=None, estado=200):
        h = {"Origin": self.base, "Cookie": "vdi_sesion=" + self.sesiones[rol]}
        async with self.cliente.request(metodo, f"{self.base}/api/{ruta}", headers=h, json=d) as r:
            x = await r.json()
            assert r.status == estado, (rol, metodo, ruta, d, r.status, x)
            return x

    async def todas(self):
        """El calendario entero, tal y como lo ve administración."""
        res = {}
        for recurso in ("memoria", "lic"):
            for v in sorted(self.ventanas):
                x = await self("admin", "GET", f"reservas?recurso={recurso}&desde={v}&hasta={v + 44 * DIA}")
                res.update({y["id"]: y for y in x["reservas"]})
        return res

    async def reserva(self, i):
        x = (await self.todas()).get(i)
        return x and (x["inicio"], x["fin"], x["unidades"], x["titulo"])

    async def recados(self, rol):
        return [x["texto"] for x in (await self(rol, "GET", "estado")).get("recados", [])]

    async def nueva(self, rol, **k):
        antes = set(await self.todas())
        await self(rol, "POST", "reservas", pedido(**k))
        i, = set(await self.todas()) - antes
        return i

    async def cambio(self, i, **k):
        """El formulario tal y como lo manda la web: lo que hay, salvo lo que se diga."""
        a, b = (await self.reserva(i))[:2]
        x, y = datetime.datetime.fromtimestamp(a), datetime.datetime.fromtimestamp(b)
        return {"fecha": f"{x:%Y-%m-%d}", "desde": f"{x:%H:%M}", "hasta": f"{y:%H:%M}", "visto": {"inicio": a, "fin": b}, **k}

    async def foto(self):
        return await self.todas(), [await self.recados(r) for r in ROLES]

    async def mover(self, rol, i, estado=200, **k):
        d = await self.cambio(i, **k)
        antes = await self.foto()
        r = await self(rol, "POST", f"reservas/{i}", d, estado)
        if estado != 200:       # Lo que no sale bien no deja nada a medias.
            assert antes == await self.foto(), (rol, k)
            assert estado == 404 or r["error"].endswith("La reserva sigue como estaba."), r
        return r


def reloj(t):
    return f"{datetime.datetime.fromtimestamp(t):%H:%M}"


async def esperar(que, plazo=20):
    hasta = time.time() + plazo
    while not que():
        assert time.time() < hasta, "no llega"
        await asyncio.sleep(0.1)


async def cambios(p, correo):
    mia = await p.nueva("docente", titulo="Clase", puestos=2)
    otra = await p.nueva("gestor", objeto="general/S", titulo="Otra", puestos=14, desde="12:00", hasta="13:00")
    t = await p.reserva(mia)
    # Mover, estirar, cambiar el título y lo que aparta. El identificador no cambia.
    await p.mover("docente", mia, desde="10:15", hasta="11:45", titulo="Clase de redes")
    x = await p.reserva(mia)
    assert x[:2] == (t[0] + 900, t[1] + 2700) and x[3] == "Clase de redes"
    await p.mover("docente", mia, puestos=3, ram=2048)
    assert (await p.reserva(mia))[2] == 3 * 2048
    assert (await p("docente", "GET", f"reservas/{mia}")) == {"recurso": "memoria", "ambito": "grupo", "unidades": 6144}
    # No cabe: dice por qué y todo sigue igual.
    r = await p.mover("docente", mia, 409, desde="12:00", hasta="13:00", puestos=16, ram=2048)
    assert "No cabe" in r["error"] or "Pides" in r["error"], r
    r = await p.mover("docente", mia, 409, desde="12:30", hasta="13:30", puestos=1, ram=4096)
    assert r["error"].startswith("No cabe el "), r
    # Otra reserva para lo mismo.
    seguida = await p.nueva("docente", puestos=1, desde="15:00", hasta="16:00")
    r = await p.mover("docente", mia, 409, desde="15:30", hasta="16:30")
    assert r["error"].startswith("Ya hay una reserva para eso"), r
    # Límites, permisos y datos hostiles.
    await p.mover("docente", mia, 400, desde="08:00", hasta="19:00")
    await p.mover("docente", mia, 400, desde="10:00", hasta="10:02")
    await p.mover("docente", mia, 400, fecha=fecha(-3))
    await p.mover("docente", mia, 400, fecha=fecha(400))
    await p.mover("docente", mia, 400, fecha="mañana")
    await p.mover("docente", mia, 400, puestos=0, ram=1024)
    await p.mover("docente", mia, 400, titulo="x" * 61)
    for rol in ("alumno",):
        await p(rol, "GET", f"reservas/{mia}", estado=404)
        await p.mover(rol, mia, 404, desde="09:00")
    await p("docente", "POST", "reservas/999999", await p.cambio(mia), 404)
    await p("docente", "POST", f"reservas/{otra}", await p.cambio(otra, desde="09:00"), 404)
    # Lo que se veía ya no es lo que hay.
    r = await p.mover("docente", mia, 409, visto={"inicio": 1, "fin": 2}, desde="09:00")
    assert "mientras tanto" in r["error"], r
    # Dos cambios a la vez sobre lo mismo: entra uno.
    base = await p.cambio(mia)
    h = {"Origin": p.base, "Cookie": "vdi_sesion=" + p.sesiones["docente"]}

    async def pedir(rol, i, d):
        h = {"Origin": p.base, "Cookie": "vdi_sesion=" + p.sesiones[rol]}
        async with p.cliente.post(f"{p.base}/api/reservas/{i}", headers=h, json=d) as r:
            return r.status
    codigos = await asyncio.gather(*(pedir("docente", mia, {**base, "desde": d, "hasta": "09:00", "puestos": 1, "ram": 1024}) for d in ("08:00", "08:30")))
    assert sorted(codigos) == [200, 409], codigos
    # Y dos que quieren el mismo hueco: entra una y la otra se queda donde estaba.
    u = await p.nueva("gestor", objeto="general/S", puestos=12, fecha=fecha(8), desde="08:00", hasta="09:00")
    v = await p.nueva("docente", puestos=12, fecha=fecha(8), desde="10:00", hasta="11:00")
    dos = [(rol, i, {**await p.cambio(i), "desde": "13:00", "hasta": "14:00"}) for rol, i in (("gestor", u), ("docente", v))]
    codigos = await asyncio.gather(*(pedir(*x) for x in dos))
    assert sorted(codigos) == [200, 409], codigos
    # Cruza la medianoche: se mueve entera y conserva las dos horas.
    noche = await p.nueva("docente", puestos=1, fecha=fecha(9), desde="23:30", hasta="00:30")
    await p.mover("docente", noche, fecha=fecha(10))
    a, b = (await p.reserva(noche))[:2]
    assert b - a == 3600 and reloj(a) == "23:30" and datetime.date.fromtimestamp(b) == datetime.date.today() + datetime.timedelta(11)


async def series(p):
    """De una serie: una sola o esta y las siguientes, con la misma hora de reloj también tras el cambio de hora."""
    hoy = datetime.date.today()
    cambios = [d for n in range(1, 360) if (d := hoy + datetime.timedelta(n)).weekday() == 6 and d.month in (3, 10) and d.day > 24]
    domingo = cambios[0]
    primero = domingo - datetime.timedelta(10)
    p.mirar_tambien(domingo)
    await p("docente", "POST", "reservas", pedido(puestos=1, fecha=f"{primero}", semanas=3, desde="17:00", hasta="18:00", titulo="Serie"))
    ids = [i for i, x in sorted((await p.todas()).items(), key=lambda y: y[1]["inicio"]) if x["titulo"] == "Serie"]
    await p.mover("docente", ids[1], fecha=f"{primero + datetime.timedelta(8)}", desde="16:00", hasta="17:00", serie=True)
    horas = [datetime.datetime.fromtimestamp((await p.reserva(i))[0]) for i in ids]
    assert [f"{x:%H:%M}" for x in horas] == ["17:00", "16:00", "16:00"], horas
    assert [x.date() for x in horas] == [primero, primero + datetime.timedelta(8), primero + datetime.timedelta(15)], horas
    assert horas[2].timestamp() - horas[1].timestamp() != 7 * DIA, "no ha pasado por el cambio de hora"
    # Si una semana no cabe, no se mueve ninguna.
    await p("gestor", "POST", "reservas", pedido(objeto="general/S", puestos=16, ram=1024, fecha=f"{primero + datetime.timedelta(15)}", desde="19:00", hasta="20:00"))
    r = await p.mover("docente", ids[1], 409, desde="19:00", hasta="20:00", serie=True)
    assert r["error"].startswith("No cabe el "), r
    # La hora que se salta en marzo no existe.
    marzo = next(d for d in cambios if d.month == 3)
    p.mirar_tambien(marzo)
    i = await p.nueva("admin", puestos=1, fecha=f"{marzo - datetime.timedelta(1)}", desde="02:00", hasta="03:00")
    r = await p.mover("admin", i, 400, fecha=f"{marzo}")
    assert "no existe" in r["error"] or "Revisa" in r["error"], r


async def en_curso(p):
    """Lo ya empezado: solo el final, y sin perder lo anotado."""
    i = 900
    a, b = (await p.reserva(i))[:2]
    await p.mover("docente", i, hasta=reloj(a + 5400))
    assert (await p.reserva(i))[:2] == (a, a + 5400)
    await p.mover("docente", i, hasta=reloj(a + 3600))
    r = await p.mover("docente", i, 409, desde=reloj(a + 600))
    assert "Ya ha empezado" in r["error"], r
    r = await p.mover("docente", i, 400, hasta=reloj(a + 600))
    assert "anúlala" in r["error"], r
    r = await p("docente", "POST", "reservas/901", dict(fecha=fecha(0), desde="10:00", hasta="11:00"), 409)
    assert "terminado" in r["error"], r


async def alumnado(p):
    """El alumnado cambia lo suyo dentro de sus límites."""
    i = await p.nueva("alumno", ambito="escritorio", objeto="e", fecha=fecha(5), desde="10:00", hasta="11:00")
    await p.mover("alumno", i, hasta="12:00")
    r = await p.mover("alumno", i, 400, hasta="12:30")
    assert "dura entre" in r["error"], r
    pronto = datetime.datetime.now() + datetime.timedelta(minutes=12)
    r = await p.mover("alumno", i, 400, fecha=f"{pronto:%Y-%m-%d}", desde=f"{pronto:%H:%M}", hasta=f"{pronto + datetime.timedelta(minutes=30):%H:%M}")
    assert "antelación" in r["error"], r
    return i


async def avisos(p, correo, del_alumno):
    """Si otra persona la mueve o la anula: recado dentro y correo, y si el correo falla vale igual."""
    await asyncio.sleep(7)
    correo.llegados.clear()
    await p.mover("docente", del_alumno, desde="09:00", hasta="10:00")
    assert any("Han movido tu reserva" in t for t in await p.recados("alumno"))
    await esperar(lambda: correo.llegados)
    m = correo.llegados[0]
    assert m["To"] == "alumno@centro.test" and "Han movido tu reserva" in m.get_body().get_content()
    # Lo propio no se avisa.
    correo.llegados.clear()
    await p.mover("alumno", del_alumno, desde="09:00", hasta="10:30")
    await asyncio.sleep(7)
    assert not correo.llegados
    correo.rechaza = True
    await p("docente", "DELETE", f"reservas/{del_alumno}")
    assert not await p.reserva(del_alumno)
    await asyncio.sleep(7)
    correo.rechaza = False
    await asyncio.sleep(6)
    assert not correo.llegados, "no se reintenta sin fin"


async def despliegue(p):
    d = dict(ambito="despliegue", objeto="d1", titulo="Redes")
    await p("alumno", "POST", "reservas", pedido(**d, fecha=fecha(12)), 404)
    i = await p.nueva("docente", **d, fecha=fecha(12))
    # La memoria es la de sus escritorios, sin el de la papelera.
    assert (await p.reserva(i))[2] == 3072
    assert (await p("docente", "GET", f"reservas/{i}"))["ambito"] == "despliegue"
    assert (await p.todas())[i]["para"] == "Redes"
    await p("docente", "POST", "reservas", pedido(**{**d, "objeto": "nada"}), 404)
    await p("docente", "POST", "reservas", pedido(**d, recurso="grafica", fecha=fecha(12)), 404)
    await p.mover("docente", i, desde="12:00", hasta="13:00")
    assert (await p.reserva(i))[2] == 3072
    # Cubre a los del despliegue y a ningún otro.
    await p("admin", "POST", "reglas/1", dict(nombre="Alumnado", prioridad=10, antelacion=0, duracion=120, maximo=0))
    r = await p("alumno", "POST", "escritorios/h/encender", {}, 409)
    assert "necesita una reserva" in r["error"], r
    a = datetime.datetime.now() - datetime.timedelta(minutes=2)
    lic = await p.nueva("docente", **d, recurso="lic", fecha=f"{a:%Y-%m-%d}", desde=f"{a:%H:%M}", hasta=f"{a + datetime.timedelta(minutes=30):%H:%M}")
    assert (await p.reserva(lic))[2] == 1
    await p("alumno", "POST", "escritorios/e/encender", {}, 409)
    await p("alumno", "POST", "escritorios/h/encender", {})
    # Quien deja de llevar el despliegue ya no puede mover ni estirar lo que apartó para él.
    await p("admin", "POST", "despliegues/d1/dueno", {"persona": 2})
    r = await p.mover("docente", i, 409, desde="14:00", hasta="15:00")
    assert r["error"].startswith("Ya no llevas ese despliegue."), r
    await p("admin", "POST", "despliegues/d1/dueno", {"persona": 3})
    # Al eliminar el despliegue, sus reservas se anulan y se avisa.
    await p("docente", "DELETE", "despliegues/d1", estado=202)
    assert not await p.reserva(i)
    assert any("se ha eliminado su despliegue" in t for t in await p.recados("docente"))


async def corte(cliente, correo):
    """El portal cae justo después de contestar: el cambio está y el correo sale, como mucho una vez."""
    async with portales(preparar(correo.server_address[1]), con_f()) as (_, _, datos, sesiones):
        proceso = await arrancar(datos)
        linea = (await asyncio.wait_for(proceso.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
        p = Portal(cliente, linea.removeprefix("Pupitre en "), datos, sesiones)
        i = await p.nueva("alumno", ambito="escritorio", objeto="e", fecha=fecha(5))
        correo.llegados.clear()
        await p.mover("docente", i, desde="09:00", hasta="10:00")
        proceso.kill()
        await proceso.wait()
        async with rust(datos) as base:
            p.base = base
            await esperar(lambda: correo.llegados)
            assert reloj((await p.reserva(i))[0]) == "09:00"
            await asyncio.sleep(7)
        assert len(correo.llegados) == 1


async def probar():
    correo = buzon()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(preparar(correo.server_address[1]), con_f()) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                p = Portal(cliente, base, datos, sesiones)
                await cambios(p, correo)
                await series(p)
                await en_curso(p)
                await avisos(p, correo, await alumnado(p))
                await despliegue(p)
        await corte(cliente, correo)
    correo.shutdown()
    print("Cambiar reservas, despliegues y avisos por correo: bien")


if __name__ == "__main__":
    asyncio.run(probar())
