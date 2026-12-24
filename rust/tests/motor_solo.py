"""El portal con libvirt de verdad y su controlador de pruebas, que no crea ninguna máquina. Mismos estados que en Python."""
import asyncio
from contextlib import closing
import os
import sqlite3
import sys
import time

import aiohttp
from ordenes import Motor
from papelera import preparar
from solo_base import igual, portales, registro, rust

os.environ["PUPITRE_LIBVIRT"] = "test:///default"
UUID = "0a0b0c0d-3333-4222-8333-00000000000"


class Lento(Motor):
    """Tarda un poco en iniciar, como el de verdad."""
    def __init__(self):
        super().__init__()
        self.nuevo("vdi-t")

    def encender(self, e):
        time.sleep(.05)
        super().encender(e)


def inicio(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET so='linux',tocado=1")
    for n, i in enumerate("efg"):
        a.hacer("UPDATE escritorios SET uuid=? WHERE id=?", UUID + str(n), i)
    a.hacer("UPDATE personas SET activa=1")
    a.hacer("INSERT INTO ajustes VALUES('papelera',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", '{"horas":24}')


class Los:
    """Los dos portales a la vez."""
    def __init__(self, cliente, a, original, base, sesiones):
        self.c, self.a, self.py, self.rs, self.sesiones = cliente, a, original, base, sesiones

    async def pedir(self, metodo, ruta, s=200, datos=None, rol="alumno"):
        return await igual(self.c, self.py, self.rs, self.sesiones, rol, metodo, ruta, {} if datos is None and metodo == "POST" else datos, s)

    async def ver(self, i, rol="admin"):
        async with self.c.get(self.rs + "/api/estado", headers={"Cookie": "vdi_sesion=" + self.sesiones[rol]}) as r:
            return next((e for e in (await r.json())["escritorios"] if e["id"] == i), None)

    async def esperar(self, i, estado, aviso="", s=15):
        fin = time.monotonic() + s
        while time.monotonic() < fin:
            py, rs = self.a.escritorio(i), await self.ver(i)
            if (py or {}).get("estado") == estado and (rs or {}).get("estado") == estado:
                assert aviso is None or rs["aviso"] == aviso, rs
                return rs
            await asyncio.sleep(.05)
        raise AssertionError((i, estado, py and (py["estado"], py["aviso"]), rs and (rs["estado"], rs["aviso"])))

    async def suelto(self, i, *orden, s=200, rol="alumno"):
        """Repite mientras en alguno siga ocupado con lo anterior."""
        for _ in range(100):
            if i not in self.a.servicio.ocupados and (await self.ver(i))["estado"] not in ("arrancando", "apagando"):
                break
            await asyncio.sleep(.05)
        await asyncio.sleep(.3)
        return await self.pedir(*orden, s, rol=rol)


async def ordenes(cliente):
    def mas(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET volumen='perdido' WHERE id='f'")
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,temporal) VALUES('t','T',4,4,'base',?,'vdi-t',1024,1,'aislada','apagado',0,'linux',1)", UUID + "9")
    async with portales(mas, Lento()) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            p = Los(cliente, a, original, base, sesiones)
            await p.pedir("POST", "escritorios/g/encender", 404)
            await p.pedir("POST", "escritorios/e/reiniciar", 409)
            await p.pedir("POST", "escritorios/e/apagar")
            await p.pedir("POST", "escritorios/e/encender")
            await p.esperar("e", "listo")
            await p.suelto("e", "POST", "escritorios/e/encender")
            for x in ("reiniciar", "reset"):
                await p.suelto("e", "POST", "escritorios/e/" + x)
                await p.esperar("e", "listo")
            await p.suelto("e", "POST", "escritorios/e/apagar")
            # Pasa por «apagando» y lo da por parado la conciliación: el motivo no se pierde por el camino.
            assert (await p.esperar("e", "apagado"))["motivo_parada"]["texto"] == "Lo ha parado otra persona."
            assert (await p.ver("e", "alumno"))["motivo_parada"]["texto"] == "Lo paraste tú."
            await p.suelto("e", "POST", "escritorios/e/encender")
            assert "motivo_parada" not in await p.esperar("e", "listo")
            await p.suelto("e", "POST", "escritorios/e/forzar")
            await p.esperar("e", "apagado")
            # Restaurar: guarda el disco de antes y vuelve a ponerlo en marcha si lo estaba.
            await p.suelto("e", "POST", "escritorios/e/encender")
            await p.esperar("e", "listo")
            await p.suelto("e", "POST", "escritorios/e/restaurar")
            await p.esperar("e", "listo")
            # Sin su disco no arranca, y dice qué hacer.
            await p.pedir("POST", "escritorios/f/encender")
            assert "Falta el disco" in (await p.esperar("f", "error", None))["aviso"] and "Falta el disco" in a.escritorio("f")["aviso"]
            # Uno temporal desaparece al apagarse.
            await p.pedir("POST", "escritorios/t/encender")
            await p.esperar("t", "listo", None)
            await asyncio.sleep(11)  # los discos se miran enteros cada 10 s: que conste en uso antes de apagarlo
            await p.suelto("t", "POST", "escritorios/t/apagar")
            for _ in range(100):
                if not await p.ver("t") and not a.escritorio("t"):
                    break
                await asyncio.sleep(.05)
            else:
                raise AssertionError(("el temporal sigue", await p.ver("t"), a.escritorio("t") and a.escritorio("t")["estado"]))
            # A la papelera en marcha.
            await p.suelto("e", "DELETE", "escritorios/e", rol="gestor")
            for _ in range(100):
                if not await p.ver("e") and a.escritorio("e")["estado"] == "papelera":
                    break
                await asyncio.sleep(.05)
            else:
                raise AssertionError("no llega a la papelera")
            await asyncio.sleep(1.5)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert registro(db) == registro(a.db), (registro(db), registro(a.db))
            for sql in ("SELECT id,estado,volumen,generacion,aviso FROM escritorios ORDER BY id", "SELECT escritorio,persona,abierto FROM usos ORDER BY n",
                        "SELECT escritorio,nombre,volumen,tipo FROM puntos", "SELECT * FROM sobrantes"):
                assert db.execute(sql).fetchall() == [tuple(r) for r in a.db.execute(sql)], (sql, db.execute(sql).fetchall(), [tuple(r) for r in a.db.execute(sql)])


async def caida(cliente):
    """El portal muere con todo a medias. Al volver, termina lo empezado y no da nada por encendido."""
    def medias(a):
        inicio(a)
        a.hacer("UPDATE escritorios SET estado='creando' WHERE id='e'")
        a.hacer("UPDATE escritorios SET estado='restaurando' WHERE id='f'")
        a.hacer("UPDATE escritorios SET estado='borrando' WHERE id='g'")
    async with portales(None) as (a, _, datos, sesiones):
        medias(a)
        for n, (i, estado) in enumerate((("h", "listo"), ("i", "arrancando"), ("j", "apagando"), ("k", "copiando"), ("l", "guardando"))):
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so) VALUES(?,?,4,4,'base',?,?,1024,1,'aislada',?,0,'linux')", i, i, f"{UUID[:-1]}1{n}", "vdi-" + i, estado)
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,creado,estado) VALUES('medias','A medias','vdi-plantilla-medias.qcow2',0,'guardando')")
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            a.db.backup(db)
            db.execute("PRAGMA application_id=1347768404")
        for vuelta in range(2):
            async with rust(datos) as base:
                p = Los(cliente, a, None, base, sesiones)
                espera = {"e": "apagado", "f": "apagado", "g": None, "h": "apagado", "i": "error", "j": "apagado", "k": "apagado", "l": "apagado"}
                fin = time.monotonic() + 10
                while True:
                    hay = {i: (await p.ver(i) or {}).get("estado") for i in espera}
                    if hay == espera:
                        break
                    assert time.monotonic() < fin, (vuelta, hay)
                    await asyncio.sleep(.1)
                assert "se apagó mientras" in (await p.ver("i"))["aviso"] and "interrumpió la copia" in (await p.ver("k"))["aviso"]
                assert (await p.ver("l"))["aviso"] == "Se interrumpió el guardado de la plantilla."
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT generacion,volumen FROM escritorios WHERE id='f'").fetchone() == (2, "vdi-f-g2.qcow2")
            assert db.execute("SELECT id,volumen FROM plantillas").fetchall() == [tuple(x) for x in a.db.execute("SELECT id,volumen FROM plantillas WHERE id<>'medias'")]
            assert db.execute("SELECT volumen FROM escritorios WHERE id='l'").fetchone() == ("vdi-l",)
            assert db.execute("SELECT count(*) FROM escritorios WHERE volumen NOT LIKE 'vdi-%'").fetchone() == (0,)
            assert not db.execute("SELECT * FROM sobrantes WHERE volumen IN(SELECT volumen FROM escritorios)").fetchall()


async def entrega(cliente):
    """Entrega una máquina en marcha: la para de verdad y, como este controlador no sabe copiar, la devuelve como estaba."""
    def mas(a):
        inicio(a)
        a.hacer("INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado) VALUES('000000000001','Examen',3,'grupo','general/A','1A','general',1)")
    async with portales(mas, Lento()) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            p = Los(cliente, a, original, base, sesiones)
            await p.pedir("POST", "escritorios/e/apagar")
            await p.pedir("POST", "escritorios/e/encender")
            await p.esperar("e", "listo")

            async def entregar(eid, rol, s):
                async with cliente.post(base + "/api/entregas/000000000001/entregar", json={"escritorio": eid}, headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}) as r:
                    assert r.status == s, (rol, eid, r.status, await r.text())
            await entregar("g", "alumno", 404)
            await entregar("e", "alumno", 202)
            # Con el portal en marcha la base es solo suya: se mira por la web.
            fin = time.monotonic() + 30
            while True:
                e = await p.ver("e", "alumno")
                if e["aviso"] and e["estado"] == "listo":
                    break
                if time.monotonic() >= fin:
                    break
                await asyncio.sleep(.1)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT aviso,viva FROM maquinas_turno").fetchall() == [("No se ha podido guardar la máquina. El escritorio está como estaba.", 1)]
            assert not db.execute("SELECT * FROM maquinas_entregadas").fetchall()


async def altas(cliente):
    os.environ["VDI_PRUEBA_PRISA"] = "1"
    async with portales(inicio, Lento()) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            p = Los(cliente, a, original, base, sesiones)
            async def crear(url, **d):
                async with cliente.post(url + "/api/escritorios", json={"nombre": "Nuevo", "plantilla": "base", "ram": 1024, "cpu": 1, "red": "aislada", **d},
                                        headers={"Origin": url, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                    assert r.status == 201, await r.text()
                    return (await r.json())["id"]
            async def llega(i, *estados, s=10):
                fin = time.monotonic() + s
                while (e := await p.ver(i) or {}).get("estado") not in estados:
                    assert time.monotonic() < fin, (i, e)
                    await asyncio.sleep(.05)
                return e
            uno, dos = await asyncio.gather(crear(base), crear(base, encender=True))
            await llega(uno, "apagado")
            # Nuestra imagen avisa desde dentro. Aquí no hay nadie: sigue arrancando.
            await llega(dos, "arrancando")
            await asyncio.sleep(2)
            assert (await p.ver(dos))["estado"] == "arrancando"
            # Un punto copia el disco, y este controlador no sabe: queda parado, entero y con el aviso.
            async with cliente.post(f"{base}/api/discos/{uno}/puntos", json={"nombre": "Antes"}, headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                assert r.status == 202, await r.text()
            await llega(uno, "copiando", "apagado")
            assert "No se ha perdido nada" in (await llega(uno, "apagado"))["aviso"]
            # Órdenes seguidas y contrarias, sin esperar a ninguna: salen en el orden en que se pidieron.
            async def orden(i, que):
                async with cliente.post(f"{base}/api/escritorios/{i}/{que}", json={}, headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                    return r.status
            async def hasta(i, que, s=10):
                fin = time.monotonic() + s
                while (r := await orden(i, que)) == 409 and time.monotonic() < fin:
                    await asyncio.sleep(.02)
                return r
            for _ in range(8):          # con la anterior aún en marcha contesta 409, como Python
                assert await hasta(dos, "forzar") == 200
                assert await orden(dos, "encender") in (200, 409)
            assert await hasta(dos, "forzar") == 200
            assert not (await llega(dos, "apagado"))["aviso"]
            await asyncio.sleep(2)
            assert (await p.ver(dos))["estado"] == "apagado"
            # Diez a la vez, y todos fuera.
            muchos = await asyncio.gather(*(crear(base) for _ in range(10)))
            await asyncio.gather(*(llega(i, "apagado", s=20) for i in muchos))
            async def fuera(i):
                async with cliente.delete(f"{base}/api/escritorios/{i}", headers={"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                    assert r.status == 200, await r.text()
            await asyncio.gather(*map(fuera, muchos))
            # Lo que sobra, también la copia que no salió, se borra solo.
            await asyncio.sleep(5)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not (sobran := db.execute("SELECT volumen FROM sobrantes").fetchall()), sobran


class SinCopias(Lento):
    """Tampoco sabe copiar discos: como el controlador de pruebas de libvirt."""
    def copiar_disco(self, o, n):
        raise RuntimeError("no se copia")


GUARDADO = ("SELECT id,estado,volumen,aviso,generacion,encendido IS NULL FROM escritorios ORDER BY id", "SELECT escritorio,persona,abierto FROM usos ORDER BY n",
            "SELECT id,nombre,volumen,estado,version,equipo,nvram FROM plantillas ORDER BY id", "SELECT * FROM compartido", "SELECT * FROM sobrantes")


async def plantillas(cliente):
    """Guardar va a la cola. El disco no se puede copiar: todo queda como en Python cuando falla."""
    def mas(a):
        inicio(a)
        a.hacer("UPDATE plantillas SET dueno=3 WHERE id='base'")
        a.hacer("INSERT INTO docencia VALUES(3,'A')")
        # En BIOS: el controlador de pruebas no dice cuánto mide un archivo y no deja escribir las variables UEFI.
        a.hacer("UPDATE escritorios SET edita='base',nvram='vdi-e-vars.fd' WHERE id='e'")
        a.hacer("UPDATE escritorios SET dueno=3,creador=3,edita='base' WHERE id='f'")
    motor = SinCopias()
    async with portales(mas, motor) as (a, original, datos, sesiones):
        async with rust(datos) as base:
            p = Los(cliente, a, original, base, sesiones)
            guardar = {"escritorio": "e", "nombre": "Con GIMP"}
            # Lo denegado, igual que siempre.
            await p.pedir("POST", "plantillas", 403, guardar)
            await p.pedir("POST", "plantillas", 409, guardar, "docente")
            await p.pedir("POST", "plantillas", 404, {**guardar, "escritorio": "g"}, "docente")
            await p.pedir("POST", "discos/e/publicar", 403)
            await p.pedir("POST", "discos/f/publicar", 409, rol="docente")
            await p.pedir("POST", "discos/g/publicar", 404, rol="docente")
            # Solo guardar: publicar no necesita saber cuándo cambió el disco, y ahí el controlador de pruebas sí copia.
            await p.pedir("POST", "escritorios/e/encender")
            await p.esperar("e", "listo")
            # Todo menos lo que miden los discos: los de pega del motor real no tienen el tamaño de los de Python.
            py, rs = [await (await cliente.get(x + "/api/plantillas/base/detalle", headers={"Cookie": "vdi_sesion=" + sesiones["gestor"]})).json() for x in (original, base)]
            for d in (py, rs):
                del d["ocupado"], d["capacidad"]
            assert py == rs, (py, rs)
            await p.pedir("POST", "plantillas", 202, guardar, "docente")
            await p.esperar("e", "error", "No se ha podido completar la operación.")
            assert a.escritorio("e")["aviso"] == "No se ha podido completar la operación."
            # Se puede volver a iniciar.
            await p.suelto("e", "POST", "escritorios/e/encender")
            await p.esperar("e", "listo")
            await p.suelto("e", "POST", "escritorios/e/apagar")
            await p.esperar("e", "apagado")
            await asyncio.sleep(5)                        # lo que sobra se borra solo
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert registro(db) == registro(a.db), (registro(db), registro(a.db))
            for sql in GUARDADO:
                py, rs = ([tuple(r) for r in x.execute(sql)] for x in (a.db, db))
                assert py == rs, (sql, py, rs)


async def examen(cliente):
    """Con un motor que no sabe cortar la red ni copiar discos, el examen lo dice. Nunca da por cortado ni por guardado lo que no lo está."""
    async with portales(inicio) as (_, _, datos, sesiones):
        def sql(*ordenes):
            with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                return [db.execute(o, args).fetchall() for o, *args in ordenes][-1]
        # Enciende antes de que empiece: encendido en pleno examen ya nacería sin red.
        sql(["UPDATE escritorios SET red='internet' WHERE id='e'"], ["UPDATE escritorios SET estado='papelera' WHERE id<>'e'"],
            ["INSERT INTO examenes(id,titulo,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado) VALUES('x','Final','','grupo','general/A','A',?,30,?,'parar',0)", time.time() + 6,
             '{"portapapeles":false,"archivos":false,"sonido":false,"usb":false,"programa":false,"rdp":false,"enlace":false,"otros":false,"red":"nada"}'])
        cab = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        async def hasta(base, que, s=15):
            fin = time.monotonic() + s
            while True:
                async with cliente.get(base + "/api/examenes", headers=cab) as r:
                    u = next((u for x in await r.json() for u in x["puestos"] if u["escritorio"] == "e"), {})
                async with cliente.get(base + "/api/estado", headers=cab) as r:
                    e = next(e for e in (await r.json())["escritorios"] if e["id"] == "e")
                if que(u, e):
                    return
                assert time.monotonic() < fin, (u, e["estado"], e["aviso"])
                await asyncio.sleep(.1)
        async def pedir(base, ruta):
            async with cliente.post(f"{base}/api/{ruta}", json={}, headers=cab | {"Origin": base}) as r:
                assert r.status == 200, await r.text()
        async with rust(datos) as base:
            await pedir(base, "escritorios/e/encender")
            await hasta(base, lambda u, e: e["estado"] == "listo" and not u)
            await hasta(base, lambda u, e: u.get("sin_cortar"))
            await pedir(base, "examenes/x/terminar")
            await hasta(base, lambda u, e: e["estado"] == "copiando")
            await hasta(base, lambda u, e: e["estado"] == "apagado" and u["aviso"].startswith("Sin punto guardado."))
        assert sql(["SELECT fase,guardado,cortada FROM examen_puestos"]) == [("cerrando", 0, 1)] and not sql(["SELECT * FROM puntos"])
        # El portal se cierra a la mitad y vuelve: con su punto ya hecho no guarda otro, acaba y la red queda libre.
        sql(["UPDATE escritorios SET estado='copiando' WHERE id='e'"],
            ["INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco) VALUES('px','e','Examen: Final','vdi-e-ppx.qcow2',?,'examen',1,1)", time.time()])
        async with rust(datos) as base:
            await hasta(base, lambda u, e: u.get("fase") == "hecho" and u["guardado"] and not u["sin_cortar"] and e["estado"] == "apagado")
            await asyncio.sleep(2.5)
        assert sql(["SELECT fase,guardado,cortada,aviso FROM examen_puestos"]) == [("hecho", 1, 0, "")] and len(sql(["SELECT * FROM puntos"])) == 1


async def principal():
    async with aiohttp.ClientSession() as c:
        await {"ordenes": ordenes, "caida": caida, "altas": altas, "plantillas": plantillas, "entrega": entrega, "examen": examen}[sys.argv[2]](c)


if __name__ == "__main__":
    asyncio.run(principal())
