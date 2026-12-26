"""Traer un centro desde otro portal (solo Rust): permisos, archivos hostiles, ensayo, choques, repetir,
caída y reanudar, falta de sitio y deshacer. Los discos son qcow2 de verdad y pequeños."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import asynccontextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

import aiohttp
from solo_base import arrancar, portales

QEMU = shutil.which("qemu-img")
azar = random.Random(7)
LLENO = Path(tempfile.gettempdir()) / f"pupitre-mudanza-lleno-{os.getpid()}"
os.environ["VDI_PRUEBA_LLENO"] = str(LLENO)
os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"  # para mirar la base con el portal en marcha
os.environ.pop("VDI_MUDANZA", None)


def disco(carpeta, nombre, bytes_=1 << 16):
    crudo = carpeta / (nombre + ".raw")
    crudo.write_bytes(azar.randbytes(bytes_).ljust(8 << 20, b"\0"))
    subprocess.run([QEMU, "convert", "-f", "raw", "-O", "qcow2", crudo, carpeta / nombre], check=True)
    crudo.unlink()
    return ficha(carpeta, nombre)


def ficha(carpeta, nombre):
    d = (carpeta / nombre).read_bytes()
    return {"archivo": nombre, "bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()}


def centro(carpeta, discos=20, tam=1 << 16):
    """300 personas en 8 grupos, sus docentes, plantillas, redes y despliegues."""
    carpeta.mkdir(exist_ok=True)
    grupos = [{"id": f"g{i}", "nombre": f"SMX{i}", "categoria": "c1", "docentes": [f"d{i}", f"d{i + 8}"]} for i in range(8)]
    personas = [{"id": f"d{i}", "usuario": f"profe{i}", "nombre": f"Docente {i}", "correo": f"profe{i}@centro.test",
                 "rol": "docente", "categoria": "c1"} for i in range(18)]
    personas += [{"id": f"a{i}", "usuario": f"al{i:03}", "nombre": f"Alumna Número {i}", "rol": "alumno",
                  "grupo": f"g{i % 8}", "externo": f"sub-{i}"} for i in range(280)]
    personas += [{"id": "jefa", "usuario": "jefa", "nombre": "Jefa de estudios", "rol": "admin"},
                 {"id": "gestion", "usuario": "gestion", "nombre": "Gestión", "rol": "gestor", "categoria": "c1"}]
    plantillas = [{"id": f"t{i}", "nombre": f"Plantilla {i}", "detalle": "De prueba", "dueno": f"d{i % 8}", "ram": 2048,
                   "cpu": 2, "so": "linux", "uefi": ["si", "no", "no_se"][i % 3], "redes": ["internet"],
                   "compartida": [{"con": "grupo", "valor": f"g{i % 8}"}], "disco": disco(carpeta, f"t{i}.qcow2", tam)}
                  for i in range(discos)]
    redes = [{"id": "r1", "nombre": "Prácticas SMX1", "grupo": "g1", "dueno": "d1", "rango": "192.168.50.0/24"}]
    despliegues = [{"id": f"x{i}", "nombre": f"Clase {i}", "dueno": f"d{i}", "para": [{"con": "grupo", "valor": f"g{i}"}],
                    "escritorios": [{"nombre": "Equipo", "plantilla": f"t{i}", "ram": 2048, "cpu": 2, "red": "internet"}]}
                   for i in range(3)]
    return {"version": 1, "origen": "centro de prueba", "categorias": [{"id": "c1", "nombre": "Informática"}],
            "grupos": grupos, "personas": personas, "plantillas": plantillas, "redes": redes, "despliegues": despliegues}


def poner(carpeta, x):
    (carpeta / "mudanza.json").write_text(x if isinstance(x, str) else json.dumps(x), "utf-8")


class Portal:
    def __init__(self, cliente, url, datos, sesiones, proceso):
        self.c, self.url, self.datos, self.sesiones, self.proceso = cliente, url, datos, sesiones, proceso

    async def pide(self, metodo, ruta, datos=None, rol="admin", estado=200):
        h = {"Origin": self.url}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.c.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos) as r:
            d = await r.json() if r.content_type == "application/json" else await r.text()
            assert r.status == estado, (metodo, ruta, rol, r.status, d)
            return d

    async def ensayo(self, **pedido):
        return await self.pide("POST", "mudanza-centro/ensayo", pedido)

    async def traer(self, espera=True, **pedido):
        e = await self.ensayo(**pedido)
        await self.pide("POST", "mudanza-centro/traer", {**pedido, "huella": e["huella"]}, estado=202)
        return await self.esperar() if espera else e

    async def ver(self):
        return await self.pide("GET", "mudanza-centro")

    async def esperar(self, *estados, segundos=120):
        estados = estados or ("acabada",)
        fin = time.time() + segundos
        while True:
            v = await self.ver()
            if v["obra"]["estado"] in estados:
                return v
            assert v["obra"]["estado"] == "trayendo" and time.time() < fin, v["obra"]
            await asyncio.sleep(.1)

    def sql(self, consulta, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=8)) as db:
            r = db.execute(consulta, args).fetchall()
            db.commit()
            return r

    def uno(self, consulta, *args):
        return self.sql(consulta, *args)[0][0]

    def cuentas(self):
        return tuple(self.uno(f"SELECT COUNT(*) FROM {t}") for t in
                     ("personas", "categorias", "grupos", "plantillas", "redes", "despliegues", "escritorios", "mudanza_origen", "docencia", "compartido"))

    def discos(self):
        return sorted((self.datos / "discos-de-prueba").glob("*.qcow2"))


@asynccontextmanager
async def abierto(cliente, datos, sesiones):
    (datos / "discos-de-prueba").mkdir(exist_ok=True)
    p = await arrancar(datos)
    try:
        linea = (await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)).decode().strip()
        assert linea.startswith("Pupitre en http://127.0.0.1:"), (linea, await p.stderr.read())
        yield Portal(cliente, linea.removeprefix("Pupitre en "), datos, sesiones, p)
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


def preparar(a):
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/Lleno','{\"personas\":1}')")


async def hostiles(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        async with abierto(cliente, datos, sesiones) as p:
            carpeta = datos / "mudanza"
            for rol, estado in (("gestor", 403), ("docente", 403), ("alumno", 403), (None, 401)):
                for metodo, ruta in (("GET", "mudanza-centro"), ("GET", "mudanza-centro/informe"), ("POST", "mudanza-centro/ensayo"),
                                     ("POST", "mudanza-centro/traer"), ("POST", "mudanza-centro/seguir"),
                                     ("POST", "mudanza-centro/parar"), ("POST", "mudanza-centro/deshacer")):
                    await p.pide(metodo, ruta, {} if metodo == "POST" else None, rol, estado)
            v = await p.ver()
            assert v["archivo"] is False and v["obra"] is None and Path(v["carpeta"]) == carpeta, v
            await p.pide("POST", "mudanza-centro/ensayo", {}, estado=409)
            carpeta.mkdir()
            base = {"version": 1, "origen": "x"}
            for malo, dice in (("{", "mal escrito"), ("[" * 5000 + "]" * 5000, "niveles"),
                               (json.dumps({**base, "relleno": "x" * (17 << 20)}), "demasiado grande"),
                               (json.dumps({**base, "version": 2}), "versión 1"),
                               (json.dumps({**base, "personas": {}}), "personas"),
                               (json.dumps({"version": 1}), "origen")):
                poner(carpeta, malo)
                d = await p.pide("POST", "mudanza-centro/ensayo", {}, estado=409)
                assert dice in d["error"], (dice, d)
            fuera = datos / "fuera.json"
            fuera.write_text(json.dumps(base), "utf-8")
            (carpeta / "mudanza.json").unlink()
            (carpeta / "mudanza.json").symlink_to(fuera)
            await p.pide("POST", "mudanza-centro/ensayo", {}, estado=409)
            (carpeta / "mudanza.json").unlink()

            # Discos que no son lo que dicen y cosas mal escritas: cada una falla sola.
            bueno = disco(carpeta, "bueno.qcow2")
            subprocess.run([QEMU, "create", "-q", "-f", "qcow2", "-b", carpeta / "bueno.qcow2", "-F", "qcow2", carpeta / "capa.qcow2"], check=True)
            subprocess.run([QEMU, "create", "-q", "-f", "qcow2", carpeta / "enorme.qcow2", "500G"], check=True)
            (carpeta / "enlace.qcow2").symlink_to(carpeta / "bueno.qcow2")
            (carpeta / "texto.qcow2").write_bytes(b"no soy un disco" * 100)
            t = lambda i, d, **k: {"id": i, "nombre": i, "so": "linux", "uefi": "no", "dueno": "", "disco": d, **k}
            poner(carpeta, {**base, "personas": [
                {"id": "1", "usuario": "../x", "nombre": "Ruta", "rol": "alumno"},
                {"id": "2", "usuario": "bien", "nombre": "<img src=x onerror=alert(1)>", "rol": "alumno"},
                {"id": "2", "usuario": "repe", "nombre": "Repetida", "rol": "alumno"},
                {"id": "3", "usuario": "sinrol", "nombre": "Sin rol", "rol": "root"},
                {"id": "4", "usuario": "lleno1", "nombre": "Uno", "rol": "alumno", "grupo": "g"},
                {"id": "5", "usuario": "lleno2", "nombre": "Dos", "rol": "alumno", "grupo": "g"},
                {"id": "6", "usuario": "perdida", "nombre": "Perdida", "rol": "alumno", "grupo": "no-esta"},
                "no soy un objeto"],
                "grupos": [{"id": "g", "nombre": "Lleno"}],
                "plantillas": [t("capa", ficha(carpeta, "capa.qcow2")), t("enorme", ficha(carpeta, "enorme.qcow2")),
                               t("enlace", {**bueno, "archivo": "enlace.qcow2"}), t("ruta", {**bueno, "archivo": "../portal.db"}),
                               t("absoluta", {**bueno, "archivo": "/etc/passwd"}), t("texto", ficha(carpeta, "texto.qcow2")),
                               t("corta", {**bueno, "bytes": bueno["bytes"] + 1}), t("otra_suma", {**bueno, "sha256": "0" * 64}),
                               t("vale", bueno)]})
            antes = p.cuentas()
            e = await p.ensayo()
            assert p.cuentas() == antes and not p.discos()[1:], "el ensayo no toca nada"
            por = {(x["tipo"], x["nombre"].split(" (")[0]): x for x in e["lineas"]}
            for nombre in ("capa", "enorme", "enlace", "ruta", "absoluta", "texto", "corta"):
                assert por["plantilla", nombre]["que"] == "no", por["plantilla", nombre]
            assert "otro archivo" in por["plantilla", "capa"]["motivo"]
            assert "máximo" in por["plantilla", "enorme"]["motivo"]
            assert por["plantilla", "vale"]["que"] == "nuevo"
            assert [x["que"] for x in e["lineas"] if x["tipo"] == "persona"].count("no") == 6, e["lineas"]
            assert "máximo" in por["persona", "Dos"]["motivo"]

            antes_discos = len(p.discos())
            v = await p.traer()
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre IN('vale','otra_suma')") == 1, (v['obra'], v['lineas'])
            assert len(p.discos()) == antes_discos + 1, p.discos()
            assert p.uno("SELECT COUNT(*) FROM sobrantes") == 0, p.sql("SELECT * FROM sobrantes")
            x = next(x for x in v["lineas"] if x["nombre"] == "otra_suma")
            assert x["que"] == "no" and "SHA-256" in x["motivo"], x
    print("hostiles: bien")


async def entero(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        async with abierto(cliente, datos, sesiones) as p:
            carpeta = datos / "mudanza"
            x = centro(carpeta)
            x["personas"] += [{"id": "igual", "usuario": "Alumno", "nombre": "Alumno", "rol": "alumno"},
                              {"id": "otro", "usuario": "docente", "nombre": "Otra Docente", "rol": "docente", "categoria": "c1"},
                              {"id": "mismo", "usuario": "gestor", "nombre": "Gestor", "rol": "gestor", "categoria": "c1"}]
            poner(carpeta, x)
            antes = p.cuentas()
            e = await p.ensayo()
            assert p.cuentas() == antes, "el ensayo no toca nada"
            s = e["resumen"]
            assert s["conflicto"] == 3 and s["no"] == 0, (s, [l for l in e["lineas"] if l["que"] == "no"])
            assert s["nuevo"] == 1 + 8 + 300 + 20 + 1 + 3, s
            assert any("docente" in a for l in e["lineas"] if l["de"] == "jefa" for a in l["avisos"])
            assert any("UEFI" in a for l in e["lineas"] if l["de"] == "t2" for a in l["avisos"])
            await p.pide("POST", "mudanza-centro/traer", {"huella": "otra"}, estado=409)
            decisiones = {"otro": {"que": "otro"}, "mismo": {"que": "emparejar"}}
            await p.pide("POST", "mudanza-centro/traer", {"huella": e["huella"], "personas": decisiones}, estado=409)

            gestor = p.sql("SELECT * FROM personas WHERE usuario='gestor'")
            inicio = time.time()
            v = await p.traer(personas=decisiones, tope=0)
            print(f"centro entero en {time.time() - inicio:.1f} s")
            assert v["resumen"]["no"] == 0 and v["resumen"]["conflicto"] == 1, (v["resumen"], v["lineas"][:8])
            assert p.sql("SELECT * FROM personas WHERE usuario='gestor'") == gestor, "lo emparejado no se toca"
            assert p.uno("SELECT COUNT(*) FROM personas") == antes[0] + 301
            assert p.uno("SELECT COUNT(*) FROM personas WHERE rol='admin'") == 1
            assert p.uno("SELECT rol FROM personas WHERE usuario='jefa'") == "docente"
            assert p.uno("SELECT COUNT(*) FROM personas WHERE clave='sin$$'") == 301
            assert p.uno("SELECT COUNT(*) FROM identidades") == 0
            assert p.uno("SELECT COUNT(*) FROM docencia WHERE grupo LIKE 'SMX%'") == 16
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %' AND estado='lista'") == 20
            assert p.uno("SELECT COUNT(*) FROM despliegues") == 3 and p.uno("SELECT COUNT(*) FROM escritorios") == 0
            assert p.uno("SELECT COUNT(*) FROM redes WHERE nombre='Prácticas SMX1'") == 1
            assert p.uno("SELECT COUNT(*) FROM compartido WHERE tipo='plantilla' AND con='grupo'") == 20
            origen = sorted(hashlib.sha256((carpeta / f"t{i}.qcow2").read_bytes()).hexdigest() for i in range(20))
            aqui = sorted(hashlib.sha256((datos / "discos-de-prueba" / v_).read_bytes()).hexdigest()
                          for v_, in p.sql("SELECT volumen FROM plantillas WHERE nombre LIKE 'Plantilla %'"))
            assert origen == aqui
            assert p.uno("SELECT COUNT(*) FROM registro WHERE que LIKE 'Mudanza:%'") > 300
            informe = await p.pide("GET", "mudanza-centro/informe")
            assert "profe0" in informe and "@centro.test" not in informe

            # Repetirla no duplica nada.
            antes2, discos = p.cuentas(), p.discos()
            for _ in range(2):
                v = await p.traer(personas=decisiones)
                assert v["resumen"]["nuevo"] == 0 and v["resumen"]["emparejado"] == 0, v["resumen"]
                assert p.cuentas() == antes2 and p.discos() == discos

            # Deshacer: lo que ya se ha usado se queda.
            usada = p.uno("SELECT id FROM personas WHERE usuario='al000'")
            p.sql("INSERT INTO accesos(persona,usuario,nombre,rol,grupo,categoria,desde) VALUES(?,'al000','x','alumno','SMX0','informatica',0)", usada)
            await p.pide("POST", "mudanza-centro/deshacer", {}, estado=400)
            d = await p.pide("POST", "mudanza-centro/deshacer", {"confirma": True})
            assert any(q["nombre"] == "al000" and "entrado" in q["motivo"] for q in d["quedan"]), d["quedan"][:5]
            assert p.uno("SELECT COUNT(*) FROM despliegues") == 0 and p.uno("SELECT COUNT(*) FROM redes WHERE nombre='Prácticas SMX1'") == 0
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 0
            fin = time.time() + 60
            while p.uno("SELECT COUNT(*) FROM personas") != antes[0] + 1:
                assert time.time() < fin, p.sql("SELECT usuario FROM personas WHERE clave='sin$$' LIMIT 20")
                await asyncio.sleep(.5)
            d = await p.pide("POST", "mudanza-centro/deshacer", {"confirma": True})
            assert p.uno("SELECT COUNT(*) FROM grupos WHERE nombre LIKE 'SMX%'") == 1, (d, p.sql("SELECT * FROM grupos"))
            assert p.uno("SELECT COUNT(*) FROM personas WHERE usuario IN('alumno','docente','gestor')") == 3
    print("entero: bien")


async def parte_y_enlace(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        async with abierto(cliente, datos, sesiones) as p:
            p.sql("INSERT INTO proveedores(id,tipo,nombre,activo,ajustes,creado) VALUES('centro','oidc','Centro',1,'{}',0)")
            carpeta = datos / "mudanza"
            poner(carpeta, centro(carpeta, 8))
            v = await p.traer(solo={"grupos": ["g2"]}, proveedor="centro")
            assert v["resumen"]["no"] == 0, v["lineas"][:5]
            assert p.uno("SELECT COUNT(*) FROM personas WHERE usuario LIKE 'al0%' OR usuario LIKE 'al1%' OR usuario LIKE 'al2%'") >= 35
            assert p.uno("SELECT COUNT(*) FROM personas WHERE grupo<>'' AND grupo LIKE 'SMX%' AND grupo<>'SMX2'") == 0
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 1
            assert p.uno("SELECT COUNT(*) FROM identidades WHERE proveedor='centro'") == 35
            assert p.uno("SELECT COUNT(*) FROM personas WHERE clave='externa$$' AND usuario LIKE 'al___'") == 35
            v = await p.traer(solo={"docentes": ["d0"]})
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 2, v["lineas"][:8]
    print("por partes y con acceso del centro: bien")


async def caida(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        carpeta = datos / "mudanza"
        async with abierto(cliente, datos, sesiones) as p:
            # Unos 3 MB cada uno y a 2 MB/s: da tiempo a pillarlo a medias.
            x = centro(carpeta, 4, 3 << 20)
            x["personas"] = x["personas"][:18]
            x["redes"] = []
            poner(carpeta, x)
            antes_discos = len(p.discos())
            await p.traer(espera=False, tope=2)
            await p.pide("POST", "mudanza-centro/deshacer", {"confirma": True}, estado=409)
            fin = time.time() + 30
            while len(p.discos()) < antes_discos + 1:
                assert time.time() < fin
                await asyncio.sleep(.1)
            await asyncio.sleep(.4)
            p.proceso.kill()
            await p.proceso.wait()
        os.environ["VDI_PRUEBA_PRISA"] = "1"  # la limpieza, cada segundo y no cada minuto
        async with abierto(cliente, datos, sesiones) as p:
            v = await p.ver()
            assert v["obra"]["estado"] == "interrumpida", v["obra"]
            await p.pide("POST", "mudanza-centro/seguir", {}, estado=202)
            await asyncio.sleep(.3)
            await p.pide("POST", "mudanza-centro/parar", {"accion": "pausar"})
            v = await p.esperar("pausada", "acabada")
            assert v["obra"]["estado"] == "pausada", v["obra"]
            await p.pide("POST", "mudanza-centro/seguir", {}, estado=202)
            v = await p.esperar()
            assert v["resumen"]["no"] == 0 and v["obra"]["hecho"] == v["obra"]["total"], (v["obra"], v["lineas"][:5])
            assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 4
            assert len(p.discos()) == antes_discos + 4, p.discos()
            # El disco a medias de la caída está en la cola de borrado y la limpieza se lo lleva: no se queda para siempre.
            assert p.uno("SELECT COUNT(*) FROM sobrantes WHERE volumen IN(SELECT volumen FROM plantillas)") == 0
            fin = time.time() + 30
            while p.uno("SELECT COUNT(*) FROM sobrantes") or list((datos / "discos-de-prueba").glob(".*a-medias")):
                assert time.time() < fin, (p.sql("SELECT * FROM sobrantes"), list((datos / "discos-de-prueba").iterdir()))
                await asyncio.sleep(.5)
            assert p.uno("SELECT COUNT(*) FROM personas WHERE usuario LIKE 'profe%'") == 18
    os.environ.pop("VDI_PRUEBA_PRISA")
    print("caída, pausa y seguir: bien")


async def sin_sitio(cliente):
    async with portales(preparar) as (a, _, datos, sesiones):
        async with abierto(cliente, datos, sesiones) as p:
            carpeta = datos / "mudanza"
            x = centro(carpeta, 3)
            x["personas"] = x["personas"][:18]
            x["redes"], x["despliegues"] = [], []
            poner(carpeta, x)
            LLENO.touch()
            try:
                e = await p.ensayo()
                assert [l["que"] for l in e["lineas"] if l["tipo"] == "plantilla"] == ["no"] * 3, e["lineas"][:5]
                assert "sitio" in next(l for l in e["lineas"] if l["tipo"] == "plantilla")["motivo"]
            finally:
                LLENO.unlink()
            # Lo ensayado con sitio puede quedarse sin él antes de copiar.
            e = await p.ensayo()
            LLENO.touch()
            try:
                await p.pide("POST", "mudanza-centro/traer", {"huella": e["huella"]}, estado=202)
                v = await p.esperar()
            finally:
                LLENO.unlink()
            assert v["resumen"]["no"] == 3 and p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 0, v["resumen"]
            v = await p.traer()
            assert v["resumen"]["nuevo"] == 3 and v["resumen"]["ya"] > 18, v["resumen"]
    print("falta de sitio: bien")


async def sacar(datos, destino, origen="portal de prueba"):
    env = {"PATH": os.environ["PATH"], "VDI_DATOS": str(datos)}
    p = await asyncio.create_subprocess_exec(sys.argv[1], "centro", "sacar", str(destino), origen, env=env,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    sale, error = await p.communicate()
    return p.returncode, sale.decode() + error.decode()


async def ida_y_vuelta(cliente):
    """Lo que saca «pupitre centro sacar» de un portal se trae entero en otro, con la plantilla sin capas."""
    with tempfile.TemporaryDirectory() as t:
        carpeta = Path(t) / "sacado"
        async with portales(preparar) as (a, _, datos, sesiones):
            async with abierto(cliente, datos, sesiones) as p:
                (datos / "mudanza").mkdir()
                x = centro(datos / "mudanza", 2)
                x["grupos"] = x["grupos"][:2]
                x["personas"] = [y for y in x["personas"] if y["id"] in ("d0", "d1", "d8", "d9", "a0", "a1", "a8", "a9")]
                x["despliegues"] = x["despliegues"][:2]
                poner(datos / "mudanza", x)
                await p.traer(proveedor="", tope=0)
                # La primera plantilla pasa a colgar de una base, como las que se guardan desde un escritorio.
                volumen = p.uno("SELECT volumen FROM plantillas WHERE nombre='Plantilla 0'")
                d = datos / "discos-de-prueba"
                (d / volumen).rename(d / "vdi-base-de-prueba.qcow2")
                subprocess.run([QEMU, "create", "-q", "-f", "qcow2", "-b", "vdi-base-de-prueba.qcow2", "-F", "qcow2", volumen], check=True, cwd=d)
                p.sql("UPDATE personas SET activa=0 WHERE usuario='al001'")
                gente = p.sql("SELECT usuario,rol,grupo,correo FROM personas WHERE activa=1 AND usuario NOT IN('admin') ORDER BY usuario")
                antes = sorted(f.read_bytes() for f in d.iterdir())
            fallo, dice = await sacar(datos, carpeta)
            assert fallo == 0 and "desactivadas" in dice, dice
            assert sorted(f.read_bytes() for f in (datos / "discos-de-prueba").iterdir()) == antes, "de aquí solo se lee"
            fallo, dice = await sacar(datos, carpeta)
            assert fallo and "no está vacía" in dice, dice
        m = json.loads((carpeta / "mudanza.json").read_text("utf-8"))
        assert sorted(f.name for f in carpeta.iterdir()) == sorted(["mudanza.json", *(t["disco"]["archivo"] for t in m["plantillas"])])
        texto = json.dumps(m)
        assert "al001" not in texto and "externa$$" not in texto and "sin$$" not in texto
        for t_ in m["plantillas"]:
            info = json.loads(subprocess.check_output([QEMU, "info", "--output=json", carpeta / t_["disco"]["archivo"]]))
            assert "backing-filename" not in info, info
        async with portales(preparar) as (a, _, datos, sesiones):
            async with abierto(cliente, datos, sesiones) as p:
                shutil.copytree(carpeta, datos / "mudanza")
                v = await p.traer(personas={y["id"]: {"que": "emparejar"} for y in m["personas"] if y["usuario"] in ("admin", "gestor", "docente", "alumno")}, tope=0)
                assert v["resumen"]["no"] == 0 and v["resumen"]["conflicto"] == 0, (v["resumen"], v["lineas"][:8])
                aqui = p.sql("SELECT usuario,rol,grupo,correo FROM personas WHERE activa=1 AND usuario NOT IN('admin') ORDER BY usuario")
                assert [y for y in aqui] == gente, (aqui, gente)
                assert p.uno("SELECT COUNT(*) FROM plantillas WHERE nombre LIKE 'Plantilla %'") == 2
                assert p.uno("SELECT COUNT(*) FROM despliegues") == 2 and p.uno("SELECT COUNT(*) FROM redes WHERE nombre='Prácticas SMX1'") == 1
                assert p.uno("SELECT COUNT(*) FROM compartido WHERE tipo='plantilla' AND con='grupo'") == 2
                assert p.uno("SELECT COUNT(*) FROM docencia WHERE grupo LIKE 'SMX%'") == 4
    print("sacar y traer: bien")


async def main():
    assert QEMU, "hace falta qemu-img"
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        for prueba in (hostiles, entero, parte_y_enlace, caida, sin_sitio, ida_y_vuelta):
            await prueba(cliente)


asyncio.run(main())
