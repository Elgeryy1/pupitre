"""Conductor y copiloto: quién puede invitar, quién teclea, qué no hereda el copiloto y todo lo que corta, con las conexiones abiertas."""
import asyncio
from contextlib import closing
import os
import sqlite3
import struct
import time

import aiohttp
from pantalla_solo import HOLA, Cruda, tecla, texto
from solo_base import portales, rust

# Los turnos en segundos, y la base se puede cambiar por debajo con el portal en marcha.
os.environ["VDI_PRUEBA_PRISA"] = os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"
CERRADA = (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR)
QUIEN = {}


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("UPDATE personas SET grupo='A',nombre='Ana' WHERE id=4")
    for usuario, nombre, grupo, rol in (("beto", "Beto", "A", "alumno"), ("carla", "Carla", "B", "alumno"), ("ajeno", "Otro", "", "docente")):
        QUIEN[usuario] = a.crear_persona(usuario, nombre, grupo, rol, cifrada="externa$$")[0]
        QUIEN["ficha-" + usuario] = a.abrir_sesion(QUIEN[usuario])
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Redes',3,'general',1)")
    for ident, despliegue, dueno in (("par", "d", 4), ("suyo", None, 4), ("debeto", "d", QUIEN["beto"])):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,despliegue)"
                " VALUES(?,?,?,3,'debian13xfce',?,?,1024,1,'aislada','listo',1,'linux',?)", ident, ident, dueno, "vdi-" + ident, ident, despliegue)
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z','d','Puesto','debian13xfce',1024,1,'aislada',1)")
    a.hacer("INSERT INTO despliegue_para VALUES('d','grupo','general/A')")
    a.hacer("UPDATE escritorios SET pieza='z' WHERE despliegue='d'")


class Pantalla:
    def __init__(self, ws, flujo):
        self.ws, self.flujo, self.fin = ws, flujo, False
        self.lector = asyncio.create_task(self.leer())

    async def leer(self):
        while (await self.ws.receive()).type not in CERRADA:
            pass
        self.fin = True

    async def llega(self, datos):
        """Si la máquina recibe eso."""
        await self.ws.send_bytes(datos)
        await asyncio.sleep(0.4)
        return datos in self.flujo


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        sesiones.update({k: QUIEN["ficha-" + k] for k in ("beto", "carla", "ajeno")}, ana=sesiones["alumno"])
        url, portal, maquina = "", None, Cruda()
        (datos / "pantallas").mkdir()
        servidores = [await asyncio.start_unix_server(maquina.atender, datos / "pantallas" / ("vdi-" + i)) for i in ("par", "debeto")]

        async def arrancar():
            nonlocal url, portal
            portal = rust(datos)
            url = await portal.__aenter__()

        async def parar():
            await portal.__aexit__(None, None, None)

        def cambia(sql, *args):
            with closing(sqlite3.connect(datos / "portal.db", timeout=8)) as db, db:
                return db.execute(sql, args).fetchall()

        def cabeceras(quien):
            return {"Origin": url, "Cookie": "vdi_sesion=" + sesiones[quien]}

        async def pedir(quien, metodo, ruta, cuerpo=None, cod=200):
            async with cliente.request(metodo, f"{url}/api/{ruta}", json={} if cuerpo is None and metodo == "POST" else cuerpo, headers=cabeceras(quien)) as r:
                res = await r.json()
                assert r.status in (cod if isinstance(cod, tuple) else (cod,)), (quien, metodo, ruta, cuerpo, r.status, res)
                return res

        async def abre(quien, ident="par"):
            n = len(maquina.flujos)
            p = await cliente.ws_connect(f"{url}/api/escritorios/{ident}/pantalla", headers=cabeceras(quien))
            await p.send_bytes(HOLA)
            await hasta(lambda: len(maquina.flujos) > n and len(maquina.flujos[n]) >= 14)
            return Pantalla(p, maquina.flujos[n])

        async def rechaza(quien, que="pantalla", ident="par"):
            try:
                ws = await cliente.ws_connect(f"{url}/api/escritorios/{ident}/{que}", headers=cabeceras(quien))
            except aiohttp.WSServerHandshakeError as e:
                return e.status
            await ws.close()
            return 101

        async def hasta(cumple, plazo=12):
            fin = time.monotonic() + plazo
            while not cumple():
                assert time.monotonic() < fin, "no llega"
                await asyncio.sleep(0.1)

        async def pareja_de(quien="ana"):
            return next((e.get("copiloto") for e in (await pedir(quien, "GET", "estado"))["escritorios"] if e["id"] == "par"), None)

        async def turno(de):
            fin = time.monotonic() + 9
            while (await pareja_de())["turno"] != de:
                assert time.monotonic() < fin, ("no cambia el turno", de)
                await asyncio.sleep(0.2)

        async def invita(**mas):
            return await pedir("ana", "POST", "escritorios/par/copiloto", dict(persona=QUIEN["beto"], **mas))

        async def juntos(**mas):
            """Invita, acepta y abre: devuelve el número de la pareja y la pantalla del copiloto."""
            await invita(**mas)
            x = (await pareja_de())["id"]
            await pedir("beto", "POST", f"copiloto/{x}/aceptar")
            return x, await abre("beto")

        async def acaba(copiloto, plazo=12, que=""):
            await hasta(lambda: copiloto.fin, plazo)
            assert await rechaza("beto") == 404 and await rechaza("beto", "aula") == 404, que
            assert await pareja_de() is None, que
            assert "copiloto" not in await pedir("beto", "GET", "estado"), que

        await arrancar()
        try:
            # Sin permiso del docente no hay nada, y el permiso solo lo da quien lleva el despliegue.
            r = await pedir("ana", "GET", "escritorios/par/copiloto")
            assert "no permite" in r["motivo"] and r["companeros"] == [], r
            await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"]}, 409)
            await pedir("ana", "POST", "despliegues/d/copiloto", {"permitir": True}, 403)
            await pedir("ajeno", "POST", "despliegues/d/copiloto", {"permitir": True}, 404)
            await pedir("docente", "POST", "despliegues/d/copiloto", {"permitir": "si"}, 400)
            await pedir("docente", "POST", "despliegues/d/copiloto", {"permitir": True})
            assert (await pedir("docente", "GET", "estado"))["despliegues"][0]["copiloto"] is True

            r = await pedir("ana", "GET", "escritorios/par/copiloto")
            assert r["motivo"] is None and [q["nombre"] for q in r["companeros"]] == ["Beto"], r
            # Sin la pantalla delante no se invita.
            await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"]}, 409)
            ana = await abre("ana")
            # Nadie invita en lo que no es suyo, ni fuera de su clase, ni fuera de un despliegue.
            for quien in ("beto", "carla", "docente", "admin"):
                await pedir(quien, "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"]}, 404)
            for otro in (QUIEN["carla"], 3, 4, 999):
                await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": otro}, 404)
            await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"], "cada": 3}, 400)
            await pedir("ana", "POST", "escritorios/suyo/copiloto", {"persona": QUIEN["beto"]}, 409)
            # Solo por programa: no se puede repartir.
            cambia("UPDATE escritorios SET visores=? WHERE id='par'", '{"navegador":false}')
            assert "SPICE" in (await pedir("ana", "GET", "escritorios/par/copiloto"))["motivo"]
            cambia("UPDATE escritorios SET visores='' WHERE id='par'")

            await invita()
            await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"]}, 409)
            x = (await pareja_de())["id"]
            # Invitado y sin aceptar: no ve nada todavía.
            assert await rechaza("beto") == 404 and await rechaza("beto", "aula") == 404
            suyo = (await pedir("beto", "GET", "estado"))
            assert [e["id"] for e in suyo["escritorios"]] == ["debeto"] and suyo["copiloto"][0]["aceptada"] is False, suyo["copiloto"]
            for quien in ("carla", "ajeno"):
                await pedir(quien, "POST", f"copiloto/{x}/aceptar", cod=404)
            await pedir("ana", "POST", f"copiloto/{x}/aceptar", cod=403)
            await pedir("beto", "POST", f"copiloto/{x}/pedir", cod=409)
            await pedir("beto", "POST", f"copiloto/{x}/aceptar")
            beto = await abre("beto")

            # Teclea uno solo. Al empezar, su dueño.
            assert await ana.llega(tecla(65)) and not await beto.llega(tecla(66))
            await pedir("beto", "POST", f"copiloto/{x}/ceder", cod=409)
            await pedir("beto", "POST", f"copiloto/{x}/recuperar", cod=403)
            await pedir("beto", "POST", f"copiloto/{x}/ritmo", {"cada": 2}, 403)
            await pedir("beto", "POST", f"copiloto/{x}/cortar", cod=403)
            await pedir("beto", "POST", f"copiloto/{x}/pedir")
            assert (await pareja_de())["pide"] is True
            await pedir("ana", "POST", f"copiloto/{x}/ceder")
            await asyncio.sleep(0.5)
            assert await beto.llega(tecla(67)) and not await ana.llega(tecla(68))
            # Ni con el teclado trae o lleva el portapapeles, apaga, cambia el tamaño o pide el sonido.
            for malo in (texto(b"secreto"), struct.pack(">BBBB", 250, 0, 1, 3), struct.pack(">BxHHBx", 251, 640, 480, 0), struct.pack(">BBH", 255, 1, 0)):
                assert not await beto.llega(malo), malo
            await pedir("ana", "POST", f"copiloto/{x}/recuperar")
            await asyncio.sleep(0.5)
            assert await ana.llega(tecla(69)) and not await beto.llega(tecla(70))

            # No hereda nada más del escritorio.
            for metodo, ruta in (("POST", "escritorios/par/apagar"), ("POST", "escritorios/par/forzar"), ("POST", "escritorios/par/restaurar"),
                                 ("GET", "visores/par"), ("POST", "visores/par/enlace")):
                await pedir("beto", metodo, ruta, cod=404)
            assert await rechaza("beto", "sonido") == 404 and await rechaza("beto", "emision/pantalla") in (404, 409)
            assert await rechaza("carla") == 404 and await rechaza("carla", "aula") == 404

            # Se ve quién está, y el docente lo ve y lo corta.
            aula = await cliente.ws_connect(url + "/api/escritorios/par/aula", headers=cabeceras("ana"))
            s = await aula.receive_json()
            assert [q["nombre"] for q in s["dentro"]] == ["Beto"] and s["pareja"]["papel"] == "dueno", s
            await aula.close()
            assert (await pareja_de("docente"))["copiloto"] == "Beto"
            await pedir("ajeno", "POST", f"copiloto/{x}/cortar", cod=404)
            await pedir("docente", "POST", f"copiloto/{x}/pedir", cod=404)
            await pedir("docente", "POST", f"copiloto/{x}/cortar")
            await acaba(beto, 3, "docente")

            # El dueño corta en un clic aunque el otro no conteste; y el copiloto se puede ir.
            x, beto = await juntos()
            await pedir("ana", "POST", f"copiloto/{x}/cortar")
            await acaba(beto, 3, "dueño")
            x, beto = await juntos()
            await pedir("beto", "POST", f"copiloto/{x}/salir")
            await acaba(beto, 3, "salir")

            # El docente deja de permitirlo.
            x, beto = await juntos()
            await pedir("docente", "POST", "despliegues/d/copiloto", {"permitir": False})
            await acaba(beto, 3, "permiso")
            await pedir("docente", "POST", "despliegues/d/copiloto", {"permitir": True})

            # Empieza un examen: se corta solo, y durante él no se puede invitar.
            x, beto = await juntos()
            cambia("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,60,'{\"otros\":true,\"portapapeles\":true}','{}','curso',1)")
            cambia("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','debeto',?,'Beto',?,'dentro')", QUIEN["beto"], time.time() + 9999)
            await acaba(beto, 8, "examen")
            await pedir("ana", "POST", "escritorios/par/copiloto", {"persona": QUIEN["beto"]}, 409)
            cambia("DELETE FROM examen_puestos")
            cambia("DELETE FROM examenes")

            # Lo que cambia en la base con las dos pantallas abiertas.
            for que, pon, quita in (("grupo", "UPDATE personas SET grupo='B' WHERE usuario='beto'", "UPDATE personas SET grupo='A' WHERE usuario='beto'"),
                                    ("baja", "UPDATE personas SET activa=0 WHERE usuario='beto'", "UPDATE personas SET activa=1 WHERE usuario='beto'"),
                                    ("borrado", "UPDATE escritorios SET estado='papelera' WHERE id='par'", "UPDATE escritorios SET estado='listo' WHERE id='par'"),
                                    ("oculto", "UPDATE despliegues SET visible=0", "UPDATE despliegues SET visible=1")):
                x, beto = await juntos()
                cambia(pon)
                await hasta(lambda: beto.fin, 8)
                cambia(quita)
                await acaba(beto, 1, que)
                if ana.fin:
                    ana = await abre("ana")

            # Cerrar sesión, el copiloto o el dueño.
            x, beto = await juntos()
            await pedir("beto", "POST", "salir")
            await hasta(lambda: beto.fin and not cambia("SELECT 1 FROM sesiones WHERE persona=?", QUIEN["beto"]))
            await asyncio.sleep(2.5)
            assert await pareja_de() is None
            sesiones["beto"] = "otra-de-beto"
            cambia("INSERT INTO sesiones VALUES(?,?,?)", __import__("hashlib").sha256(b"otra-de-beto").hexdigest(), QUIEN["beto"], time.time() + 3600)
            x, beto = await juntos()
            await pedir("ana", "POST", "salir")
            await acaba_sin_ana(beto, hasta, rechaza)
            cambia("INSERT INTO sesiones VALUES(?,4,?)", __import__("hashlib").sha256(b"otra-de-ana").hexdigest(), time.time() + 3600)
            sesiones["ana"] = "otra-de-ana"
            ana = await abre("ana")

            # Turnos solos cada «2 minutos» (aquí, cuatro segundos).
            x, beto = await juntos(cada=2)
            assert (await pareja_de())["turno"] == "dueno"
            await turno("copiloto")
            assert await beto.llega(tecla(71)) and not await ana.llega(tecla(72))
            await turno("dueno")
            await pedir("ana", "POST", f"copiloto/{x}/recuperar")
            assert (await pareja_de())["cada"] == 0
            # El copiloto se va con el teclado: vuelve a su dueño.
            await pedir("ana", "POST", f"copiloto/{x}/ceder")
            await beto.ws.close()
            await asyncio.sleep(8)
            y = await pareja_de()
            assert y and y["turno"] == "dueno", y
            assert await ana.llega(tecla(73))
            # El dueño cierra su pantalla: se acaba.
            beto = await abre("beto")
            await ana.ws.close()
            await acaba(beto, 12, "sin dueño")

            # Corte a mitad: la pareja se pierde y el permiso se queda.
            ana = await abre("ana")
            x, beto = await juntos()
            await parar()
            await arrancar()
            assert await rechaza("beto") == 404 and await pareja_de() is None
            await pedir("beto", "POST", f"copiloto/{x}/pedir", cod=404)
            assert (await pedir("docente", "GET", "estado"))["despliegues"][0]["copiloto"] is True

            actividad = [f[0] for f in cambia("SELECT que FROM registro")]
            for trozo in ("Permite el copiloto", "Invita a Beto", "Acepta ser copiloto de Ana", "Corta el copiloto", "Se acaba el copiloto"):
                assert any(trozo in q for q in actividad), (trozo, actividad)
        finally:
            await parar()
            for s in servidores:
                s.close()


async def acaba_sin_ana(beto, hasta, rechaza):
    await hasta(lambda: beto.fin, 8)
    assert await rechaza("beto") == 404


if __name__ == "__main__":
    asyncio.run(main())
    print("Conductor y copiloto: bien")
