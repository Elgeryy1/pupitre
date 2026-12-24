"""«¿Cabe la clase de mañana?», por HTTP contra el portal de Rust: la cuenta por tramos, medianoche y cambio de hora,
varias máquinas por persona y lo que ve cada quien. Solo lee: no hay nada que cortar a medias."""
import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import os
import sqlite3
import time

os.environ["TZ"] = "Europe/Madrid"
time.tzset()

import aiohttp
from solo_base import portales, rust

# Después de importar: solo_base borra las variables VDI_ que haya.
os.environ["VDI_RAM_MAX"] = "16384"
os.environ["VDI_PRUEBA_SIN_REPASOS"] = "1"
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"          # se cambian los datos con el portal en marcha

GB = 1024
HOY = date.today()
MANANA = HOY + timedelta(1)
IDS, SESIONES = {}, {}


def cambio(mes):
    """El próximo último domingo de ese mes."""
    for anyo in (HOY.year, HOY.year + 1):
        d = date(anyo, mes, 31)
        while d.weekday() != 6:
            d -= timedelta(1)
        if d > HOY:
            return d


def ts(dia, hora):
    return datetime.combine(dia, datetime.strptime(hora, "%H:%M").time()).timestamp()


def base(a):
    """La docente lleva A. B es de su categoría y no la lleva. «Secreto» es de otra categoría."""
    IDS["admin"], IDS["docente"] = (a.db.execute("SELECT id FROM personas WHERE usuario=?", (u,)).fetchone()[0] for u in ("admin", "docente"))
    a.hacer("INSERT INTO docencia VALUES(?,'A')", IDS["docente"])
    a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
    a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,memoria,cpus,disco,estado,creada) VALUES('base','Base','','base.qcow2',1024,1,10,'lista',0)") \
        if not a.db.execute("SELECT 1 FROM plantillas").fetchone() else None
    plantilla = a.db.execute("SELECT id FROM plantillas").fetchone()[0]
    for usuario, rol, categoria in (("jefa", "docente", "otra"), ("gestora", "gestor", "otra")):
        IDS[usuario] = a.crear_persona(usuario, usuario, "", rol, categoria=categoria, cifrada="externa$$")[0]
        SESIONES[usuario] = a.abrir_sesion(IDS[usuario])
    a.hacer("INSERT INTO docencia VALUES(?,'Secreto')", IDS["jefa"])
    for grupo, categoria, cuantos, ram in (("A", "general", 3, 2 * GB), ("B", "general", 3, 4 * GB), ("Secreto", "otra", 2, 4 * GB)):
        for n in range(cuantos):
            usuario = f"{grupo.lower()}{n}"
            IDS[usuario] = a.crear_persona(usuario, usuario, grupo, "alumno", categoria=categoria, cifrada="externa$$")[0]
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES(?,?,?,?,?,?,?,?,1,'aislada','apagado',0)",
                    usuario, usuario, IDS[usuario], IDS["admin"], plantilla, usuario, "vdi-" + usuario, ram)


class Banco:
    def __init__(self, cliente, url, datos, sesiones):
        self.c, self.url, self.datos, self.s = cliente, url, datos, sesiones

    def sql(self, texto, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=10)) as db, db:
            db.execute(texto, args)

    def limpiar(self):
        for tabla in ("reservas", "horarios", "cuotas", "despliegues", "despliegue_piezas", "despliegue_para"):
            self.sql(f"DELETE FROM {tabla}")
        self.sql("DELETE FROM ajustes WHERE clave='festivos'")
        self.sql("DELETE FROM escritorios WHERE despliegue IS NOT NULL")

    def reserva(self, grupo, unidades, desde, hasta, dia=MANANA, de="admin", categoria="general", titulo="Clase", ambito="grupo"):
        fin = ts(dia, hasta) if hasta > desde else ts(dia + timedelta(1), hasta)
        self.sql("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','memoria',?,?,?,?,?,?,?,?,0,0)",
                 titulo, IDS[de], categoria, ambito, grupo, unidades, ts(dia, desde), fin)

    def horario(self, objeto, encender, apagar, ambito="grupo", de="admin", dias="0123456", saltar="", nombre="H"):
        self.sql("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,apagar,saltar,creado) VALUES(?,?,?,?,?,?,?,?,0)",
                 nombre, IDS[de], ambito, objeto, dias, encender, apagar, saltar)

    async def pedir(self, rol, dia=None, estado=200):
        h = {"Cookie": "vdi_sesion=" + self.s[rol]} if rol else {}
        ruta = "/api/reservas/cabe" + ("" if dia is None else f"?dia={dia}")
        async with self.c.get(self.url + ruta, headers=h) as r:
            x = await r.json()
            assert r.status == estado, (rol, dia, r.status, x)
            return x


def horas(x):
    return [(datetime.fromtimestamp(t["desde"]).strftime("%H:%M"), datetime.fromtimestamp(t["hasta"]).strftime("%H:%M")) for t in x["tramos"]]


async def permisos(b):
    await b.pedir(None, estado=401)
    await b.pedir("alumno", estado=403)
    for dia in ("ayer", "2026-13-01", "2026-1-1", HOY - timedelta(1), HOY + timedelta(400)):
        await b.pedir("admin", dia, 400)
    x = await b.pedir("docente")
    assert x["dia"] == str(MANANA) and x["manana"] and x["capacidad"] == 16 * GB and not x["tramos"], x
    assert x["resumen"] == "Para mañana no hay nada reservado ni programado.", x
    assert (await b.pedir("admin", HOY))["resumen"].startswith("Para hoy")


async def cuenta(b):
    b.limpiar()
    b.reserva("general/A", 10 * GB, "10:00", "11:00")
    x = await b.pedir("admin")
    assert x["resumen"] == "Mañana cabe todo. Como mucho se usarán 10 GB de 16 GB, a las 10:00.", x
    assert horas(x) == [("10:00", "11:00")] and x["tramos"][0]["cabe"] == "si", x
    # Un horario que enciende B (12 GB) a la misma hora: seguro que no cabe
    b.horario("general/B", "10:00", "11:00")
    x = await b.pedir("admin")
    assert x["resumen"] == "Mañana a las 10:00 no caben A y B: faltan 6 GB.", x
    t = x["tramos"][0]
    assert (t["cabe"], t["falta"], t["seguro"]) == ("no", 6 * GB, 22 * GB), t
    assert [(c["nombre"], c["reservado"], c["programado"], c["posible"]) for c in t["clases"]] == [("A", 10 * GB, 0, 0), ("B", 0, 12 * GB, 0)], t
    # Lo que un horario enciende dentro de la reserva de su clase no se cuenta dos veces
    b.limpiar()
    b.reserva("general/A", 6 * GB, "10:00", "11:00")
    b.horario("general/A", "10:00", "11:00")
    t = (await b.pedir("admin"))["tramos"][0]
    assert t["total"] == 6 * GB and t["clases"][0]["programado"] == 0, t
    # Y lo que no le llega, sí
    b.sql("UPDATE reservas SET unidades=?", 2 * GB)
    t = (await b.pedir("admin"))["tramos"][0]
    assert t["total"] == 6 * GB and t["clases"][0]["programado"] == 4 * GB, t
    # El horario de quien ya no lleva el grupo está en pausa: no enciende nada
    b.limpiar()
    b.horario("general/B", "10:00", "11:00", de="docente")
    assert not (await b.pedir("admin"))["tramos"]
    # Saltado, en un día que no toca o festivo no cuenta
    b.limpiar()
    b.horario("general/B", "10:00", "11:00", saltar=str(MANANA))
    assert not (await b.pedir("admin"))["tramos"]
    b.sql("UPDATE horarios SET saltar='', dias=?", str((MANANA.weekday() + 3) % 7))
    assert not (await b.pedir("admin"))["tramos"]
    b.sql("UPDATE horarios SET dias='0123456'")
    b.sql("INSERT INTO ajustes VALUES('festivos',?)", json.dumps([str(MANANA)]))
    assert not (await b.pedir("admin"))["tramos"]


async def despliegue(b):
    """Dos máquinas por persona: la reserva de una por cabeza no basta si se encienden las dos."""
    b.limpiar()
    b.sql("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d1','Servidor y cliente',?,'general',1)", IDS["docente"])
    b.sql("INSERT INTO despliegue_para VALUES('d1','grupo','general/A')")
    for pieza in ("servidor", "cliente"):
        b.sql("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES(?,'d1',?,'base',?,1,'aislada',1)", pieza, pieza, 2 * GB)
        for n in range(3):
            i = f"{pieza}{n}"
            b.sql("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue,pieza)
                SELECT ?,?,?,creador,plantilla,?,?,?,1,'aislada','apagado',0,'d1',? FROM escritorios WHERE id='a0'""", i, i, IDS[f"a{n}"], i, "vdi-" + i, 2 * GB, pieza)
    assert not (await b.pedir("admin"))["tramos"], "sin reserva ni horario no se sabe cuándo se usa"
    b.reserva("general/A", 6 * GB, "09:00", "10:00")
    x = await b.pedir("admin")
    t = x["tramos"][0]
    assert (t["cabe"], t["seguro"], t["total"]) == ("si", 6 * GB, 12 * GB), t
    assert t["clases"][0]["posible"] == 6 * GB, t
    b.reserva("general/B", 8 * GB, "09:00", "10:00")
    x = await b.pedir("admin")
    assert x["resumen"] == "Mañana a las 9:00 puede que no quepan A y B: si se encienden todos los escritorios, faltan 4 GB.", x
    # Con un horario del despliegue ya se sabe qué se enciende: seguro, no supuesto
    b.horario("d1", "09:00", "10:00", ambito="despliegue")
    t = (await b.pedir("admin"))["tramos"][0]
    assert (t["cabe"], t["falta"], t["seguro"], t["total"]) == ("no", 4 * GB, 20 * GB, 20 * GB), t


async def medianoche(b):
    b.limpiar()
    b.reserva("general/A", 4 * GB, "23:00", "01:00", dia=MANANA)
    x = await b.pedir("admin", MANANA)
    assert horas(x) == [("23:00", "00:00")], x
    x = await b.pedir("admin", MANANA + timedelta(1))
    assert horas(x) == [("00:00", "01:00")], x
    b.horario("general/B", "22:00", "00:30")
    x = await b.pedir("admin", MANANA + timedelta(1))
    assert horas(x) == [("00:00", "00:30"), ("00:30", "01:00"), ("22:00", "00:00")], x
    assert [t["total"] for t in x["tramos"]] == [16 * GB, 4 * GB, 12 * GB], x


async def cambio_de_hora(b):
    for mes, largo in ((3, 2), (10, 4)):
        dia = cambio(mes)
        b.limpiar()
        b.reserva("general/A", 4 * GB, "01:00", "04:00", dia=dia)
        x = await b.pedir("admin", dia)
        assert x["tramos"][0]["hasta"] - x["tramos"][0]["desde"] == largo * 3600, (dia, x)
        assert horas(x) == [("01:00", "04:00")], (dia, x)
        b.limpiar()
        b.horario("general/A", "08:00", "09:00")
        assert horas(await b.pedir("admin", dia)) == [("08:00", "09:00")], dia
        # Sin parada se cuenta un día desde que se enciende, y el día no se corta antes ni después
        b.sql("UPDATE horarios SET apagar=''")
        x = await b.pedir("admin", dia)
        assert x["tramos"][0]["desde"] == int(ts(dia, "00:00")), (dia, x)
        assert x["tramos"][-1]["hasta"] == int(ts(dia + timedelta(1), "00:00")), (dia, x)


async def vistas(b):
    """Cada quien ve los nombres que hoy puede ver; de lo demás, solo que está."""
    b.limpiar()
    b.reserva("general/A", 8 * GB, "10:00", "11:00", de="docente")
    b.reserva("otra/Secreto", 6 * GB, "10:00", "11:00", de="jefa", categoria="otra", titulo="Examen secreto")
    b.horario("otra/Secreto", "10:00", "11:00", de="jefa", nombre="Horario secreto")
    b.horario("general/B", "10:00", "11:00", de="admin", nombre="Horario de B")
    x = await b.pedir("docente")
    assert x["resumen"] == "Mañana a las 10:00 no caben A y 2 clases: faltan 14 GB.".replace("A y 2 clases", "A y otras 2 clases"), x
    t = x["tramos"][0]
    assert [(c["nombre"], c["mia"]) for c in t["clases"]] == [("A", True)], t
    assert len(t["otras"]) == 2 and "Secreto" not in json.dumps(x) and "secreto" not in json.dumps(x), x
    x = await b.pedir("admin")
    assert x["resumen"] == "Mañana a las 10:00 no caben A, B y Secreto (Otra): faltan 14 GB.", x
    assert not x["tramos"][0]["otras"], x
    x = await b.pedir("gestora")
    assert [c["nombre"] for c in x["tramos"][0]["clases"]] == ["Secreto"] and "faltan 14 GB" in x["resumen"], x
    assert '"A"' not in json.dumps(x) and '"B"' not in json.dumps(x), x
    x = await b.pedir("jefa")
    assert [c["nombre"] for c in x["tramos"][0]["clases"]] == ["Secreto"] and x["tramos"][0]["clases"][0]["mia"] is True, x


async def topes(b):
    b.limpiar()
    b.horario("general/A", "10:00", "11:00")
    b.horario("otra/Secreto", "10:00", "11:00", de="jefa")
    b.sql("INSERT INTO cuotas VALUES('limite-grupo','general/A',?)", json.dumps({"marcha": 1, "cpu": None, "ram": 4 * GB}))
    b.sql("INSERT INTO cuotas VALUES('limite-grupo','otra/Secreto',?)", json.dumps({"marcha": 1, "cpu": None, "ram": None}))
    x = await b.pedir("docente")
    assert x["topes"] == ["A puede tener 1 en marcha a la vez y se iniciarían 3.", "A puede usar 4 GB a la vez y se iniciarían 6 GB."], x


async def principal():
    async with aiohttp.ClientSession() as cliente, portales(base) as (_, _, datos, sesiones):
        async with rust(datos) as url:
            b = Banco(cliente, url, datos, {**sesiones, **SESIONES})
            for prueba in (permisos, cuenta, despliegue, medianoche, cambio_de_hora, vistas, topes):
                await prueba(b)
                print("bien:", prueba.__name__)

if __name__ == "__main__":
    asyncio.run(principal())
