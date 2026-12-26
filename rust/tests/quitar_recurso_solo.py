"""Quitar o dejar de compartir avisa a quien afecta: uno por persona y operación, sin nombrar lo que no veía. Solo Rust."""
import asyncio
from contextlib import closing
import sqlite3

import aiohttp
from solo_base import portales, rust

P = {}


def meter(a, tabla, **valores):
    """Una fila con cero en lo obligatorio que no se dice."""
    for f in a.db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if f["notnull"] and f["dflt_value"] is None:
            valores.setdefault(f["name"], 0)
    a.hacer(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", *valores.values())


def preparar(a):
    # Solo Ana (4) está en el grupo A; si no, contarían también las cuentas de prueba que lo llevan todo.
    a.hacer("UPDATE personas SET grupo='' WHERE id<>4")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    # Nadie escucha en ese puerto: los correos se quedan en la cola o se pierden al intentar mandarlos.
    a.ajustar("correo", {"servidor": "127.0.0.1", "puerto": 1, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test", "ca": ""})
    a.ajustar("papelera", {"horas": 48, "categorias": {}})
    for usuario, grupo in (("ben", "B"), ("carla", "B"), ("dani", "C")):
        P[usuario] = a.crear_persona(usuario, usuario.title(), grupo, "alumno", cifrada="externa$$")[0]
    a.hacer("UPDATE personas SET correo=usuario||'@centro.test'")
    a.hacer("UPDATE personas SET avisos=0 WHERE usuario='carla'")

    def compartido(tipo, objeto, *destinos):
        for con, valor in destinos:
            a.hacer("INSERT INTO compartido VALUES(?,?,?,?)", tipo, objeto, con, str(valor))

    def plantilla(i, nombre):
        meter(a, "plantillas", id=i, nombre=nombre, volumen="vdi-" + i, estado="lista", creado=1, dueno=3, activa=1)

    def escritorio(i, nombre, dueno, plantilla="sin-plantilla"):
        meter(a, "escritorios", id=i, nombre=nombre, dueno=dueno, creador=dueno, plantilla=plantilla, uuid=i, volumen="vdi-" + i,
              ram=1024, cpu=1, red="aislada", estado="apagado", creado=1, so="linux")

    ana, varios = 4, (("grupo", "general/A"), ("persona", P["ben"]), ("persona", P["carla"]))
    plantilla("p1", "Servidores")
    compartido("plantilla", "p1", *varios)
    escritorio("e1", "Mío", ana, "p1")
    escritorio("e2", "Otro", ana, "p1")
    escritorio("e3", "De Dani", P["dani"], "p1")          # la de la plantilla se la dieron hecha: nunca la vio en su lista
    plantilla("p2", "Secreta")
    compartido("plantilla", "p2", ("persona", ana))
    plantilla("p3", "Nadie")
    for i, nombre in (("m1", "Debian"), ("m2", "Vacío")):
        meter(a, "medios", id=i, nombre=nombre, tipo="iso", volumen="vdi-" + i, estado="listo", dueno=3, creado=1, tocado=1)
    compartido("medio", "m1", *varios)
    escritorio("e4", "Con disco", ana)
    meter(a, "escritorio_medios", escritorio="e4", medio="m1", orden=0)
    meter(a, "redes", id=7, nombre="Prácticas", clase="grupo", dueno=3, categoria="general", grupo="A", rango="10.7.0.0/24", creado=1)
    compartido("red", "7", ("grupo", "general/A"))
    for n, (e, dueno) in enumerate((("r1", ana), ("r2", ana), ("r3", P["dani"]))):
        escritorio(e, e.upper(), dueno)
        meter(a, "tarjetas", escritorio=e, red=7, orden=1, numero=n + 2)
    a.hacer("INSERT INTO recursos VALUES('gafas','Gafas',2,0,1,'',1)")
    compartido("recurso", "gafas", *varios)


def sql(datos, orden, *x):
    """Con el portal parado: en marcha, la base es solo suya."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        return db.execute(orden, x).fetchall()


def recados(datos):
    """Lo nuevo desde la última vez, por persona."""
    res = {}
    for persona, texto in sql(datos, "SELECT persona,texto FROM recados ORDER BY id"):
        res.setdefault(persona, []).append(texto)
    sql(datos, "DELETE FROM recados")
    return res


def uno(r, *quienes):
    """Justo esas personas, y un aviso cada una."""
    assert set(r) == set(quienes) and all(len(x) == 1 for x in r.values()), (quienes, r)
    return {q: x[0] for q, x in r.items()}


async def main():
    async with aiohttp.ClientSession() as cliente, portales(preparar) as (_, _, datos, sesiones):
        ana, ben, carla, dani = 4, P["ben"], P["carla"], P["dani"]

        async def pedir(*pedidos):
            """Cada uno: (rol, método, ruta, cuerpo, código). Luego se para el portal y se miran los recados."""
            async with rust(datos) as base:
                for rol, metodo, ruta, cuerpo, cod in pedidos:
                    h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones[rol]}
                    async with cliente.request(metodo, f"{base}/api/{ruta}", headers=h, json=cuerpo) as r:
                        assert r.status == cod, (rol, metodo, ruta, r.status, await r.text())
            return recados(datos)

        def compartir(que, lista, cod=200):
            return ("docente", "POST", f"{que}/compartir", {"lista": lista}, cod)

        def borrar_plantilla(i, n, rol="admin", cod=200):
            return (rol, "POST", f"plantillas/{i}/borrar", {"arrastrar": n}, cod)

        grupo = [{"con": "grupo", "valor": "general/A"}]

        # Denegado y fallido: nadie recibe nada.
        assert await pedir(borrar_plantilla("p1", 3, "alumno", 403), ("alumno", "DELETE", "medios/m1", None, 403),
                           compartir("plantillas/p1", [{"con": "categoria", "valor": "otra"}], 403), borrar_plantilla("p1", 1, cod=409)) == {}

        # Dejar de compartir: solo a quien deja de poder, y una vez.
        assert await pedir(compartir("plantillas/p2", grupo)) == {}          # sigue llegando por su grupo
        x = uno(await pedir(compartir("plantillas/p2", [])), ana)
        assert x[ana].startswith("Ya no puedes usar la plantilla «Secreta»"), x
        assert await pedir(compartir("plantillas/p2", []), compartir("plantillas/p3", [])) == {}
        uno(await pedir(borrar_plantilla("p3", 0)), 3)          # nadie más la tenía que su dueño

        # Si se deshace, no hay aviso para nadie.
        sql(datos, f"CREATE TRIGGER corte BEFORE INSERT ON recados WHEN NEW.persona={dani} BEGIN SELECT RAISE(ABORT,'corte'); END")
        assert await pedir(borrar_plantilla("p1", 3, cod=500)) == {}
        assert sql(datos, "SELECT estado FROM plantillas WHERE id='p1'") == [("lista",)]
        sql(datos, "DROP TRIGGER corte")

        # Plantilla con sus escritorios: varios afectados, uno por persona aunque pierdan varias cosas.
        # El portal intenta mandarlos a los 5 s: se miran en cuanto se para.
        sql(datos, "DELETE FROM correos_quitado")
        x = uno(await pedir(borrar_plantilla("p1", 3)), 3, ana, ben, carla, dani)
        cola = {p for p, in sql(datos, "SELECT persona FROM correos_quitado")}
        assert cola == {3, ana, ben, dani}, cola          # Carla no quiere correos: el recado sí
        assert "«Servidores»" in x[ana] and "«Mío» y «Otro»" in x[ana] and "De Dani" not in x[ana], x
        assert "«Servidores»" in x[ben] and "Mío" not in x[ben], x
        assert "«De Dani»" in x[dani] and "Servidores" not in x[dani] and "Mío" not in x[dani], x

        # Medio. A quien lo quita no se le avisa.
        assert await pedir(("docente", "DELETE", "medios/m2", None, 200)) == {}
        x = uno(await pedir(compartir("medios/m1", grupo)), ben, carla)
        assert x[ben].startswith("Ya no puedes usar el medio «Debian»"), x
        x = uno(await pedir(("docente", "DELETE", "medios/m1", None, 200)), ana)
        assert "«Debian»" in x[ana] and "«Con disco»" in x[ana], x

        # Red: dos escritorios suyos, un aviso. Dani no la tenía compartida, pero su escritorio la llevaba.
        x = uno(await pedir(("docente", "DELETE", "redes/7", None, 200)), ana, dani)
        assert "«R1» y «R2»" in x[ana] and "R3" not in x[ana] and "«Prácticas»" in x[ana], x
        assert "«R3»" in x[dani] and "R1" not in x[dani], x

        # Recurso.
        x = uno(await pedir(("admin", "DELETE", "recursos/gafas", None, 200)), ana, ben, carla)
        assert x[ben].startswith("Se ha eliminado el recurso «Gafas»"), x
        assert await pedir(("admin", "DELETE", "recursos/gafas", None, 404)) == {}
    print("Avisos al quitar un recurso: bien")

asyncio.run(main())
