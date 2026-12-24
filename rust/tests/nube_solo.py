"""Nube de clase: máquinas pedidas con un archivo. Solo existe en Rust: no hay con qué compararla."""
import asyncio
from contextlib import closing
import hashlib
import json
import sqlite3
import time

import aiohttp
from solo_base import Falso, portales, rust

ADMIN, GESTOR, DOCENTE, ALUMNO = 1, 2, 3, 4
CLAVES = {p: f"pup_nube_{p}" for p in ("lectura", "asistente", "todo")}


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("UPDATE personas SET grupo='B' WHERE id=2")
    for i, nombre, dueno in (("base", "Ubuntu  Prácticas", DOCENTE), ("otra", "Debian", DOCENTE), ("ajena", "Solo del gestor", GESTOR)):
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES(?,?,?,'lista',0,?)", i, nombre, "vdi-" + i, dueno)
    a.hacer("INSERT INTO compartido VALUES('plantilla','base','grupo','general/A')")
    a.hacer("INSERT INTO compartido VALUES('plantilla','otra','grupo','general/A')")
    # Uno hecho a mano: la nube no lo toca nunca.
    a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
               VALUES('amano','web',4,4,'base','amano','vdi-amano',1024,1,'aislada','apagado',0)""")
    for permiso, clave in CLAVES.items():
        huella = hashlib.sha256(f"api:{clave}".encode()).hexdigest()
        a.hacer("INSERT INTO claves_api(huella,nombre,final,permiso,persona,creado,caduca) VALUES(?,?,?,?,?,?,?)",
                huella, permiso, clave[-4:], permiso, DOCENTE, time.time(), time.time() + 86400)


def motor():
    m = Falso()
    for i in ("base", "otra", "ajena", "amano"):
        m.nuevo("vdi-" + i)
    return m


def maquina(nombre="web", plantilla="ubuntu prácticas", **mas):
    return f"maquina {nombre}\n  plantilla: {plantilla}\n" + "".join(f"  {k}: {v}\n" for k, v in mas.items())


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(preparar, motor()) as (_, _, datos, sesiones):
            async def pide(rol, metodo, ruta, cuerpo=None, cod=200, llave=None):
                h = {"Origin": base}
                if llave:
                    h = {"Authorization": "Bearer " + CLAVES[llave]}
                elif rol:
                    h["Cookie"] = "vdi_sesion=" + sesiones[rol]
                async with cliente.request(metodo, base + "/api/" + ruta, headers=h, json=cuerpo) as r:
                    res = await r.json()
                    assert r.status == cod, (r.status, cod, ruta, cuerpo, res)
                    return res

            async def ver(rol="alumno"):
                return await pide(rol, "GET", "nube")

            async def plan(texto, archivo=None, rol="alumno", cod=200):
                return await pide(rol, "POST", "nube/plan", {"archivo": archivo, "texto": texto}, cod)

            def que(p):
                return [(x["que"], x["nombre"], x["motivo"] is None) for x in p["acciones"]]

            async def aplica(texto, archivo=None, rol="alumno", confirmo=False, huella=None, cod=200, espera=True, llave=None):
                if huella is None:
                    huella = (await pide(rol, "POST", "nube/plan", {"archivo": archivo, "texto": texto}, llave=llave))["huella"]
                if espera:
                    await asyncio.sleep(5.1)          # el ritmo máximo
                cuerpo = {"archivo": archivo, "nombre": "Mi nube", "texto": texto, "huella": huella, "confirmo": confirmo}
                return await pide(rol, "POST", "nube/aplicar", cuerpo, cod, llave=llave)

            async def equipos(rol="alumno"):
                return {e["id"]: e for e in (await pide(rol, "GET", "estado"))["escritorios"]}

            async def esperar(i, estado):
                for _ in range(400):
                    if (await equipos("admin")).get(i, {}).get("estado") == estado:
                        return
                    await asyncio.sleep(.02)
                raise AssertionError((i, estado, (await equipos("admin")).get(i)))

            proceso, base = None, None

            async def arranca():
                nonlocal proceso, base
                proceso = rust(datos)
                base = await proceso.__aenter__()

            async def cambia(*ordenes):
                await proceso.__aexit__(None, None, None)
                with closing(sqlite3.connect(datos / "portal.db")) as db, db:
                    res = [db.execute(sql, args).fetchall() for sql, *args in ordenes]
                await arranca()
                return res[-1]

            await arranca()
            try:
                await recorrido(pide, ver, plan, que, aplica, equipos, esperar, cambia)
            finally:
                await proceso.__aexit__(None, None, None)

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            lineas = [q for q, in db.execute("SELECT que FROM registro")]
            for trozo in ("Crea «web» para alumno", "Elimina «web» de alumno", "Edita «web» de alumno", "Aplica un archivo de la nube de clase",
                          "Cambia las plantillas de la nube de clase del grupo general/A: 2"):
                assert any(trozo in q for q in lineas), (trozo, lineas)
    print("Nube de clase: todo bien.")


async def recorrido(pide, ver, plan, que, aplica, equipos, esperar, cambia):
    # Apagada de fábrica para el alumnado, aunque tenga la plantilla compartida
    await pide(None, "GET", "nube", cod=401)
    r = await ver()
    assert r["puede"] is False and r["plantillas"] == [] and "grupos" not in r, r
    for ruta, cuerpo in (("plan", {"texto": maquina()}), ("guardar", {"nombre": "a", "texto": ""}),
                         ("aplicar", {"nombre": "a", "texto": maquina(), "huella": "x"})):
        await pide("alumno", "POST", "nube/" + ruta, cuerpo, 403)
    assert (await ver("docente"))["puede"] is True

    # Solo quien da clase al grupo la activa, y solo con plantillas que tiene
    await pide("alumno", "POST", "nube/permiso", {"grupo": "general/A", "plantillas": ["base"]}, 403)
    await pide("docente", "POST", "nube/permiso", {"grupo": "general/B", "plantillas": ["base"]}, 404)
    await pide("docente", "POST", "nube/permiso", {"grupo": "otra/A", "plantillas": ["base"]}, 404)
    await pide("docente", "POST", "nube/permiso", {"grupo": "general/A", "plantillas": ["ajena"]}, 400)
    await pide("docente", "POST", "nube/permiso", {"grupo": "general/A", "plantillas": "base"}, 400)
    await pide("docente", "POST", "nube/permiso", {"grupo": "general/A", "plantillas": ["base", "otra"]})
    g = (await ver("docente"))["grupos"]
    assert [x["clave"] for x in g] == ["general/A"], g
    suyas = {p["id"]: (p["marcada"], p["compartida"]) for p in g[0]["plantillas"] if p["id"] != "debian13xfce"}    # la de fábrica
    assert suyas == {"base": (True, True), "otra": (True, True)}, g
    r = await ver()
    assert r["puede"] is True and [p["id"] for p in r["plantillas"]] == ["otra", "base"], r

    # Errores con su línea y en palabras claras
    r = await plan("maquina web\n  memoria: 7 GB\n  plantilla: base", cod=400)
    assert r["errores"] == [{"linea": 2, "texto": "La memoria puede ser 1, 1,5, 2, 3, 4, 6 u 8 GB."}] and r["error"].startswith("Línea 2: "), r
    r = await plan(maquina(plantilla="Solo del gestor"), cod=400)
    assert r["errores"][0]["linea"] == 2 and "Puedes usar: Debian, Ubuntu  Prácticas." in r["error"], r
    await plan("x" * 9000, cod=400)
    await plan(maquina(), archivo=999, cod=404)

    # El plan no cambia nada; aplicar hace justo eso
    antes = set(await equipos())
    p = await plan(maquina())
    assert que(p) == [("crear", "web", True)] and p["papelera"] == 168, p
    assert set(await equipos()) == antes == {"amano"} and (await ver())["archivos"] == []
    await aplica(maquina(), huella="otra", cod=409)
    r = await aplica(maquina(), huella=p["huella"], espera=False)
    assert r["hechos"] == ["crear «web»"] and r["fallos"] == [] and que(r["plan"]) == [("igual", "web", True)], r
    archivo = r["archivo"]
    nueva = next(i for i in await equipos() if i != "amano")
    e = (await equipos())[nueva]
    assert (e["nombre"], e["ram"], e["cpu"], e["red"], e["estado"]) == ("web", 2048, 2, "internet", "apagado"), e

    # Aplicar dos veces lo mismo no hace nada, ni cuenta para el ritmo
    for _ in range(3):
        r = await aplica(maquina(), archivo, huella=p["huella"], espera=False)
        assert r["hechos"] == [] and r["fallos"] == [], r
    assert len(await equipos()) == 2

    # Ritmo: dos cambios seguidos no
    await aplica(maquina(memoria="1 GB"), archivo, espera=False, cod=429)

    # Las cuotas de siempre: tres escritorios, y uno ya está hecho a mano
    texto = maquina() + maquina("nodo", "Debian", cuántas=2, memoria="1 GB", procesadores=1, red="aislada")
    p = await plan(texto, archivo)
    assert que(p) == [("crear", "nodo-1", True), ("crear", "nodo-2", False), ("igual", "web", True)], p
    assert p["acciones"][1]["motivo"].startswith("No cabe. Has llegado a tu máximo de 3 escritorios"), p
    r = await aplica(texto, archivo)
    assert r["hechos"] == ["crear «nodo-1»"] and len(r["fallos"]) == 1 and r["fallos"][0].startswith("«nodo-2» (crear): No cabe"), r
    assert len(await equipos()) == 3

    # Cambiar en marcha no se puede; parada, sí. Y solo lo de ese archivo: el hecho a mano sigue igual
    await pide("alumno", "POST", f"escritorios/{nueva}/encender", {})
    await esperar(nueva, "listo")
    texto = maquina(memoria="3 GB")
    p = await plan(texto, archivo)
    assert que(p) == [("eliminar", "nodo-1", True), ("cambiar", "web", False)] and "en marcha" in p["acciones"][1]["motivo"], p

    # Mientras algo se está haciendo, no se aplica otra cosa encima
    await pide("alumno", "POST", f"escritorios/{nueva}/apagar", {})
    await esperar(nueva, "apagado")
    await cambia(("UPDATE escritorios SET estado='restaurando' WHERE id=?", nueva))
    r = await aplica(maquina(memoria="2 GB"), archivo, cod=409, confirmo=True, espera=False)
    assert "Espera" in r["error"], r
    await cambia(("UPDATE escritorios SET estado='apagado' WHERE id=?", nueva))

    # Eliminar pide confirmación y va a la papelera
    r = await aplica(texto, archivo, cod=409)
    assert r["error"].startswith("Este plan elimina") and len(await equipos()) == 3, r
    r = await aplica(texto, archivo, confirmo=True)
    assert r["hechos"] == ["eliminar «nodo-1»", "cambiar «web»"] and not r["fallos"], r
    l = await equipos()
    assert set(l) == {"amano", nueva} and l[nueva]["ram"] == 3072 and l["amano"]["ram"] == 1024, l

    # Cambiar de plantilla la rehace
    p = await plan(maquina(plantilla="Debian", memoria="3 GB"), archivo)
    assert que(p) == [("rehacer", "web", False)] and "sitio para una más" in p["acciones"][0]["motivo"], p
    # (la de la papelera sigue contando: con sitio libre sí se puede)
    await cambia(("INSERT OR REPLACE INTO cuotas VALUES('persona','4',?)", json.dumps({"escritorios": 9})))
    r = await aplica(maquina(plantilla="Debian", memoria="3 GB"), archivo, confirmo=True)
    assert r["hechos"] == ["rehacer «web»"] and not r["fallos"], r
    nueva = next(i for i in await equipos() if i != "amano")
    assert (await equipos())[nueva]["plantilla"] == "otra" if "plantilla" in (await equipos())[nueva] else True

    # Nadie más ve ni toca el archivo
    assert (await ver("docente"))["archivos"] == []
    await plan("", archivo, "docente", 404)
    await pide("docente", "DELETE", f"nube/{archivo}", cod=404)
    await pide("admin", "POST", "nube/guardar", {"archivo": archivo, "nombre": "x", "texto": ""}, 404)

    # En un examen no se toca
    texto = maquina(plantilla="Debian", memoria="3 GB")
    await cambia(
        ("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('ex1','Final',3,'D','grupo','general/A','A',1,600000,'{}','{}','curso',1)",),
        ("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('ex1',?,4,'E',?,'dentro')", nueva, time.time() + 9 * 86400))
    p = await plan("", archivo)
    assert que(p) == [("eliminar", "web", False)] and p["acciones"][0]["motivo"], p
    r = await aplica("", archivo, confirmo=True)
    assert r["hechos"] == [] and nueva in await equipos("admin"), r
    await cambia(("DELETE FROM examen_puestos",), ("DELETE FROM examenes",))

    # Si pasa a otra cuenta deja de ser del archivo
    await cambia(("UPDATE escritorios SET dueno=2 WHERE id=?", nueva))
    assert (await ver())["archivos"][0]["maquinas"] == []
    assert que(await plan("", archivo)) == []
    await cambia(("UPDATE escritorios SET dueno=4 WHERE id=?", nueva))

    # Quitar el archivo deja las máquinas como escritorios corrientes
    await pide("alumno", "DELETE", f"nube/{archivo}")
    assert (await ver())["archivos"] == [] and nueva in await equipos()

    # Con clave de API: el docente, según su permiso. El alumnado no puede tener claves
    await pide("alumno", "POST", "acceso/claves", {"nombre": "x", "dias": 1}, 403)
    p = await pide(None, "POST", "nube/plan", {"texto": maquina()}, llave="lectura")
    assert que(p) == [("crear", "web", True)], p
    await pide(None, "GET", "nube", llave="lectura")
    for llave in ("lectura", "asistente"):
        await pide(None, "POST", "nube/aplicar", {"nombre": "a", "texto": maquina(), "huella": p["huella"]}, 403, llave)
        await pide(None, "POST", "nube/permiso", {"grupo": "general/A", "plantillas": []}, 403, llave)
    r = await aplica(maquina(), rol=None, llave="todo")
    assert r["hechos"] == ["crear «web»"], r

    # Topes: por archivo, por persona entre todos y archivos guardados
    r = await plan(maquina(cuantas=11), rol="admin", cod=400)
    assert "de 1 a 10" in r["error"], r
    diez = maquina(cuantas=10)
    primero = (await aplica(diez, rol="admin"))["archivo"]
    assert (await aplica(diez.replace("web", "dos"), rol="admin"))["archivo"] != primero
    p = await plan(maquina("tres"), rol="admin")
    assert que(p) == [("crear", "tres", False)] and "20 máquinas" in p["acciones"][0]["motivo"], p
    for _ in range(6):
        await pide("admin", "POST", "nube/guardar", {"nombre": "vacío", "texto": ""})
    r = await pide("admin", "POST", "nube/guardar", {"nombre": "vacío", "texto": ""}, 409)
    assert r["error"].startswith("Ya tienes 8 archivos"), r

    # Si el docente la apaga, ya no se aplica nada; lo creado sigue
    await pide("docente", "POST", "nube/permiso", {"grupo": "general/A", "plantillas": []})
    assert (await ver())["puede"] is False
    await plan(maquina(), cod=403)
    assert nueva in await equipos()


if __name__ == "__main__":
    asyncio.run(principal())
