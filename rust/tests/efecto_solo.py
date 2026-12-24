"""«A qué afecta un borrado»: lo anunciado se compara con lo que de verdad desaparece. Motor simulado."""
import asyncio
from contextlib import closing
import sqlite3
import time

from solo_base import portales, rust
import aiohttp

AHORA = time.time()
P = {}                      # usuario: id
SESIONES = {}


def meter(a, tabla, **valores):
    """Una fila con cero en lo obligatorio que no se dice."""
    for f in a.db.execute(f"PRAGMA table_info({tabla})").fetchall():
        if f["notnull"] and f["dflt_value"] is None:
            valores.setdefault(f["name"], 0)
    a.hacer(f"INSERT INTO {tabla}({','.join(valores)}) VALUES({','.join('?' * len(valores))})", *valores.values())


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('nada','Sin papelera','')")
    a.hacer("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":48,\"categorias\":{\"nada\":0}}')")
    for usuario, rol, grupo, categoria in (("sale", "docente", "", "general"), ("libre", "alumno", "B", "general"), ("c1", "alumno", "C", "general"),
                                           ("c2", "alumno", "C", "general"), ("tutor", "docente", "C", "general"), ("breve", "docente", "", "nada")):
        P[usuario] = a.crear_persona(usuario, usuario.title(), grupo, rol, categoria=categoria, cifrada="externa$$")[0]
    SESIONES["tutor"] = a.abrir_sesion(P["tutor"])
    for grupo in ("A", "B", "C"):
        a.hacer("INSERT OR IGNORE INTO grupos VALUES('general',?,'')", grupo)
    for grupo in ("A", "C"):
        a.hacer("INSERT INTO docencia VALUES(3,?)", grupo)

    def plantilla(i, dueno):
        meter(a, "plantillas", id=i, nombre=i.title(), volumen="vdi-" + i, estado="lista", creado=1, dueno=dueno, activa=1)

    def escritorio(i, dueno, plantilla="sin-plantilla", estado="apagado", despliegue=None, puntos=0):
        meter(a, "escritorios", id=i, nombre=i.upper(), dueno=dueno, creador=dueno, plantilla=plantilla, uuid=i, volumen="vdi-" + i,
              ram=1024, cpu=1, red="aislada", estado=estado, creado=1, despliegue=despliegue, so="linux")
        for n in range(puntos):
            meter(a, "puntos", id=f"{i}-{n}", escritorio=i, nombre="Punto", volumen=f"vdi-{i}-{n}", creado=1, tipo="manual")
        if estado == "papelera":
            meter(a, "papelera", tipo="escritorio", objeto=i, nombre=i.upper(), dueno=dueno, quien=dueno, quien_nombre="X", cuando=1, caduca=4e9, lote="")

    def despliegue(i, dueno, pieza):
        meter(a, "despliegues", id=i, nombre=i.title(), dueno=dueno, categoria="general", creado=1)
        meter(a, "despliegue_piezas", id=i + "z", despliegue=i, nombre="Puesto", plantilla=pieza, ram=1024, cpu=1, red="aislada", creado=1)

    def medio(i, dueno):
        meter(a, "medios", id=i, nombre=i.title(), tipo="iso", volumen="vdi-" + i, estado="listo", dueno=dueno, creado=1, tocado=1)

    def red(i, nombre, dueno, clase, grupo=""):
        meter(a, "redes", id=i, nombre=nombre, clase=clase, dueno=dueno, categoria="general", grupo=grupo, rango=f"10.{i}.0.0/24", creado=1)

    # Una cuenta con de todo
    sale = P["sale"]
    plantilla("suya", sale)
    escritorio("s1", sale, puntos=2)
    escritorio("s2", sale, estado="papelera", puntos=1)
    medio("m1", sale)
    despliegue("d1", sale, "suya")
    meter(a, "tareas", id="t1", titulo="Tarea", autor=sale, carpeta="t1", creado=1, recoge=0)
    meter(a, "practicas", id="pr1", titulo="Suya", autor=sale, creado=1, cambiado=1)
    red(1, "Personal", sale, "personal")
    red(2, "De clase", sale, "grupo", "A")
    meter(a, "horarios", id=1, nombre="Mañanas", persona=sale, ambito="grupo", objeto="general/A", dias="1", creado=1)
    meter(a, "maquinas_pedidas", id="mp", titulo="Examen 1", autor=3, tipo="grupo", valor="general/A", para="A", categoria="general", creado=1)
    meter(a, "maquinas_entregadas", id="me", pedida="mp", persona=sale, nombre="Sale", usuario="sale", grupo="", escritorio="s1",
          escritorio_nombre="S1", disco="x", equipo="{}", por="x", huella="h", huellas="{}")
    # Un grupo con dos cuentas
    escritorio("c1a", P["c1"], puntos=1)
    escritorio("c1b", P["c1"], estado="papelera")
    escritorio("c2a", P["c2"])
    red(3, "Grupo C", 3, "grupo", "C")
    meter(a, "horarios", id=2, nombre="Tardes C", persona=3, ambito="grupo", objeto="general/C", dias="1", creado=1)
    a.hacer("INSERT INTO compartido VALUES('plantilla','debian13xfce','grupo','general/C')")
    # Plantillas: con papelera y sin ella
    plantilla("usada", 3)
    escritorio("u1", 4, "usada", puntos=1)
    escritorio("u2", P["libre"], "usada")
    despliegue("d3", 3, "usada")
    plantilla("corta", P["breve"])
    escritorio("b1", P["breve"], "corta", puntos=2)
    escritorio("b2", P["breve"], "corta", estado="papelera")
    # Un despliegue, un medio, una red y unas prácticas del docente
    despliegue("d2", 3, "sin-plantilla")
    escritorio("w1", 4, despliegue="d2", puntos=1)
    escritorio("w2", P["libre"], despliegue="d2")
    escritorio("w3", P["breve"], despliegue="d2", puntos=1)
    medio("m2", 3)
    for e in ("w1", "w2"):
        meter(a, "escritorio_medios", escritorio=e, medio="m2", orden=0)
    red(4, "Prácticas", 3, "grupo", "A")
    for n, e in enumerate(("w1", "w2")):
        meter(a, "tarjetas", escritorio=e, red=4, orden=1, numero=n + 2)
    meter(a, "practicas", id="pr2", titulo="Redes", autor=3, creado=1, cambiado=1)
    meter(a, "practica_repartos", id="r2", practica="pr2", titulo="Redes repartida", enunciado="", criterios="[]", despliegue="d2", pieza="d2z", autor=3, creado=1)
    for persona, resultados, publicado in ((4, "{}", "{}"), (P["libre"], "{}", None), (P["c1"], None, None)):
        meter(a, "practica_alumnos", reparto="r2", persona=persona, nombre="X", usuario="x", grupo="A", resultados=resultados, publicado=publicado)
    meter(a, "practica_propuestas", id="s", practica="pr2", persona=4, de="X", usuario="x", datos="{}", creado=1)


def ver(datos, sql, *x):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return db.execute(sql, x).fetchall()


TABLAS = {"cuenta": "personas", "escritorio": "escritorios", "punto": "puntos", "red": "redes", "plantilla": "plantillas",
          "medio": "medios", "practica": "practicas", "reparto": "practica_repartos", "propuesta": "practica_propuestas"}


def foto(datos):
    """Lo que queda y se puede recuperar. Una plantilla sin papelera guarda la fila mientras haya escritorios suyos en ella."""
    res = {que: {f[0] for f in ver(datos, f"SELECT id FROM {t}")} for que, t in TABLAS.items()}
    res["plantilla"] -= {f[0] for f in ver(datos, "SELECT objeto FROM papelera WHERE tipo='plantilla' AND caduca=0")}
    return res


def cifras(e):
    return {(x["a"], x["que"]): x["n"] for x in e["lineas"]}


class Portal:
    """El portal solo abre su base parado: cada paso arranca uno y lo comprobado se lee después."""
    def __init__(self, cliente, sesiones, datos):
        self.cliente, self.sesiones, self.datos, self.url = cliente, sesiones, datos, None

    async def llamar(self, rol, metodo, ruta, cuerpo=None, cod=(200,)):
        h = {"Origin": self.url, "Cookie": "vdi_sesion=" + self.sesiones[rol]}
        async with self.cliente.request(metodo, f"{self.url}/api/{ruta}", json=cuerpo, headers=h) as r:
            res = await r.json()
            assert r.status in cod, (rol, metodo, ruta, cuerpo, r.status, res)
            return res

    async def pedir(self, rol, metodo, ruta, cuerpo=None, cod=200):
        async with rust(self.datos) as self.url:
            return await self.llamar(rol, metodo, ruta, cuerpo, (cod,))

    async def efecto(self, rol, orden, datos=None, cod=200):
        return await self.pedir(rol, "POST", "efecto", {"orden": orden, "datos": datos or {}}, cod)

    async def borrar(self, rol, metodo, orden, datos=None, mas=None, espera=0, quedan=0):
        """Mira, borra con lo que ha visto y comprueba que desaparece justo lo anunciado."""
        antes = foto(self.datos)
        async with rust(self.datos) as self.url:
            e = await self.llamar(rol, "POST", "efecto", {"orden": orden, "datos": datos or {}})
            cuerpo = None if metodo == "DELETE" else {**(datos or {}), **(mas or {})}
            await self.llamar(rol, metodo, f"{orden}?visto={e['huella']}", cuerpo, (200, 202))
            await asyncio.sleep(espera)  # lo que no termina en la propia petición
        van = {que: n for (a, que), n in cifras(e).items() if a == "siempre" and (que in TABLAS or que == "tirado")}
        # Los que ya estaban en la papelera son escritorios; con una plantilla se quedan hasta que caducan.
        tirados = van.pop("tirado", 0) - quedan
        if tirados:
            van["escritorio"] = van.get("escritorio", 0) + tirados
        despues = foto(self.datos)
        perdido = {q: len(antes[q] - despues[q]) for q in TABLAS if antes[q] - despues[q]}
        assert perdido == van, (orden, perdido, van, e)
        return e


async def main():
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession() as cliente:
        sesiones.update(SESIONES)
        sale = P["sale"]
        orden = f"personas/{sale}/borrar"
        p = Portal(cliente, sesiones, datos)
        # Denegado: ni mira quien no puede borrar, y nada cambia.
        antes = foto(datos)
        for rol, o in (("alumno", orden), ("docente", orden), ("alumno", "plantillas/usada/borrar"), ("tutor", "plantillas/usada/borrar"),
                       ("tutor", "medios/m2"), ("tutor", "redes/4"), ("tutor", "despliegues/d2"), ("alumno", "practicas/pr2"),
                       ("alumno", "repartos/r2"), ("gestor", f"personas/{P['breve']}/borrar"), ("gestor", "personas/2/borrar"),
                       ("admin", "plantillas/sin-plantilla/borrar"), ("admin", "medios/nada")):
            await p.efecto(rol, o, cod=404)
        await p.efecto("docente", "grupos/borrar", {"categoria": "general", "nombre": "C"}, cod=404)
        await p.efecto("gestor", "grupos/borrar", {"categoria": "nada", "nombre": "C"}, cod=404)
        assert foto(datos) == antes

        # Cambia algo entre mirar y confirmar: se vuelve a preguntar y no se borra nada.
        visto = await p.efecto("gestor", orden)
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('nuevo','s1','N','vdi-nuevo',1,'manual')")
        r = await p.pedir("gestor", "POST", f"{orden}?visto={visto['huella']}", {"escritorios": True}, 409)
        assert "Ha cambiado" in r["error"] and ver(datos, "SELECT activa FROM personas WHERE id=?", sale) == [(1,)], r
        # Pasarlos a otra persona no los borra.
        e = await p.efecto("gestor", orden, {"destino": 3})
        assert cifras(e)[("pasa_a", "escritorio")] == 2 and ("siempre", "escritorio") not in cifras(e) and e["destino"] == "Docente", e

        # Una cuenta
        e = await p.borrar("gestor", "POST", orden, {"escritorios": True})
        c = cifras(e)
        assert (c[("siempre", "cuenta")], c[("siempre", "escritorio")], c[("siempre", "tirado")], c[("siempre", "punto")], c[("siempre", "red")]) == (1, 1, 1, 4, 1), c
        assert all(c[("pasa", q)] == 1 for q in ("plantilla", "medio", "despliegue", "tarea", "practica", "red", "horario")), c
        assert c[("sin_cuenta", "entrega")] == 1, c
        for tabla, campo in (("plantillas", "dueno"), ("medios", "dueno"), ("despliegues", "dueno"), ("tareas", "autor"), ("practicas", "autor"), ("redes", "dueno"), ("horarios", "persona")):
            assert not ver(datos, f"SELECT 1 FROM {tabla} WHERE {campo}=?", sale), tabla
        assert ver(datos, "SELECT dueno FROM plantillas WHERE id='suya'") == [(2,)] and ver(datos, "SELECT 1 FROM maquinas_entregadas WHERE id='me'")

        # Un grupo: con sus cuentas
        grupo = {"categoria": "general", "nombre": "C"}
        solo = cifras(await p.efecto("gestor", "grupos/borrar", grupo))
        assert ("siempre", "cuenta") not in solo and solo[("sin_grupo", "cuenta")] == 3, solo
        vaciar = cifras(await p.efecto("gestor", "grupos/vaciar", grupo))
        assert vaciar[("siempre", "cuenta")] == 2 and ("sin_grupo", "cuenta") not in vaciar, vaciar
        e = await p.borrar("gestor", "POST", "grupos/borrar", {**grupo, "cuentas": True}, {"confirma": "C"})
        c = cifras(e)
        assert (c[("siempre", "cuenta")], c[("siempre", "escritorio")], c[("siempre", "tirado")], c[("siempre", "punto")]) == (2, 2, 1, 1), c
        assert (c[("sin_grupo", "cuenta")], c[("sin_grupo", "red")], c[("pierde", "docente")], c[("sin_compartir", "compartido")], c[("siempre", "horario")]) == (1, 1, 1, 1, 1), c
        assert not ver(datos, "SELECT 1 FROM horarios WHERE id=2") and ver(datos, "SELECT grupo FROM redes WHERE id=3") == [("",)]

        # Plantilla con papelera: nada se pierde todavía.
        e = await p.borrar("admin", "POST", "plantillas/usada/borrar", {"arrastrar": 2, "despliegues": 1})
        c = {(x["a"], x["que"]): (x["n"], x["horas"]) for x in e["lineas"]}
        assert c == {("papelera", "plantilla"): (1, 48), ("papelera", "escritorio"): (2, 48), ("sin_plantilla", "despliegue"): (1, 0)}, c
        assert e["personas"] == 2
        assert sorted(ver(datos, "SELECT objeto FROM papelera WHERE objeto IN('usada','u1','u2')")) == [("u1",), ("u2",), ("usada",)]
        # Sin papelera se va todo, y lo que ya estaba en ella no se podrá recuperar.
        e = await p.borrar("admin", "POST", "plantillas/corta/borrar", {"arrastrar": 1}, espera=5, quedan=1)
        c = cifras(e)
        assert (c[("siempre", "escritorio")], c[("siempre", "punto")], c[("siempre", "tirado")]) == (1, 2, 1), c
        pieza = ver(datos, "SELECT id FROM papelera WHERE objeto='b2'")[0][0]
        await p.pedir("admin", "POST", f"papelera/{pieza}/restaurar", {}, 409)

        # El docente no ve el escritorio de quien no es de sus grupos: número, no nombre.
        e = await p.efecto("docente", "medios/m2")
        (linea,) = [x for x in e["lineas"] if x["a"] == "desconecta"]
        assert (linea["n"], linea["nombres"]) == (2, ["W1"]), linea
        await p.borrar("docente", "DELETE", "medios/m2")
        assert not ver(datos, "SELECT 1 FROM escritorio_medios WHERE medio='m2'")
        e = await p.borrar("docente", "DELETE", "redes/4")
        assert cifras(e) == {("siempre", "red"): 1, ("desconecta", "escritorio"): 2}, e
        assert not ver(datos, "SELECT 1 FROM tarjetas WHERE red=4")
        e = await p.borrar("docente", "DELETE", "practicas/pr2")
        assert cifras(e) == {("siempre", "practica"): 1, ("siempre", "propuesta"): 1, ("queda", "reparto"): 1}, e
        assert ver(datos, "SELECT 1 FROM practica_repartos WHERE id='r2'")
        e = await p.borrar("docente", "DELETE", "repartos/r2")
        assert cifras(e) == {("siempre", "reparto"): 1, ("siempre", "resultado"): 2, ("siempre", "nota"): 1} and e["personas"] == 3, e

        # Corte a mitad de un despliegue: queda pedido y sin hacer; al volver se termina como se anunció.
        e = await p.efecto("admin", "despliegues/d2")
        c = {(x["a"], x["que"]): (x["n"], x["horas"]) for x in e["lineas"]}
        assert c == {("papelera", "escritorio"): (2, 48), ("siempre", "escritorio"): (1, 0), ("siempre", "punto"): (1, 0)}, c
        antes = foto(datos)
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            db.execute("UPDATE despliegues SET borrando=1,borra=1 WHERE id='d2'")
        async with rust(datos):
            await asyncio.sleep(5)
        despues = foto(datos)
        assert not ver(datos, "SELECT 1 FROM despliegues WHERE id='d2'")
        assert antes["escritorio"] - despues["escritorio"] == {"w3"} and len(antes["punto"] - despues["punto"]) == 1
        assert ver(datos, "SELECT estado FROM escritorios WHERE id IN('w1','w2')") == [("papelera",), ("papelera",)]
        # Sin decir lo que se ha visto se borra como siempre.
        await p.pedir("docente", "DELETE", "medios/nada", cod=404)
    print("Efecto de los borrados: bien")

asyncio.run(main())
