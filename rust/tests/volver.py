"""«pupitre volver» de principio a fin: guardar, usar la versión nueva, volver, usar la anterior y otra vez la nueva.

La base que deja `portales` es la de una versión anterior: no tiene ninguna tabla propia. Con PRUEBA_ANTERIOR=<binario de
esa versión> además se arranca de verdad sobre la base preparada; sin él, lo que ella haría se hace con SQL."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

import aiohttp
from papelera import preparar
from solo_base import PROPIAS, arrancar, portales

BIN = sys.argv[1]
ANTERIOR = os.environ.get("PRUEBA_ANTERIOR", "")


def filas(datos, sql, *p):
    """Con el portal parado: en marcha tiene la base para él solo."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        return db.execute(sql, p).fetchall()


def objetos(datos):
    return {(t, n) for t, n in filas(datos, "SELECT type,name FROM sqlite_master WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'")}


def huella(datos):
    with closing(sqlite3.connect(f"file:{datos / 'portal.db'}?mode=ro", uri=True)) as db:
        return hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()


def volver(datos, *args, bien=True, dice=(), entorno=None, antes=None):
    p = subprocess.run([BIN, "volver", *args], env={**os.environ, "VDI_DATOS": str(datos), **(entorno or {})},
                       capture_output=True, text=True, timeout=60, preexec_fn=antes, stdin=subprocess.DEVNULL)
    sale = p.stdout + p.stderr
    assert (p.returncode == 0) == bien, (args, p.returncode, sale)
    for t in [dice] if isinstance(dice, str) else dice:
        assert t in sale, (args, t, sale)
    return sale


async def portal(datos, binario=None):
    antes, sys.argv[1] = sys.argv[1], binario or BIN
    try:
        p = await arrancar(datos)
    finally:
        sys.argv[1] = antes
    linea = (await asyncio.wait_for(p.stdout.readline(), 90)).decode().strip()
    if not linea.startswith("Pupitre en "):
        raise AssertionError((linea, (await p.stderr.read()).decode()))
    return p, linea.removeprefix("Pupitre en ")


async def parar(p):
    p.terminate()
    await asyncio.wait_for(p.wait(), 20)


async def usar(cliente, datos, sesiones, hace, binario=None):
    """Arranca el portal, deja hacer y lo para. Devuelve lo que escribió en el registro."""
    p, base = await portal(datos, binario)

    async def pedir(metodo, ruta, d=None, cod=(200, 201, 202), rol="admin"):
        h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
        async with cliente.request(metodo, base + "/api/" + ruta, headers=h, json=d) as r:
            x = await r.json()
            assert r.status in cod, (metodo, ruta, r.status, x)
            return x

    try:
        await hace(pedir)
    finally:
        await parar(p)
    return (await p.stderr.read()).decode()


async def nada(pedir):
    pass


def llenar(datos):
    """Filas de verdad en lo que solo tiene la versión nueva."""
    ahora = time.time()
    for sql in (
        "INSERT INTO timos_sesiones(id,titulo,escenario,creada_por,creada) VALUES('t1','Correos raros','banco',1,1)",
        "INSERT INTO timos_alumnos VALUES('t1',4,1)",
        "INSERT INTO timos_respuestas(sesion,persona,correo,explicacion,cuando) VALUES('t1',4,'c1','lo vi por el enlace',2)",
        f"INSERT INTO guias(id,autor,titulo,creado,cambiado) VALUES('g1',1,'Guía',{ahora},{ahora})",
        "INSERT INTO guia_pasos VALUES('p1','g1',1,'Abre',1,1,1,3,x'010203')",
        "INSERT INTO cuaderno(id,persona,escritorio,nombre,cuando,orden,bytes,foto) VALUES('c1',4,'e','Uno',1,1,2,x'beef')",
        "INSERT INTO nube_archivos(id,persona,nombre,texto,creado,tocado) VALUES(7,4,'n','hola',1,1)",
        "INSERT INTO nube_maquinas VALUES('e',7,'b',1)",
        "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('pt','e','Antes','vdi-e-p1',1,'manual')",
        "INSERT INTO puntos_disco2 VALUES('pt','vdi-e-p1-d2',5)",
        "INSERT INTO desuso_protegidos VALUES('e')",
        "INSERT INTO desuso_usos VALUES('e',5)",
        "UPDATE desuso SET activo=1, dias=90",
        "INSERT INTO apagado_reglas VALUES('','rol','alumno',60,NULL,15,2)",
        "INSERT INTO apagado_prorrogadas VALUES('e',1,1)",
        "INSERT INTO historia(escritorio,cuando,tipo) VALUES('e',1,'creado')",
        "INSERT INTO pruebas_carga(escritorio,dueno,cuando,datos) VALUES('e',4,1,'{}')",
        f"INSERT INTO correos_reservas(persona,cuando,texto) VALUES(4,{ahora},'viejo')",
    ):
        filas(datos, sql)


# Lo que tiene que volver tal cual: tabla y consulta.
VUELVEN = ["SELECT * FROM timos_sesiones", "SELECT * FROM timos_alumnos", "SELECT * FROM timos_respuestas", "SELECT * FROM guias",
           "SELECT * FROM guia_pasos", "SELECT * FROM nube_archivos", "SELECT titulo FROM timos_sesiones"]
# Cuelgan del escritorio «e», que la versión anterior borra entre medias.
DE_E = ["nube_maquinas", "desuso_protegidos", "apagado_prorrogadas", "puntos_disco2"]


async def ida_y_vuelta(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        volver(datos, "mirar", bien=False, dice="No hay ninguna copia")
        viejos = objetos(datos)
        volver(datos, "guardar", dice="Guardada")

        async def en_marcha(pedir):
            volver(datos, "volver", "--si", bien=False, dice="El portal está en marcha")

        await usar(cliente, datos, sesiones, en_marcha)
        nuevos = objetos(datos) - viejos
        assert ("table", "timos_sesiones") in nuevos and any(t == "trigger" for t, _ in nuevos), nuevos
        llenar(datos)
        antes = {q: filas(datos, q) for q in VUELVEN}

        # Cada negativa dice por qué, con nombres, y cómo salir. No cambia nada.
        (datos / "almacenes.json").write_text(json.dumps({"discos": {"vdi-e": {"almacen": "Grande"}}}))
        filas(datos, "INSERT INTO nodos(id,nombre,direccion,creado) VALUES(1,'dos','otro',1)")
        filas(datos, "INSERT INTO nodo_escritorios VALUES('g',1,'g','vdi-g',0)")
        filas(datos, "INSERT INTO suspendidos(escritorio,archivo,bytes,desde) VALUES('f','vdi-f-ram',1,1)")
        filas(datos, "INSERT INTO redes(id,nombre,clase,dueno,categoria,rango,creado) VALUES(50,'Aula 3','grupo',1,'','10.9.0.0/24',1)")
        filas(datos, "INSERT INTO redes_centro(red) SELECT 50")
        filas(datos, "INSERT INTO reto_aperturas(id,reto,foto,despliegue,abierta,creado) VALUES('r','x','{}','d',1,1)")
        filas(datos, "INSERT INTO ajustes(clave,valor) VALUES('copias','{\"cifrado\":\"abc\"}') ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor")
        igual = huella(datos)
        for orden in (["mirar"], ["volver", "--si"]):
            volver(datos, *orden, bien=False, dice=("NO SE PUEDE VOLVER", "almacén principal", "«e»", "otros servidores", "«g»", "suspendidos", "«f»",
                                                    "redes del centro", "retos abiertos", "COPIAS CIFRADAS", "SIN cifrar"))
        assert huella(datos) == igual, "una negativa no toca nada"
        (datos / "almacenes.json").unlink()
        for sql in ("DELETE FROM nodo_escritorios", "DELETE FROM suspendidos", "DELETE FROM redes_centro", "UPDATE reto_aperturas SET abierta=0"):
            filas(datos, sql)
        volver(datos, "mirar", dice=("COPIAS CIFRADAS", "laboratorio de timos", "guías", "limpieza por desuso", "como están ahora"))

        # Corte en cada paso: queda la de antes o la preparada, y repetir lo termina.
        for paso in ("copia", "preparada", "puesta"):
            with tempfile.TemporaryDirectory() as t:
                d = Path(t) / "datos"
                shutil.copytree(datos, d, ignore=shutil.ignore_patterns("*.sock"))
                antes_corte = huella(d)
                volver(d, "volver", "--si", bien=False, entorno={"PUPITRE_CORTE": paso})
                assert filas(d, "PRAGMA integrity_check") == [("ok",)]
                if paso == "puesta":
                    assert ("table", "timos_sesiones") not in objetos(d)
                else:
                    assert huella(d) == antes_corte, paso
                volver(d, "volver", "--si")
                assert ("table", "timos_sesiones") not in objetos(d) and filas(d, "SELECT titulo FROM apartado_timos_sesiones")

        # Sin sitio: no se cambia nada.
        def poco_sitio():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (16384, 16384))

        igual = huella(datos)
        volver(datos, "volver", "--si", bien=False, antes=poco_sitio)
        assert huella(datos) == igual

        volver(datos, "volver", "--si", dice="volver/deshacer/")
        quedan = {x for x in objetos(datos) if not x[1].startswith(("apartado_", "sqlite"))}
        assert quedan == viejos, (quedan - viejos, viejos - quedan)
        assert filas(datos, "PRAGMA journal_mode") == [("wal",)] and filas(datos, "PRAGMA integrity_check") == [("ok",)]
        assert filas(datos, "SELECT COUNT(*) FROM apartado_guia_pasos") == [(1,)]
        volver(datos, "volver", "--si", dice="ya está preparada")

        # La versión anterior: entra, crea, borra un escritorio al que apunta lo apartado y ve la lista.
        if ANTERIOR:
            async def trabajar(pedir):
                assert any(e["id"] == "e" for e in (await pedir("GET", "estado"))["escritorios"])
                await pedir("POST", "escritorios", dict(nombre="Con la anterior", plantilla="base", ram=1024, cpu=1, red="aislada", dueno=1))
                await pedir("DELETE", "escritorios/e")
                for _ in range(60):
                    lista = (await pedir("GET", "estado"))["escritorios"]
                    if any(e["nombre"] == "Con la anterior" and e["estado"] not in ("creando",) for e in lista):
                        break
                    await asyncio.sleep(0.5)
                assert any(e["nombre"] == "Con la anterior" for e in lista), lista
                # A la papelera y fuera de ella: así se borra del todo, con sus cascadas.
                piezas = await pedir("GET", "papelera")
                assert piezas, "«e» está en la papelera"
                for x in piezas:
                    await pedir("DELETE", f"papelera/{x['id']}")
                for _ in range(120):
                    if not await pedir("GET", "papelera"):
                        break
                    await asyncio.sleep(0.5)
                assert not await pedir("GET", "papelera")

            registro = await usar(cliente, datos, sesiones, trabajar, ANTERIOR)
            assert "not authorized" not in registro and "panicked" not in registro, registro
            assert filas(datos, "SELECT COUNT(*) FROM escritorios WHERE id='e'") == [(0,)], "la anterior lo ha borrado del todo"
        else:
            filas(datos, "DELETE FROM puntos WHERE escritorio='e'")
            filas(datos, "DELETE FROM escritorios WHERE id='e'")

        registro = await usar(cliente, datos, sesiones, nada)
        assert "Recuperado lo que se apartó" in registro, registro
        assert not [n for _, n in objetos(datos) if n.startswith("apartado_")]
        assert nuevos <= objetos(datos), nuevos - objetos(datos)
        for q in VUELVEN:
            assert filas(datos, q) == antes[q], (q, filas(datos, q), antes[q])
        for tabla in DE_E:
            assert filas(datos, f"SELECT COUNT(*) FROM {tabla}") == [(0,)], tabla
        assert filas(datos, "SELECT COUNT(*) FROM cuaderno") == [(1,)] and filas(datos, "SELECT COUNT(*) FROM correos_reservas") == [(0,)]
        assert filas(datos, "SELECT activo,dias FROM desuso") == [(1, 90)], "los ajustes vuelven"
        assert filas(datos, "SELECT COUNT(*) FROM desuso_usos WHERE cuando<100") == [(0,)], "el plazo de desuso empieza de cero"
        assert filas(datos, "PRAGMA foreign_key_check") == []


def rellenar(datos, tablas):
    """Una fila en cada tabla, sea cual sea: así una tabla nueva de propias.sql entra en la prueba sola."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        for tabla in sorted(tablas):
            if db.execute(f"SELECT 1 FROM {tabla}").fetchone():
                continue
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (tabla,)).fetchone()[0]
            valores = {}
            for _, nombre, tipo, obliga, fabrica, clave in db.execute(f"PRAGMA table_info({tabla})").fetchall():
                if fabrica is not None and not clave:
                    continue
                vale = re.search(rf"CHECK\s*\(\s*{nombre}\s+IN\s*\(\s*'([^']*)'", sql)
                numero = "INT" in tipo.upper() or "REAL" in tipo.upper()
                valores[nombre] = vale[1] if vale else 1 if numero else b"x" if "BLOB" in tipo.upper() else "x"
            db.execute(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", list(valores.values()))


async def todas_las_tablas(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        viejas = {n for t, n in objetos(datos) if t == "table"}
        volver(datos, "guardar")
        await usar(cliente, datos, sesiones, nada)
        nuevas = {n for t, n in objetos(datos) if t == "table"} - viejas
        propias = set(PROPIAS) & {n for _, n in objetos(datos)}
        assert propias <= nuevas, propias - nuevas
        rellenar(datos, nuevas)
        # Lo que se negaría tiene su prueba aparte: aquí se quita para poder volver y se pone después.
        negadas = ["nodo_escritorios", "suspendidos", "redes_centro"]
        for tabla in negadas:
            filas(datos, f"DELETE FROM {tabla}")
        filas(datos, "UPDATE reto_aperturas SET abierta=0")
        nuevas -= set(negadas)
        cuantas = {t: filas(datos, f"SELECT COUNT(*) FROM {t}")[0][0] for t in nuevas}
        assert all(cuantas.values()), cuantas
        volver(datos, "volver", "--si")
        assert {t: filas(datos, f"SELECT COUNT(*) FROM apartado_{t}")[0][0] for t in nuevas} == cuantas
        total = sum(filas(datos, f"SELECT COUNT(*) FROM apartado_{t}")[0][0] for t in nuevas | set(negadas))
        registro = await usar(cliente, datos, sesiones, nada)
        assert f"({total} filas)" in registro, (total, registro)
        assert nuevas <= {n for t, n in objetos(datos) if t == "table"}


async def datos_de_antes(cliente):
    async with portales(preparar) as (_, _, datos, sesiones):
        volver(datos, "guardar")
        await usar(cliente, datos, sesiones, nada)
        # Lo hecho después de actualizar: una cuenta, un escritorio y «e» restaurado a otro disco.
        filas(datos, "INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado) VALUES(40,'nueva','Nueva','A','alumno','x',1)")
        filas(datos, "INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('n','De después',40,40,'base','n','vdi-n',1024,1,'aislada','listo',1)")
        filas(datos, "UPDATE escritorios SET volumen='vdi-e-g2', generacion=2 WHERE id='e'")
        filas(datos, "INSERT INTO sobrantes VALUES('vdi-e')")
        igual = huella(datos)
        volver(datos, "volver", "--si", "--datos-de-antes", bien=False, dice=("Apágalos", "«De después»"))
        assert huella(datos) == igual
        filas(datos, "UPDATE escritorios SET estado='apagado' WHERE id='n'")
        volver(datos, "mirar", "--datos-de-antes", dice=("nueva", "De después", "vdi-n", "no se borran"))
        volver(datos, "volver", "--si", "--datos-de-antes")
        assert filas(datos, "SELECT volumen,generacion FROM escritorios WHERE id='e'") == [("vdi-e-g2", 2)], "el disco de hoy"
        assert filas(datos, "SELECT id FROM escritorios WHERE id='n'") == [] and filas(datos, "SELECT * FROM sobrantes") == []
        assert ("vdi-n",) in filas(datos, "SELECT volumen FROM apartado_discos")
        assert filas(datos, "SELECT valor FROM ajustes WHERE clave='ultima_persona'") == [("40",)]
        if ANTERIOR:
            # La de antes arranca sobre la base casada. Su lista de discos sueltos no se puede mirar aquí: el motor
            # simulado solo conoce los discos que nombra la base.
            async def mirar(pedir):
                assert any(e["id"] == "e" for e in (await pedir("GET", "estado"))["escritorios"])

            registro = await usar(cliente, datos, sesiones, mirar, ANTERIOR)
            assert "not authorized" not in registro and "panicked" not in registro, registro
        volver(datos, "deshacer", "--si", dice="Hecho")
        assert filas(datos, "SELECT id FROM escritorios WHERE id='n'") == [("n",)]
        assert filas(datos, "SELECT usuario FROM personas WHERE id=40") == [("nueva",)]
        volver(datos, "deshacer", "--si", dice="No hay ninguna vuelta")


async def otros_servidores(cliente):
    """Con escritorios en un nodo, hacia una versión que ya tenía nodos: ni se deja nada a medias ni se borra allí nada."""
    async with portales(preparar) as (_, _, datos, sesiones):
        await usar(cliente, datos, sesiones, nada)
        filas(datos, "INSERT INTO nodos(id,nombre,direccion,creado) VALUES(1,'dos','prueba:/no',1)")
        filas(datos, "INSERT INTO nodo_escritorios VALUES('e',1,'u','vdi-e',0)")
        filas(datos, "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('pt','e','Antes','vdi-e-p1',1,'mano')")
        # La anterior de este caso: la misma sin lo que se ha añadido ahora a los nodos.
        with tempfile.TemporaryDirectory() as t:
            vieja = Path(t) / "portal.db"
            shutil.copy(datos / "portal.db", vieja)
            with closing(sqlite3.connect(vieja)) as db, db:
                for sql in ("DROP TRIGGER nodo_puntos_suelta", "DROP TRIGGER nodo_memoria_suelta", "DROP TABLE nodo_trabajos"):
                    db.execute(sql)
            (datos / "volver" / "antes" / "1").mkdir(parents=True)
            shutil.copy(vieja, datos / "volver" / "antes" / "1" / "portal.db")
        filas(datos, "UPDATE escritorios SET estado='suspendido' WHERE id='e'")
        filas(datos, "INSERT INTO suspendidos(escritorio,archivo,bytes,desde) VALUES('e','vdi-e-ram.save',1,1)")
        volver(datos, "volver", "--si", bien=False, dice=("a medias o suspendidos", "«e»"))
        filas(datos, "DELETE FROM suspendidos")
        filas(datos, "DELETE FROM nodo_borrar")
        filas(datos, "UPDATE escritorios SET estado='apagado' WHERE id='e'")
        for de_antes in ([], ["--datos-de-antes"]):
            with tempfile.TemporaryDirectory() as t:
                d = Path(t) / "datos"
                shutil.copytree(datos, d, ignore=shutil.ignore_patterns("*.sock"))
                if de_antes:
                    # Lo de después de actualizar: otro disco para «e».
                    filas(d, "UPDATE escritorios SET volumen='vdi-e-g2', generacion=2 WHERE id='e'")
                    filas(d, "UPDATE nodo_escritorios SET volumen='vdi-e-g2'")
                volver(d, "volver", "--si", *de_antes, dice="puntos de recuperación de escritorios de otros")
                quedan = {n for _, n in objetos(d)}
                assert not {"nodo_puntos_suelta", "nodo_memoria_suelta", "nodo_trabajos"} & quedan, quedan
                assert filas(d, "SELECT * FROM nodo_borrar") == [], "no se borra nada en el nodo"
                assert filas(d, "SELECT volumen FROM puntos") == [("vdi-e-p1",)]
                assert filas(d, "SELECT volumen FROM nodo_escritorios") == [("vdi-e-g2" if de_antes else "vdi-e",)]
                await usar(cliente, d, sesiones, nada)
                assert {"nodo_puntos_suelta", "nodo_memoria_suelta", "nodo_trabajos"} <= {n for _, n in objetos(d)}
                assert filas(d, "SELECT * FROM nodo_borrar") == []
        # Y entre dos versiones que ya lo tienen todo: casar no puede disparar el borrado de los puntos en el nodo.
        shutil.rmtree(datos / "volver")
        volver(datos, "guardar")
        volver(datos, "volver", "--si", "--datos-de-antes")
        assert filas(datos, "SELECT volumen FROM puntos") == [("vdi-e-p1",)]
        assert filas(datos, "SELECT * FROM nodo_borrar") == [], "los puntos del nodo no se apuntan para borrar"


async def main():
    async with aiohttp.ClientSession() as cliente:
        await ida_y_vuelta(cliente)
        await todas_las_tablas(cliente)
        await datos_de_antes(cliente)
        await otros_servidores(cliente)
    print("bien", "(con la versión anterior de verdad)" if ANTERIOR else "(sin binario anterior)")


asyncio.run(main())
