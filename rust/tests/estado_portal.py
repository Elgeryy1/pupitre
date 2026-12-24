"""Compara el estado público del portal con la referencia Python."""
import asyncio
import time

import aiohttp
from solo_base import Falso, ROLES, portales, rust, web


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','Otra categoría')")
    otra, _ = a.crear_persona("otra", "Otra", "B", "alumno", categoria="otra", cifrada="externa$$")
    vecino, _ = a.crear_persona("vecino", "Vecino", "B", "alumno", cifrada="externa$$")
    a.hacer("UPDATE personas SET correo='privado@example.test' WHERE id=4")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO secundarios VALUES(4,'Taller')")
    for tid, nombre, dueno, orden, estado in (
        ("base", "Base", 3, 10, "lista"),
        ("privada", "Privada", otra, 20, "lista"),
        ("retirada", "Retirada", 3, 30, "convertida"),
    ):
        a.hacer("""INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo)
                   VALUES(?,?,?,?,?,?,'{"so":"linux"}')""",
                tid, nombre, "vdi-" + tid, estado, orden, dueno)
    a.hacer("INSERT INTO compartido VALUES('plantilla','base','grupo','general/Taller')")
    a.hacer("""INSERT INTO despliegues(id,nombre,dueno,categoria,visible,restaurable,creado)
               VALUES('visible','Visible',2,'general',1,0,1),('oculto','Oculto',2,'general',0,1,1)""")
    a.hacer("INSERT INTO codocentes VALUES('visible',3)")
    for orden, (i, dueno, tid, despliegue, estado, so) in enumerate((
        ("alumno", 4, "base", "visible", "apagado", "linux"),
        ("oculto", 4, "base", "oculto", "apagado", "linux"),
        ("tirado", 4, "base", None, "papelera", "linux"),
        ("vecino", vecino, "base", "visible", "apagado", "linux"),
        ("ajeno", otra, "privada", None, "apagado", "linux"),
        ("docente", 3, "sin-plantilla", None, "listo", "win11"),
    ), 10):
        a.hacer("""INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue,so)
                   VALUES(?,?,?,?,?,?,?,1024,1,'aislada',?,?,?,?)""",
                i, i, dueno, 3 if despliegue else dueno, tid, i, "vdi-" + i, estado, orden, despliegue, so)
    a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,cuando,caduca) VALUES('escritorio','tirado','Tirado',4,4,0,4000000000)")
    a.ajustar("papelera", {"horas": 168, "categorias": {"otra": 36}})
    a.hacer("UPDATE escritorios SET edita='base',tocado=20 WHERE id='docente'")
    for mid, dueno, estado, orden in (("publico", 3, "listo", 1), ("en_curso", 3, "subiendo", 2), ("privado", otra, "listo", 3)):
        a.hacer("""INSERT INTO medios(id,nombre,tipo,volumen,estado,origen,archivo,dueno,creado,tocado)
                   VALUES(?,?,'iso',?,?,'https://ejemplo.test/medio','fichero.iso',?,?,?)""",
                mid, mid, "vdi-" + mid, estado, dueno, orden, time.time())       # si no, se da por abandonado
    a.hacer("INSERT INTO compartido VALUES('medio','publico','grupo','general/Taller'),('medio','en_curso','todos','')")
    a.hacer("INSERT INTO escritorio_medios VALUES('docente','publico',0)")
    a.hacer("INSERT INTO apagados VALUES('general',60,30),('otra',120,0)")
    a.ajustar("mantenimiento", {"global": False, "categorias": [], "texto": "Aviso interno"})
    a.hacer("""INSERT INTO avisos(id,donde,titulo,desde,hasta,creado) VALUES
               (1,'portal','Ya leído',NULL,NULL,0),
               (2,'portal','Para el taller',NULL,NULL,0),
               (3,'portal','Para todos',NULL,NULL,0),
               (4,'portal','Caducado',NULL,1,0),
               (5,'portal','Futuro',4000000000,NULL,0),
               (6,'entrada','Entrada',NULL,NULL,0),
               (7,'portal','Solo administradores',NULL,NULL,0)""")
    a.hacer("""INSERT INTO compartido VALUES
               ('aviso','1','todos',''),('aviso','2','grupo','general/Taller'),('aviso','3','todos',''),
               ('aviso','4','todos',''),('aviso','5','todos',''),('aviso','6','todos',''),
               ('aviso','7','rol','admin')""")
    a.hacer("INSERT INTO avisos_vistos VALUES(1,4)")


def comparar(esperado, obtenido, camino=()):
    if isinstance(obtenido, dict):
        assert isinstance(esperado, dict) and obtenido.keys() <= esperado.keys(), (camino, esperado, obtenido)
        for campo, v in obtenido.items():
            comparar(esperado[campo], v, (*camino, campo))
    elif isinstance(obtenido, list):
        assert isinstance(esperado, list) and len(esperado) == len(obtenido), (camino, esperado, obtenido)
        for n, (a, b) in enumerate(zip(esperado, obtenido, strict=True)):
            comparar(a, b, (*camino, n))
    else:
        assert esperado == obtenido, (camino, esperado, obtenido)


async def principal():
    m = Falso()
    m.nuevo("vdi-docente")
    m.vivos.add("docente")
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(preparar, m) as (_, original, datos, sesiones):
            async with rust(datos) as base:
                async def pedir(url, rol, metodo="GET", cruzada=False):
                    h = {"Cookie": "vdi_sesion=" + sesiones[rol]} if rol else {}
                    if cruzada:
                        h["Sec-Fetch-Site"] = "cross-site"
                    async with cliente.request(metodo, url + "/api/estado", headers=h) as r:
                        cab = {k: r.headers.getall(k, []) for k in (*web.CABECERAS, "Content-Type", "Cache-Control", "Set-Cookie")}
                        return r.status, cab, await r.json() if metodo == "GET" else await r.read()

                for rol in (*ROLES, None):
                    py, rs = await pedir(original, rol), await pedir(base, rol)
                    assert py[:2] == rs[:2], (rol, py[:2], rs[:2])
                    assert (py[0], rs[0]) == ((200, 200) if rol else (401, 401))
                    if rol:
                        assert rs[2].pop("taller") is True     # solo lo tiene Rust
                    comparar(py[2], rs[2])
                    if not rol:
                        assert py[2] == rs[2]
                        continue
                    assert await pedir(original, rol, "HEAD") == await pedir(base, rol, "HEAD")
                    x = rs[2]
                    assert {"escritorios", "plantillas", "medios", "sistemas", "rams", "cpus", "entradas", "papelera", "avisos"} <= x.keys()
                    # Lo de clase, recursos y almacenaje. Cómo cambia con cada orden está en estado_partes.py.
                    assert {"tareas", "reservables", "recados", "redes_usables"} <= x.keys()
                    assert all({"redes", "recursos", "fin"} <= e.keys() for e in x["escritorios"])
                    de_docente, de_alumno = {"despliegues", "enlaces", "ayudas", "bloqueos", "muestras"}, {"mensajes", "muestra"}
                    assert x.keys() & (de_docente | de_alumno) == (de_alumno if rol == "alumno" else de_docente)
                    assert ("copias" in x) == (rol == "admin")
                    assert [aviso["id"] for aviso in x["avisos"]] == ([3, 2] if rol == "alumno" else [3, 1])
                    assert "sin-plantilla" not in {t["id"] for t in x["plantillas"]}
                    assert not any({"uuid", "volumen", "disco2", "nvram"} & e.keys() for e in x["escritorios"])
                    assert not any({"origen", "volumen"} & medio.keys() for medio in x["medios"])
                    ids = {e["id"] for e in x["escritorios"]}
                    assert "tirado" not in ids
                    if rol == "alumno":
                        assert ids == {"alumno"} and x["escritorios"][0]["sin_restaurar"]
                        assert "personas" not in x and "recursos" not in x
                        assert {t["id"] for t in x["plantillas"]} == {"base"}
                        medio, = x["medios"]
                        assert medio["id"] == "publico" and not medio["mio"] and "archivo" not in medio
                    else:
                        assert {"personas", "categorias", "docencia", "grupos", "recursos"} <= x.keys()
                        assert x["recursos"]["ram_uso"] == 1024 and x["recursos"]["disco_libre"] == py[2]["recursos"]["disco_libre"] > 0
                        assert not any({"clave", "correo"} & p.keys() for p in x["personas"])
                        assert {"alumno", "oculto", "vecino", "docente"} <= ids
                        assert ("ajeno" in ids) == (rol == "admin")
                        if rol == "docente":
                            assert "vecino" not in {p["usuario"] for p in x["personas"]}
                            assert "mantenimiento" not in x and "apagados" not in x
                assert await pedir(original, "admin", cruzada=True) == await pedir(base, "admin", cruzada=True)


if __name__ == "__main__":
    asyncio.run(principal())
