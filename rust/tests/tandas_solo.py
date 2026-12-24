"""Arranque de la clase por tandas: de pocos en pocos, sin pisar lo parado, el examen ni la memoria, y tras un reinicio."""
import asyncio
import datetime
import os
import time

import aiohttp
from solo_base import portales, rust

# Solo dos a la vez, para verlo ir por tandas.
os.environ["VDI_TANDA"] = "2"
SESIONES = {}
GRUPO = "general/A"


def escritorio(a, ident, dueno, ram=1024):
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)"
            " VALUES(?,?,?,3,'debian13xfce',?,?,?,1,'aislada','apagado',1,'linux')", ident, ident, dueno, ident, "vdi-" + ident, ram)


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO docencia VALUES(3,'B')")
    a.crear_persona("otro", "Otro", "", "docente", cifrada="externa$$")      # 5
    SESIONES["ajeno"] = a.abrir_sesion(5)
    for n in range(1, 8):
        i = a.crear_persona(f"a{n}", f"Ana{n}", "A", "alumno", cifrada="externa$$")[0]
        escritorio(a, f"a{n}", i)
        if n == 1:
            SESIONES["a1"] = a.abrir_sesion(i)
        if n == 7:
            SESIONES["a7"] = a.abrir_sesion(i)
    for ident, nombre, ram in (("enorme", "Alba", 100000), ("enexamen", "Abel", 1024)):
        i = a.crear_persona(ident, nombre, "A", "alumno", cifrada="externa$$")[0]
        escritorio(a, ident, i, ram)
    for n in range(1, 4):
        i = a.crear_persona(f"b{n}", f"Berta{n}", "B", "alumno", cifrada="externa$$")[0]
        escritorio(a, f"b{n}", i)
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,60,'{\"red\":\"todo\"}','{}','curso',1)")
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) SELECT 'x','enexamen',dueno,'E',?,'dentro' FROM escritorios WHERE id='enexamen'", time.time() + 9 * 86400)


def dentro_de(minutos):
    return datetime.datetime.now() + datetime.timedelta(minutes=minutos)


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        sesiones.update(SESIONES)
        url, portal = "", None

        async def arrancar():
            nonlocal url, portal
            portal = rust(datos)
            url = await portal.__aenter__()

        async def parar():
            await portal.__aexit__(None, None, None)

        async def pedir(quien, metodo, ruta, cuerpo=None, cod=200):
            h = {"Origin": url, "Cookie": "vdi_sesion=" + sesiones[quien]}
            async with cliente.request(metodo, f"{url}/api/{ruta}", json={} if cuerpo is None and metodo == "POST" else cuerpo, headers=h) as r:
                res = await r.json()
                assert r.status == cod, (quien, metodo, ruta, cuerpo, r.status, res)
                return res

        async def estados():
            return {e["id"]: e["estado"] for e in (await pedir("admin", "GET", "estado"))["escritorios"]}

        async def tanda(nombre, quien="docente"):
            return next((t for t in (await pedir(quien, "GET", "estado")).get("tandas", []) if t["nombre"] == nombre), None)

        async def hasta(nombre, cumple, plazo=60):
            fin = time.monotonic() + plazo
            while True:
                t = await tanda(nombre)
                if t and cumple(t):
                    return t
                assert time.monotonic() < fin, (nombre, t, await estados())
                await asyncio.sleep(0.5)

        def vivos(e, prefijo="a"):
            return sorted(i for i, x in e.items() if i.startswith(prefijo) and x in ("listo", "arrancando"))

        await arrancar()
        try:
            horario = dict(nombre="Primera", ambito="grupo", objeto=GRUPO, dias=list(range(7)), apagar="",
                           encender=dentro_de(4).strftime("%H:%M"), activo=True)
            # Denegado: el alumnado no pone horarios, y «antes» solo admite lo que ofrece la web.
            await pedir("a1", "POST", "horarios", dict(horario, antes=10), 403)
            for malo in (7, -1, "10", True):
                await pedir("docente", "POST", "horarios", dict(horario, antes=malo), 400)
            assert "tandas" not in await pedir("docente", "GET", "estado")
            await pedir("docente", "POST", "horarios", dict(horario, antes=10))
            assert (await pedir("docente", "GET", "horarios"))["horarios"][0]["antes"] == 10
            # De dos en dos, y solo lo ve quien manda.
            t = await hasta("Primera", lambda t: t["hechos"] >= 2)
            assert t["total"] == 9 and t["hechos"] <= 4 and t["esperan"] >= 4 and not t["parada"], t
            assert "tandas" not in await pedir("a1", "GET", "estado")
            assert await tanda("Primera", "ajeno") is None
            assert await tanda("Primera", "admin")

            # Quien pulsa «Iniciar» no espera cola.
            assert (await estados())["a7"] == "apagado"
            await pedir("a7", "POST", "escritorios/a7/encender")
            assert (await estados())["a7"] in ("listo", "arrancando")
            # Lo que el docente para mientras espera, ya no se inicia.
            await pedir("docente", "POST", "escritorios/a6/apagar")

            # Corte a mitad: sigue donde iba.
            await parar()
            await arrancar()
            t = await hasta("Primera", lambda t: t["esperan"] == 1)
            e = await estados()
            assert vivos(e) == ["a1", "a2", "a3", "a4", "a5", "a7"], e
            assert e["a6"] == e["enorme"] == e["enexamen"] == "apagado", e
            assert t["hechos"] == 6 and t["motivo"], t

            # Lo parado a propósito no vuelve, aunque ya se hubiera iniciado.
            await pedir("docente", "POST", "escritorios/a2/apagar")
            # a6 lo vuelve a iniciar su dueño: ya no es cosa de la tanda, así que el horario anterior sí lo para.
            await pedir("docente", "POST", "escritorios/a6/encender")

            # Parar lo que queda.
            ident = t["id"]
            await pedir("a1", "POST", f"tandas/{ident}/parar", cod=403)
            await pedir("ajeno", "POST", f"tandas/{ident}/parar", cod=404)
            await pedir("docente", "POST", "tandas/999/parar", cod=404)

            # Clases seguidas: la anterior para a todo el grupo dentro de un minuto, y no a la que empieza.
            anterior = dentro_de(1)
            await pedir("docente", "POST", "horarios", dict(horario, nombre="Anterior", encender="", apagar=anterior.strftime("%H:%M")))
            espera = (anterior.replace(second=0, microsecond=0) - datetime.datetime.now()).total_seconds() + 12
            await asyncio.sleep(max(0, espera))
            e = await estados()
            previo = next(h for h in (await pedir("docente", "GET", "horarios"))["horarios"] if h["nombre"] == "Anterior")
            assert "1 parados" in previo["resultado"] and "clase que empieza" in previo["resultado"], previo
            assert vivos(e) == ["a1", "a3", "a4", "a5", "a7"], (e, previo)
            assert e["a2"] == "apagado", e

            assert (await pedir("docente", "POST", f"tandas/{ident}/parar"))["quedaban"] == 1
            await pedir("docente", "POST", f"tandas/{ident}/parar", cod=404)
            t = await tanda("Primera")
            assert t["parada"] and t["esperan"] == 0, t
            primero = next(h for h in (await pedir("docente", "GET", "horarios"))["horarios"] if h["nombre"] == "Primera")
            assert "6 de 9 iniciados por tandas" in primero["resultado"], primero
            # Ni con el portal recién iniciado vuelve a empezar.
            await parar()
            await arrancar()
            await asyncio.sleep(7)
            e = await estados()
            assert e["enorme"] == e["a2"] == "apagado", e

            # Una reserva para una clase: no pasa de la memoria reservada.
            empieza = dentro_de(3)
            reserva = dict(recurso="memoria", titulo="Taller", ambito="grupo", objeto="general/B", puestos=2, ram=1024,
                           fecha=empieza.strftime("%Y-%m-%d"), desde=empieza.strftime("%H:%M"),
                           hasta=dentro_de(63).strftime("%H:%M"))
            await pedir("docente", "POST", "reservas", dict(reserva, antes=7), 400)
            await pedir("docente", "POST", "reservas", dict(reserva, ambito="escritorio", objeto="b1", antes=5), 400)
            await pedir("docente", "POST", "reservas", dict(reserva, antes=5))
            t = await hasta("Taller", lambda t: t["hechos"] == 2 and t["motivo"])
            assert t["total"] == 3 and t["esperan"] == 1 and "memoria reservada" in t["motivo"], t
            assert len(vivos(await estados(), "b")) == 2
            # Anulada la reserva, lo que quedaba ya no se inicia.
            donde = f"reservas?recurso=memoria&desde={int(time.time()) - 3600}&hasta={int(time.time()) + 86400}"
            ident = (await pedir("docente", "GET", donde))["reservas"][0]["id"]
            await pedir("docente", "DELETE", f"reservas/{ident}")
            await asyncio.sleep(11)
            assert await tanda("Taller") is None and await tanda("Clase") is None
            assert len(vivos(await estados(), "b")) == 2
        finally:
            await parar()


if __name__ == "__main__":
    asyncio.run(main())
    print("Arranque por tandas: bien")
