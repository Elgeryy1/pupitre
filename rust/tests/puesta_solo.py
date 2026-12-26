"""Un servidor nuevo: la carpeta de datos no existe y Python no ha corrido nunca. Lo que crea Rust es lo que habría creado Python."""
from plazo_arranque import PLAZO_ARRANQUE
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch
import xml.etree.ElementTree as ET

import aiohttp
from aiohttp.test_utils import TestServer
from solo_base import Falso, MARCA, PROPIAS, SUELTOS, arrancar, rust, web

FABRICA = "debian13xfce"
CLAVE = "una clave larga"
UUID = "0a0b0c0d-4444-4222-8333-000000000001"
# Cambian solas con el tiempo
VIVAS = {"muestras", "problemas", "comprobaciones"}


def leer(base):
    """El esquema tal como está escrito y todas las filas."""
    with closing(sqlite3.connect(base)) as db:
        esquema = {(t, n): s for t, n, s in db.execute("SELECT type,name,sql FROM sqlite_master") if not any(n == p or n.startswith((p + "_", "sqlite_autoindex_" + p + "_")) for p in PROPIAS) and not (t in ("index", "trigger") and n in SUELTOS)}
        filas = {n: sorted(map(repr, db.execute(f"SELECT * FROM {n}"))) for t, n in esquema if t == "table" and n not in VIVAS}
        datos = {n: [list(f) for f in db.execute(f"SELECT * FROM {n}")] for t, n in esquema if t == "table" and n not in VIVAS}
        version = [db.execute(f"PRAGMA {p}").fetchone()[0] for p in ("user_version", "page_size", "encoding", "auto_vacuum", "journal_mode")]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",) and not db.execute("PRAGMA foreign_key_check").fetchall()
    return esquema, filas, datos, version


def cambios(a, b):
    """Qué difiere entre dos lecturas de la base, para que el fallo lo diga."""
    return [(n, [x for x in a.get(n, []) if x not in b.get(n, [])][:4], [x for x in b.get(n, []) if x not in a.get(n, [])][:4]) for n in {*a, *b} if a.get(n) != b.get(n)]


def puerto_aparte(base):
    """El conmutador guarda el primer puerto libre desde el 20000, y otra prueba en paralelo se lo puede quedar entre dos
    arranques: entonces el portal hace bien en apuntar otro. Uno que reparta el sistema no se lo disputa nadie."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    cambiar(base, ("UPDATE ajustes SET valor=? WHERE clave='conmutador'", (str(puerto),)))


def sin_azar(datos):
    """Fechas, claves, sesiones y el puerto del conmutador no pueden coincidir."""
    def x(v):
        return "fecha" if isinstance(v, float) and v > 1e9 else v
    res = {n: sorted(repr([x(v) for v in f]) for f in l) for n, l in datos.items()}
    ajustes = {k: x(json.loads(v)) for k, v in datos["ajustes"]}
    for k in ("conmutador", "sello_equipos"):
        if k in ajustes:
            ajustes[k] = type(ajustes[k]).__name__
    res["ajustes"] = ajustes
    for n, col in (("personas", 5), ("sesiones", 0), ("accesos", None)):
        res[n] = [[x(v) for i, v in enumerate(f) if i != col] for f in datos[n]] if col is not None else len(datos[n])
    return res


def cambiar(base, *sql):
    with closing(sqlite3.connect(base)) as db:
        for s in sql:
            db.execute(*s) if isinstance(s, tuple) else db.executescript(s)
        db.commit()


async def una_vez(datos, **entorno):
    """Arranca, espera a que atienda y lo para. Devuelve lo que ha dicho."""
    with patch.dict(os.environ, entorno):
        p = await arrancar(datos)
    try:
        linea = await asyncio.wait_for(p.stdout.readline(), PLAZO_ARRANQUE)
        assert linea.startswith(b"Pupitre en http://"), (linea, await p.stderr.read())
    finally:
        if p.returncode is None:
            p.terminate()
    salida, fallo = await p.communicate()
    return (linea + salida + fallo).decode()


async def rechaza(datos, causa, codigo, **entorno):
    with patch.dict(os.environ, entorno):
        p = await arrancar(datos)
    try:
        salida, fallo = await asyncio.wait_for(p.communicate(), 15)
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()
    assert (p.returncode, salida) == (codigo, b"") and causa in fallo.decode(), (p.returncode, salida, fallo)


async def base_nueva(cliente, t):
    falso = Falso()
    falso.discos.discard(web.BASE)
    app = web.montar(t / "python", falso)
    a = app[web.PORTAL].a
    srv = TestServer(app, host="127.0.0.1")
    await srv.start_server()
    original = str(srv.make_url("/")).rstrip("/")
    datos = t / "no" / "existe" / "rust"
    base, codigo = datos / "portal.db", datos / "codigo-instalacion"
    try:
        dicho = await una_vez(datos)
        clave = codigo.read_text()
        assert clave.strip() not in dicho and "base nueva" in dicho, dicho
        assert [x.stat().st_mode & 0o777 for x in (datos, base, codigo)] == [0o700, 0o600, 0o600]
        assert not [x for x in datos.rglob("*") if x.stat().st_mode & 0o077 or x.name.startswith(".portal")]
        esquema, filas, propios, version = leer(base)
        py = leer(t / "python" / "portal.db")
        assert esquema.keys() == py[0].keys(), esquema.keys() ^ py[0].keys()
        for k in esquema:
            assert esquema[k] == py[0][k], (k, esquema[k], py[0][k])
        assert version == py[3], (version, py[3])
        assert sin_azar(propios) == sin_azar(py[2]), [(n, sin_azar(propios)[n], sin_azar(py[2])[n]) for n in propios if sin_azar(propios)[n] != sin_azar(py[2])[n]]
        cuando = {f[0]: f[-1] for f in propios["recursos"]}
        assert abs(cuando["grafica"] - cuando["memoria"] - 1) < .001
        # Otra vez: no cambia nada, ni una fecha.
        puerto_aparte(base)
        filas = leer(base)[1]
        for _ in range(2):
            assert "base nueva" not in await una_vez(datos)
            otra = leer(base)
            assert otra[:2] == (esquema, filas) and codigo.read_text() == clave, (cambios(filas, otra[1]), cambios(esquema, otra[0]))

        # La primera cuenta, con su código y con uno malo.
        fichas = {}
        async with rust(datos) as url:
            for u, c in ((original, t / "python" / "codigo-instalacion"), (url, codigo)):
                d = dict(codigo="0", usuario="jefa", nombre="Jefa", clave=CLAVE)
                async with cliente.post(u + "/api/configurar", json=d, headers={"Origin": u}) as r:
                    assert r.status == 403
                async with cliente.post(u + "/api/configurar", json=d | {"codigo": c.read_text()}, headers={"Origin": u}) as r:
                    assert r.status == 200, await r.text()
                    fichas[u] = r.cookies["vdi_sesion"].value
                assert not c.exists()
            for ruta in ("yo", "recursos", "personas", "plantillas/sin-plantilla"):
                res = []
                for u in (original, url):
                    async with cliente.get(f"{u}/api/{ruta}", headers={"Cookie": "vdi_sesion=" + fichas[u]}) as r:
                        res.append((r.status, "fecha" if r.status != 200 else sin_fechas(await r.json())))
                assert res[0] == res[1] or res[1][0] == 501, (ruta, res)
        # Si el portal cayó con la cuenta ya creada, el código que quedara se quita.
        codigo.write_text(clave)
        await una_vez(datos)
        assert not codigo.exists()

        # La plantilla de fábrica aparece cuando su disco está. En el simulado lo pone cualquier fila que lo nombre.
        otra = ("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('otra','Otra',?,'lista',0)", (web.BASE,))
        cambiar(base, otra)
        await una_vez(datos)
        falso.discos.add(web.BASE)
        await srv.close()
        a.db.close()
        app = web.montar(t / "python", falso)
        a = app[web.PORTAL].a
        srv = TestServer(app, host="127.0.0.1")
        await srv.start_server()
        cambiar(base, "DELETE FROM plantillas WHERE id='otra'")
        rs, py = sin_azar(leer(base)[2]), sin_azar(leer(t / "python" / "portal.db")[2])
        for n in ("plantillas", "compartido", "reglas", "recursos", "ajustes", "personas", "registro", "categorias"):
            assert rs[n] == py[n], (n, rs[n], py[n])
        assert FABRICA in str(rs["plantillas"])
        # De la imagen anterior a la nueva, una sola vez.
        vieja = web.BASES_DE_ANTES[0]
        cambiar(base, otra, ("UPDATE plantillas SET volumen=? WHERE id=?", (vieja, FABRICA)))
        for _ in range(2):
            await una_vez(datos)
            with closing(sqlite3.connect(base)) as db:
                assert db.execute("SELECT volumen,version FROM plantillas WHERE id=?", (FABRICA,)).fetchone() == (web.BASE, 2)
        cambiar(base, "DELETE FROM plantillas WHERE id='otra'")
        # Lo que administración quita no vuelve a ponerse.
        cambiar(base, "DELETE FROM compartido; DELETE FROM reglas; DELETE FROM recursos")
        await una_vez(datos)
        assert not any(leer(base)[2][n] for n in ("compartido", "reglas", "recursos"))
        definicion(base, t / "python" / "portal.db")
        # Python la abre como suya y no le cambia ninguna tabla.
        antes = leer(base)
        p = web.montar(datos, Falso())[web.PORTAL]
        p.a.db.close()
        assert leer(base) == antes
    finally:
        await srv.close()
        a.db.close()


def sin_fechas(x):
    if isinstance(x, dict):
        return {k: sin_fechas(v) for k, v in x.items() if k not in ("marca", "ahora")}
    if isinstance(x, list):
        return [sin_fechas(v) for v in x]
    return "fecha" if isinstance(x, float) and x > 1e9 else x


def definicion(de_rust, de_python):
    """El XML del primer escritorio, con cada base creada por su programa. Siempre sobre test:///default."""
    fila = ("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) "
            "SELECT 'x','Aula <1> & Ñ',id,?,?,'vdi-x-g1.qcow2',2048,2,'internet','apagado',0 FROM personas", (FABRICA, UUID))
    cambiar(de_rust, fila)
    # Los dos con las cuentas de mentira: el dueño del disco no llega a la definición, y el equipo puede no tener «libvirt-qemu».
    from almacen_libvirt import CUENTAS, abrir_prueba, motor
    r = subprocess.run([sys.argv[1], "motor", "maquinas", str(de_rust), *map(str, CUENTAS)], text=True, capture_output=True, check=True, timeout=30,
                       input="".join(json.dumps(o) + "\n" for o in (["importar", web.BASE, 20], ["disco_desde", web.BASE, "vdi-x-g1.qcow2", 0], ["definir", UUID])))
    salida = [json.loads(l) for l in r.stdout.splitlines()]
    assert all("bien" in x for x in salida), salida
    m = motor.Motor("vdi")
    m._conectar = abrir_prueba
    with patch.object(motor, "POZO", "default-pool"), tempfile.TemporaryDirectory() as t:
        with closing(sqlite3.connect(de_python)) as db, closing(sqlite3.connect(Path(t) / "portal.db")) as copia:
            db.backup(copia)
        cambiar(Path(t) / "portal.db", fila)
        a = web.montar(t, m)[web.PORTAL].a
        try:
            m.importar_plantilla(web.BASE, 20)
            m.disco_desde(web.BASE, "vdi-x-g1.qcow2")
            suyo = ET.tostring(m.definicion(a.escritorio("x")), encoding="unicode")
        finally:
            a.db.close()
    dos = [ET.canonicalize(x, strip_text=True) for x in (suyo, salida[-1]["bien"])]
    assert dos[0] == dos[1] and "backingStore" in dos[0] and "vdi-alumno-" in dos[0], dos


async def con_libvirt(t):
    """El arranque con el controlador de pruebas de libvirt, que empieza vacío."""
    datos = t / "libvirt"
    base = datos / "portal.db"
    uri = {"PUPITRE_LIBVIRT": "test:///default"}
    dicho = await una_vez(datos, **uri)
    assert "No está la plantilla de fábrica" in dicho and "web/novnc" in dicho and "«conmutador»" not in dicho, dicho
    assert (datos / "codigo-instalacion").read_text().strip() not in dicho
    puerto_aparte(base)
    antes = leer(base)
    await una_vez(datos, **uri)
    despues = leer(base)
    assert despues == antes, (cambios(antes[1], despues[1]), cambios(antes[0], despues[0]), antes[3], despues[3])
    # Con ese prefijo, el portal pone en el controlador de pruebas el disco que nombra la fila.
    cambiar(base, ("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('otra','Otra',?,'lista',0)", (web.BASE,)))
    dicho = await una_vez(datos, **uri, VDI_PREFIJO="base")
    assert "plantilla de fábrica" not in dicho, dicho
    with closing(sqlite3.connect(base)) as db:
        assert db.execute("SELECT volumen,estado,version FROM plantillas WHERE id=?", (FABRICA,)).fetchone() == (web.BASE, "lista", 1)
    await rechaza(datos, "No se ha podido preparar libvirt: Nombre de filtro no válido", 1, **uri, VDI_FILTRO="<")


async def negativas(t):
    datos = t / "malo"
    # Sin la ayuda o sin la web no llega a crear nada.
    (t / "paquete" / "web").mkdir(parents=True)
    await rechaza(datos, "PUPITRE_WEB", 1, PUPITRE_WEB=str(t / "no-hay"))
    (t / "paquete" / "web" / "index.html").write_text("x")
    await rechaza(datos, "No se encuentra la ayuda", 78, PUPITRE_WEB=str(t / "paquete" / "web"))
    assert not datos.exists()
    # Aquí hubo un portal y falta su base.
    for n in ("portal.db-wal", "secretos.json", "portadas/x.webp", "tareas/1/a", "videos/v"):
        d = t / ("resto-" + n.replace("/", "-"))
        (d / n).parent.mkdir(parents=True)
        (d / n).write_text("de alguien")
        await rechaza(d, "datos de un portal anterior", 78)
        assert (d / n).read_text() == "de alguien" and not (d / "portal.db").exists() and not (d / "codigo-instalacion").exists()
    # Carpetas vacías y una base a medias de antes no estorban.
    (datos / "portadas").mkdir(parents=True)
    for n in (".portal.db.vacia", ".portal.db.vacia-wal"):
        (datos / n).write_bytes(b"a medias")
    await una_vez(datos)
    assert not list(datos.glob(".portal*"))
    base = datos / "portal.db"
    with web.en_uso(datos):
        await rechaza(datos, "otro portal", 75)
    for sql, causa in (("PRAGMA user_version=6", "versión más nueva"), ("PRAGMA user_version=5; PRAGMA application_id=0", "marca de pruebas")):
        cambiar(base, sql)
        antes = base.read_bytes()
        await rechaza(datos, causa, 78)
        assert base.read_bytes() == antes, sql
    cambiar(base, f"PRAGMA application_id={MARCA}")
    # Un enlace podría llevar a la base de otro portal.
    base.rename(datos / "otra.db")
    base.symlink_to("otra.db")
    await rechaza(datos, "sin enlaces", 1)


async def cortes(t):
    """Matado en cualquier momento del primer arranque, el siguiente lo termina."""
    async def uno(n):
        datos = t / f"corte{n}"
        for vuelta in range(3):
            p = await arrancar(datos)
            await asyncio.sleep(.004 * n + .02 * vuelta)
            if p.returncode is None:
                p.send_signal(signal.SIGKILL)
            await p.communicate()
        await una_vez(datos)
        esquema, _, filas, _ = leer(datos / "portal.db")
        assert len(filas["reglas"]) == 4 and len(filas["recursos"]) == 2, (n, filas["reglas"])
        return esquema
    todos = [await uno(n) for n in range(0, 24, 3)]
    assert all(x == todos[0] for x in todos)


def generar():
    """`puesta_solo.py - esquema` escribe el puesta.sql de esta versión de Python. Hay que rehacerlo al subir ESQUEMA."""
    with tempfile.TemporaryDirectory() as t:
        db = web.montar(t, Falso())[web.PORTAL].a.db
        print("-- La base vacía de Python. No se edita a mano: python3 tests/puesta_solo.py - esquema > src/bin/pupitre/solo/puesta.sql")
        for f in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'nodo%' ORDER BY rowid").fetchall():
            print(f["sql"] + ";")
        for n in [f["name"] for f in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'nodo%' ORDER BY rowid")]:
            cols = [c[1] for c in db.execute(f"PRAGMA table_info({n})")]
            for f in db.execute(f"SELECT {'||\',\'||'.join(f'quote({c})' for c in cols)} x FROM {n}").fetchall():
                print(f"INSERT INTO {n}({','.join(cols)}) VALUES({f['x']});")
        db.close()


async def principal():
    with tempfile.TemporaryDirectory(prefix="pupitre-puesta-") as t:
        t = Path(t)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
            await {"nueva": lambda: base_nueva(c, t), "libvirt": lambda: con_libvirt(t), "negativas": lambda: negativas(t), "cortes": lambda: cortes(t)}[sys.argv[2]]()


if __name__ == "__main__" and sys.argv[2] == "esquema":
    generar()
elif __name__ == "__main__":
    asyncio.run(principal())
