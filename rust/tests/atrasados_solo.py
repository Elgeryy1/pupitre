"""«Pasar a la versión nueva»: solo los escritorios atrasados de un despliegue, con el motor simulado."""
import asyncio
from contextlib import closing
import sqlite3
import time

from solo_base import portales, rust
import aiohttp

AHORA = time.time()
# quien: (versión, estado, usado)
GENTE = {"usado": (1, "apagado", 100.5), "limpio": (2, "apagado", None), "sinpapelera": (1, "error", 200.0),
         "lleno": (1, "apagado", 300.0), "encendido": (1, "listo", 400.0), "examen": (1, "apagado", None),
         "entrega": (1, "apagado", None), "aldia": (3, "apagado", 500.0)}


def meter(a, tabla, **valores):
    """Una fila con cero en lo obligatorio que no se dice."""
    for f in a.db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if f["notnull"] and f["dflt_value"] is None:
            valores.setdefault(f["name"], 0)
    a.hacer(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", *valores.values())


SESIONES = {}


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("otro", "Otro", "", "docente", cifrada="externa$$")      # 5
    SESIONES["ajeno"] = a.abrir_sesion(5)
    a.hacer("UPDATE plantillas SET version=3 WHERE id='debian13xfce'")
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Redes',3,'general',1)")
    a.hacer("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,creado) VALUES('z','d','Puesto','debian13xfce',1024,1,'aislada',1)")
    for quien, (version, estado, usado) in GENTE.items():
        persona = a.crear_persona(quien, quien.title(), "A", "alumno", cifrada="externa$$")[0]
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,despliegue,pieza,version,tocado)"
                " VALUES(?,'Puesto',?,3,'debian13xfce',?,?,1024,1,'aislada',?,1,'linux','d','z',?,?)",
                quien, persona, quien, "vdi-" + quien, estado, version, usado)
    a.hacer("UPDATE personas SET categoria='nada' WHERE usuario='sinpapelera'")
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":48,\"categorias\":{\"nada\":0}}')")
    for n in (1, 2):
        meter(a, "puntos", id=f"red{n}", escritorio="lleno", nombre="Antes de restaurar", volumen=f"vdi-red{n}", creado=AHORA - n, tipo="red", caduca=AHORA + 9e5)
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)")
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','examen',1,'E',?,'dentro')", AHORA + 9 * 86400)
    meter(a, "maquinas_pedidas", id="m", titulo="Práctica 1", autor=3, tipo="grupo", valor="general/A", para="A", categoria="general")
    meter(a, "maquinas_turno", pedida="m", escritorio="entrega", persona=1, por="docente", aviso="")


def tabla(datos, sql):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql).fetchall()


DISCOS = "SELECT id,volumen,version,estado,tocado FROM escritorios ORDER BY id"
PUNTOS = "SELECT escritorio,volumen,tipo FROM puntos ORDER BY escritorio,volumen"


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        async def pedir(url, rol, cuerpo, cod=200, despliegue="d"):
            async with cliente.post(f"{url}/api/despliegues/{despliegue}/atrasados", json=cuerpo,
                                    headers={"Origin": url, "Cookie": "vdi_sesion=" + sesiones[rol]}) as r:
                res = await r.json()
                assert r.status == cod, (rol, cuerpo, r.status, res)
                return res

        antes = tabla(datos, DISCOS)
        async with rust(datos) as url:
            # Denegado
            await pedir(url, "alumno", {"ver": True}, 403)
            await pedir(url, "docente", {"ver": True}, 404, "nadie")
            await pedir(url, "docente", {}, 400)
            sesiones["ajeno"] = SESIONES["ajeno"]
            await pedir(url, "ajeno", {"ver": True}, 404)
            # Qué se pierde, sin tocar nada
            visto = {a["id"]: a for a in (await pedir(url, "docente", {"ver": True}))["atrasados"]}
        assert tabla(datos, DISCOS) == antes
        assert set(visto) == set(GENTE) - {"aldia"}, visto
        van = {i for i, a in visto.items() if not a["salta"]}
        assert van == {"usado", "limpio", "sinpapelera", "lleno"}, visto
        assert "encendido" in visto["encendido"]["salta"] and "examen" in visto["examen"]["salta"] and "entrega" in visto["entrega"]["salta"], visto
        assert (visto["usado"]["horas"], visto["usado"]["tocado"], visto["usado"]["suelta"]) == (48, 100.5, False), visto
        assert (visto["limpio"]["tocado"], visto["limpio"]["version"], visto["limpio"]["nueva"]) == (0, 2, 3), visto
        assert visto["sinpapelera"]["horas"] == 0 and visto["lleno"]["suelta"], visto

        # Se pasan los que se han visto: «limpio» no va en la lista y «lleno» se ha usado desde entonces.
        lista = [{"id": i, "tocado": a["tocado"]} for i, a in visto.items() if i != "limpio"]
        next(x for x in lista if x["id"] == "lleno")["tocado"] = 1
        # Con un escritorio de otro sitio en la lista no pasa nada.
        lista.append({"id": "aldia", "tocado": 500.0})
        async with rust(datos) as url:
            r = await pedir(url, "docente", {"escritorios": lista})
        assert r["hechos"] == 2 and len(r["fallos"]) == 4, r
        assert any(f.startswith("Lleno: ") and "mientras" in f for f in r["fallos"]), r
        ahora = {f[0]: f for f in tabla(datos, DISCOS)}
        for f in antes:
            if f[0] in ("usado", "sinpapelera"):
                assert ahora[f[0]][1] != f[1] and ahora[f[0]][2:] == (3, "apagado", None), ahora[f[0]]
            else:
                assert ahora[f[0]] == f, (ahora[f[0]], f)
        # Lo usado queda como punto; sin papelera, el disco viejo va a la cola de borrado o ya no está.
        puntos = tabla(datos, PUNTOS)
        assert ("usado", "vdi-usado", "red") in puntos and not [p for p in puntos if p[0] == "sinpapelera"], puntos

        # Segunda pasada: nada cambia.
        async with rust(datos) as url:
            r = await pedir(url, "docente", {"escritorios": [x for x in lista if x["id"] in ("usado", "sinpapelera")]})
        assert r == {"hechos": 0, "fallos": []}, r
        assert {f[0]: f for f in tabla(datos, DISCOS)} == ahora and tabla(datos, PUNTOS) == puntos

        # Corte a mitad: con libvirt la petición deja cada uno en «restaurando» y el disco viejo sigue siendo el suyo.
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("UPDATE escritorios SET estado='restaurando' WHERE id='limpio'")
        async with rust(datos) as url:
            r = await pedir(url, "docente", {"ver": True})
        assert "limpio" not in {a["id"] for a in r["atrasados"]}, r
        fin = {f[0]: f for f in tabla(datos, DISCOS)}["limpio"]
        assert fin[1] != "vdi-limpio" and fin[2:] == (3, "apagado", None), fin
        # Ningún disco apuntado dos veces ni en la cola de borrado estando en uso.
        usan = [v for v, in tabla(datos, "SELECT volumen FROM escritorios UNION ALL SELECT volumen FROM puntos")]
        assert len(usan) == len(set(usan)) and not set(usan) & {v for v, in tabla(datos, "SELECT volumen FROM sobrantes")}, usan
    print("Atrasados: bien")

asyncio.run(main())
