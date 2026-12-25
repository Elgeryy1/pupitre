"""Retos de seguridad, que Python no tiene: la red cerrada por todos los caminos, el código de cada persona, quién ve qué,
el marcador sin nombres y los dos ejemplos ejecutados de verdad en una carpeta."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time

import aiohttp
from aula_solo import sesiones_de
from practicas_solo import Casa, base as base_de_clase, poner
from solo_base import de_la_entrada, portales, rust

FUENTES = Path(__file__).resolve().parents[1] / "src/bin/pupitre/solo/retos"
CODIGO = re.compile(r"PUPITRE(-[ABCDEFGHJKMNPQRSTVWXYZ2-9]{4}){4}")
# En d1: alumno (4), ajena (5), libre (6), codo (7), suelto (8) y examinada (10).
QUIENES = {"alumno": 4, "ajena": 5, "libre": 6, "codo": 7, "suelto": 8, "examinada": 10}


class Puesta(Casa):
    """Apunta el código que le llega. El guion se ejecuta de verdad."""
    codigo = None

    def guest_exec(self, path, arg, capture_output, input_data=None):
        if input_data and len(arg) == 4:
            self.codigo = next((a for a in de_la_entrada(arg, input_data)[1] if CODIGO.fullmatch(a)), self.codigo)
        return super().guest_exec(path, arg, capture_output, input_data)


def ejemplos():
    """Sin portal: los dos guiones, ejecutados en una carpeta de usar y tirar."""
    mio = "PUPITRE-AAAA-BBBB-CCCC-DDDD"
    with tempfile.TemporaryDirectory() as t:
        entorno = {**os.environ, "RETO_RAIZ": t}
        for guion in ("registro.sh", "permisos.sh"):
            subprocess.run(["/bin/sh", "-c", (FUENTES / guion).read_text("utf-8"), "sh", mio], env=entorno, check=True)
        lineas = (Path(t) / "var/log/reto/acceso.log").read_text().splitlines()
        suya = [n for n, x in enumerate(lineas) if mio in x]
        assert len(suya) == 1 and "Accepted" in lineas[suya[0]] and "from 203.0.113." in lineas[suya[0]], suya
        direccion = lineas[suya[0]].split(" from ")[1].split()[0]
        assert sum("Failed" in x and direccion + " " in x for x in lineas[:suya[0]]) >= 10
        assert len({x.split("[sesion ")[1] for x in lineas if "[sesion " in x}) > 150

        revisar = Path(t) / "usr/local/bin/revisar-reto"
        def pasa():
            r = subprocess.run([str(revisar)], capture_output=True, text=True)
            return r.returncode, r.stdout
        s, texto = pasa()
        assert s == 1 and "Quedan 7 " in texto and mio not in texto, (s, texto)
        b, conf = Path(t) / "srv/reto", Path(t) / "etc/reto/servicio.conf"
        (b / "datos").chmod(0o750)
        (b / "datos/notas.csv").chmod(0o640)
        (b / "copia.sh").chmod(0o700)
        conf.chmod(0o640)
        conf.write_text("escucha = 127.0.0.1\nclave = una clave bastante larga\ndepurar = no\n")
        s, texto = pasa()
        assert s == 1 and "Quedan 1 " in texto, (s, texto)          # con espacios no es una clave
        conf.write_text("escucha = 127.0.0.1\nclave = unaclavebastantelarga\ndepurar = no\n")
        s, texto = pasa()
        assert s == 0 and mio in texto, (s, texto)


async def principal(cliente):
    extra = {}

    def antes(a):
        base_de_clase(a)
        a.crear_persona("vecino", "Vecino", "", "docente", categoria="otra", cifrada="externa$$")
        a.hacer("UPDATE escritorios SET despliegue=NULL WHERE despliegue='d1'")
        for rol, persona in QUIENES.items():
            poner(a, "r" + rol, persona, so="debian13xfce", estado="apagado")
        a.hacer("UPDATE personas SET rol='alumno',nombre='Nombre '||usuario WHERE id IN(4,5,6,7,8,10)")
        # Un escritorio de otra persona, fuera del reto.
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('fuera','FUERA',3,3,'base','fuera','vdi-fuera',1024,1,'aislada','apagado',0)")
        sesiones_de(a, extra)
        extra["vecino"] = a.abrir_sesion(11)
        ficha = "pup_prueba_retos"
        for rol, persona, llave in (("alumno", 4, ficha + "_alumno"), ("admin", 1, ficha + "_admin")):
            a.hacer("INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,permiso) VALUES(?,'r',?,?,1,?,'todo')",
                    hashlib.sha256(("api:" + llave).encode()).hexdigest(), llave[-4:], persona, time.time() + 9999)

    async with portales(antes) as (a, _, datos, sesiones):
        sesiones.update(extra)
        proceso, url = None, None

        async def arranca():
            nonlocal proceso, url
            proceso = rust(datos)
            url = await proceso.__aenter__()

        async def para():
            await proceso.__aexit__(None, None, None)

        def sql(orden, *args):
            with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                return db.execute(orden, args).fetchall()

        async def cambia(*ordenes):
            """El portal se queda con la base: para tocarla por debajo se para y se vuelve a arrancar."""
            await para()
            res = [sql(*o) for o in ordenes]
            await arranca()
            return res[-1]

        async def pide(rol, metodo, ruta, d=None, estado=None, llave=None):
            h = {"Authorization": "Bearer " + llave} if llave else {"Origin": url, **({"Cookie": "vdi_sesion=" + sesiones[rol]} if rol else {})}
            if metodo == "POST" and d is None:
                d = {}
            async with cliente.request(metodo, url + "/api/" + ruta, headers=h, json=d) as r:
                s, x = r.status, await r.json()
            assert s < 500 and (estado is None or s == estado), (rol, metodo, ruta, d, s, x)
            return x

        await arranca()
        try:
            # Apagados de fábrica; los activa administración diciendo que hay permiso
            assert (await pide("alumno", "GET", "retos/ajustes", estado=200)) == {"activo": False}
            assert "permiso del centro" in (await pide("admin", "GET", "retos/ajustes"))["permiso"]
            await pide("docente", "POST", "retos/ejemplos", estado=409)
            await pide("docente", "POST", "retos", {"titulo": "x"}, estado=409)
            for rol in ("alumno", "docente", "gestor"):
                await pide(rol, "POST", "retos/ajustes/activar", dict(activo=True, permiso=True), estado=403)
            await pide(None, "POST", "retos/ajustes/activar", dict(activo=True, permiso=True), estado=403, llave="pup_prueba_retos_admin")
            await pide("admin", "POST", "retos/ajustes/activar", dict(activo=True), estado=400)
            await pide("admin", "POST", "retos/ajustes/activar", dict(activo=True, permiso=True), estado=200)

            # Los crea el profesorado
            await pide("alumno", "GET", "retos", estado=403)
            await pide(None, "GET", "retos", estado=401)
            assert (await pide("docente", "POST", "retos/ejemplos", estado=200))["hechos"] == 2
            assert (await pide("docente", "POST", "retos/ejemplos", estado=200))["hechos"] == 0
            definicion = dict(titulo="El archivo", enunciado="Busca el archivo.", tipo="sistemas", puntos=100, pistas=[dict(texto="Está en tu carpeta", coste=30)],
                              preparar="printf '%s' \"$1\" >/dev/null", solucion="SOLUCIONSECRETA")
            for mal in (dict(titulo=""), dict(enunciado=""), dict(tipo="ataque"), dict(puntos=0), dict(pistas=[{}] * 6), dict(plantilla="no-hay")):
                await pide("docente", "POST", "retos", {**definicion, **mal}, estado=400)
            reto = (await pide("docente", "POST", "retos", definicion, estado=201))["id"]
            assert (await pide("docente", "GET", "retos/" + reto))["solucion"] == "SOLUCIONSECRETA"
            await pide("vecino", "GET", "retos/" + reto, estado=404)

            # Solo se abre con la red cerrada, y dice qué escritorio falla
            abrir = lambda estado, **d: pide("docente", "POST", f"retos/{reto}/abrir", dict(despliegue="d1", pieza="z1", **d), estado=estado)
            await pide("alumno", "POST", f"retos/{reto}/abrir", dict(despliegue="d1"), estado=403)
            await pide("docente", "POST", f"retos/{reto}/abrir", dict(despliegue="d2"), estado=404)
            await cambia(("UPDATE escritorios SET red='internet' WHERE id='ralumno'",))
            x = await abrir(409)
            assert "RALUMNO" in x["error"] and "internet" in x["error"], x
            await cambia(("UPDATE escritorios SET red='aislada' WHERE id='ralumno'",),
                         ("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(700,'Puente','grupo',3,'general','A','10.7.0.0/24',1,0,1,1)",),
                         ("INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES('ralumno',700,0,10,'52:54:00:00:07:01'),('fuera',700,0,11,'52:54:00:00:07:02')",))
            x = await abrir(409)
            assert "Puente" in x["error"] and "FUERA" in x["error"], x
            await cambia(("UPDATE tarjetas SET escritorio='rlibre' WHERE escritorio='fuera'",))
            x = await abrir(409)
            assert "dos personas" in x["error"], x
            await cambia(("DELETE FROM tarjetas WHERE escritorio='rlibre'",), ("UPDATE escritorios SET estado='listo' WHERE id='rsuelto'",))
            x = await abrir(409)
            assert "RSUELTO" in x["error"], x
            await cambia(("UPDATE escritorios SET estado='apagado' WHERE id='rsuelto'",))
            partida = (await abrir(201, marcador=True))["id"]
            await abrir(409)
            await pide("admin", "POST", "retos/ajustes/activar", dict(activo=False), estado=409)
            await pide("docente", "DELETE", "retos/" + reto, estado=409)

            # Abierto, la red no se cambia por ningún camino de la API
            antes_red = await cambia(("SELECT escritorio,red,orden,numero,mac FROM tarjetas ORDER BY 1,2",))
            caminos = [("POST", "equipos/ralumno", dict(red="internet")), ("POST", "equipos/rlibre", dict(red="internet")),
                       ("POST", "recursos/escritorio/ralumno/redes", dict(redes=[0])), ("POST", "recursos/escritorio/ralumno/redes", dict(redes=[])),
                       ("POST", "recursos/escritorio/ralumno/redes", dict(redes=["personal"])),
                       ("POST", "redes/700/conectar", dict(escritorios=["fuera"])), ("POST", "redes/700/conectar", dict(escritorios=["ralumno"], quitar=True)),
                       ("POST", "redes/700", dict(nombre="Otra", rango="10.8.0.0/24")), ("DELETE", "redes/700", None),
                       ("POST", "redes-personales", dict(grupo="general/A"))]
            for metodo, ruta, d in caminos:
                x = await pide("admin", metodo, ruta, d)
                assert x.get("error"), (ruta, d, x)
                assert "reto" in x["error"], (ruta, d, x)
            assert await cambia(("SELECT escritorio,red,orden,numero,mac FROM tarjetas ORDER BY 1,2",)) == antes_red
            assert await cambia(("SELECT DISTINCT red FROM escritorios WHERE id LIKE 'r%'",)) == [("aislada",)]
            # Y tampoco por debajo de la API
            await para()
            for orden in ("UPDATE escritorios SET red='internet' WHERE id='ralumno'", "UPDATE escritorios SET dueno=3 WHERE id='ralumno'",
                          "INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES('fuera',700,0,11,'x')",
                          "INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES('rlibre',701,0,12,'x')",
                          "UPDATE tarjetas SET mac='y' WHERE red=700", "DELETE FROM tarjetas WHERE red=700",
                          "UPDATE redes SET rango='10.9.0.0/24' WHERE id=700", "DELETE FROM redes WHERE id=700"):
                try:
                    sql(orden)
                except sqlite3.IntegrityError as e:
                    assert "reto:" in str(e), (orden, e)
                else:
                    raise AssertionError(orden)
            await arranca()

            # Sin normas no se arranca ni se ve el enunciado
            mios = lambda rol="alumno": pide(rol, "GET", "retos/mios", estado=200)
            x = (await mios())["retos"][0]
            assert "enunciado" not in x and x["texto_normas"] and x["pistas"] == [{"coste": 30}], x
            assert "normas" in (await pide("alumno", "POST", "escritorios/ralumno/encender", estado=409))["error"]
            ruta = "retos/partidas/" + partida
            await pide("alumno", "POST", ruta + "/entregar", dict(codigo="x"), estado=409)
            await pide("alumno", "POST", ruta + "/pista", estado=409)
            await pide("docente", "POST", ruta + "/normas", estado=404)
            await pide(None, "POST", ruta + "/normas", estado=401, llave="pup_prueba_retos_alumno")
            for rol in QUIENES:
                await pide(rol, "POST", ruta + "/normas", estado=200)
            assert (await cambia(("SELECT COUNT(*) FROM reto_jugadores WHERE normas IS NOT NULL",))) == [(6,)]
            await pide("alumno", "POST", "escritorios/ralumno/encender", estado=200)

            # El código de cada persona aparece en su máquina, y sigue ahí tras reiniciar el portal
            await para()
            maquinas = {}
            (datos / "agentes").mkdir(exist_ok=True)
            for rol in QUIENES:
                maquinas[rol] = Puesta(datos.parent / ("casa-" + rol))
                (datos / "agentes" / ("r" + rol)).unlink(missing_ok=True)
                maquinas[rol].atender(datos / "agentes" / ("r" + rol))
            sql("UPDATE escritorios SET estado='listo' WHERE id LIKE 'r%'")
            await arranca()
            limite = time.monotonic() + 60
            while True:
                gente = (await pide("docente", "GET", ruta, estado=200))["personas"]
                if len(gente) == 6 and all(p["preparado"] for p in gente):
                    break
                assert time.monotonic() < limite, gente
                await asyncio.sleep(1)
            codigos = {rol: m.codigo for rol, m in maquinas.items()}
            assert all(codigos.values()) and len(set(codigos.values())) == 6, codigos

            # El alumnado no ve el secreto, los códigos, la solución ni a nadie
            secreto = (await cambia(("SELECT valor FROM reto_ajustes WHERE clave='secreto'",)))[0][0]
            for rol in QUIENES:
                crudo = json.dumps(await mios(rol), ensure_ascii=False)
                assert secreto not in crudo and "SOLUCIONSECRETA" not in crudo and "preparar" not in crudo and not CODIGO.search(crudo), crudo
                assert not [o for o in QUIENES if o != rol and "Nombre " + o in crudo], crudo
                for r in (ruta, "retos/partidas", "retos/" + reto):
                    await pide(rol, "GET", r, estado=403)
            docente = json.dumps(await pide("docente", "GET", ruta))
            assert secreto not in docente and not CODIGO.search(docente)
            await pide("vecino", "GET", ruta, estado=404)

            # Entregar: lo mismo para un código cualquiera que para el de otra persona
            entrega = lambda rol, codigo, estado=200: pide(rol, "POST", ruta + "/entregar", dict(codigo=codigo), estado=estado)
            assert await entrega("alumno", "PUPITRE-0000") == {"acertado": False, "quedan": 9}
            assert await entrega("alumno", codigos["libre"]) == {"acertado": False, "quedan": 8}
            await pide(None, "POST", ruta + "/entregar", dict(codigo=codigos["alumno"]), estado=401, llave="pup_prueba_retos_alumno")
            await pide("alumno", "POST", ruta + "/pista", estado=200)
            await pide("alumno", "POST", ruta + "/pista", estado=409)
            assert (await mios())["retos"][0]["pistas"][0]["texto"] == "Está en tu carpeta"
            assert await entrega("alumno", " " + codigos["alumno"].lower()) == {"acertado": True, "quedan": 7}
            await entrega("alumno", codigos["alumno"], 409)
            x = (await mios())["retos"][0]
            assert x["resuelto"] and x["obtenidos"] == 70, x
            gente = {p["usuario"]: p for p in (await pide("docente", "GET", ruta))["personas"]}
            suyo = next(p for p in gente.values() if p["persona"] == 4)
            assert [z["de"] for z in suyo["ajenos"]] == ["Nombre libre"] and suyo["puntos"] == 70 and suyo["intentos"] == 3, suyo
            for n in range(10):
                assert (await entrega("examinada", "no"))["quedan"] == 9 - n
            await entrega("examinada", codigos["examinada"], 429)

            # La clase: sin nombres, y no se mueve hasta que cambian tres
            assert x["clase"] == {"de": 6, "menos_de": 3}, x
            await entrega("libre", codigos["libre"])
            assert (await mios("suelto"))["retos"][0]["clase"] == {"de": 6, "menos_de": 3}
            await entrega("ajena", codigos["ajena"])
            assert (await mios("suelto"))["retos"][0]["clase"] == {"de": 6, "hechos": 3}
            await entrega("codo", codigos["codo"])
            assert (await mios("suelto"))["retos"][0]["clase"] == {"de": 6, "hechos": 3}

            # Marcador: solo apodos, de quien quiera
            apodo = lambda rol, a, estado=200: pide(rol, "POST", ruta + "/apodo", dict(apodo=a), estado=estado)
            assert (await mios())["retos"][0]["tabla"] == []
            for malo in ("Nombre libre", "el-LIBRE", "Álumno"):
                await apodo("alumno", malo, 400)
            await apodo("alumno", "Zorro azul")
            await apodo("suelto", "zorroazul", 409)
            await apodo("suelto", "Faro")
            tabla = (await mios("suelto"))["retos"][0]["tabla"]
            assert tabla == [dict(apodo="Zorro azul", puntos=70, tuyo=False), dict(apodo="Faro", puntos=0, tuyo=True)], tabla
            await pide("alumno", "POST", ruta + "/marcador", dict(marcador=False), estado=403)
            await pide("docente", "POST", ruta + "/marcador", dict(quitar=4), estado=200)
            assert [f["apodo"] for f in (await mios())["retos"][0]["tabla"]] == ["Faro"]
            await pide("docente", "POST", ruta + "/marcador", dict(marcador=False), estado=200)
            assert "tabla" not in (await mios())["retos"][0]
            await apodo("alumno", "Otro", 409)

            # En examen manda el examen
            await cambia(("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)",),
                         ("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','fuera',8,'S',?,'dentro')", time.time() + 9999))
            x = await mios("suelto")
            assert x["examen"] is True and x["retos"] == [], x
            await entrega("suelto", codigos["suelto"], 409)
            await cambia(("DELETE FROM examen_puestos WHERE examen='q'",), ("DELETE FROM examenes WHERE id='q'",))

            # Parar: se apagan las máquinas, se cierra y la red se puede volver a tocar
            await pide("alumno", "POST", ruta + "/parar", estado=403)
            x = await pide("docente", "POST", ruta + "/parar", estado=200)
            assert x["apagadas"] == 6, x
            await pide("docente", "POST", ruta + "/parar", estado=409)
            await entrega("suelto", codigos["suelto"], 409)
            assert (await mios("suelto"))["retos"][0]["abierto"] is False
            await pide("admin", "POST", "redes/700/conectar", dict(escritorios=["ralumno"], quitar=True), estado=200)
            await pide("alumno", "DELETE", ruta, estado=403)
            await pide("docente", "DELETE", ruta, estado=200)
            assert (await cambia(("SELECT (SELECT COUNT(*) FROM reto_jugadores)+(SELECT COUNT(*) FROM reto_maquinas)+(SELECT COUNT(*) FROM reto_redes)+(SELECT COUNT(*) FROM reto_ajenos)",))) == [(0,)]
            await pide("docente", "DELETE", "retos/" + reto, estado=200)
            await pide("admin", "POST", "retos/ajustes/activar", dict(activo=False), estado=200)
        finally:
            await para()


async def main():
    ejemplos()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await principal(cliente)
    print("Retos: bien")


asyncio.run(main())
