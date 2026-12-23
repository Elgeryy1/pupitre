"""Compara la parte «windows» (4 rutas, montaje del CD y estado) frente a Python."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import ssl
import subprocess
import tempfile
import unittest.mock as mock

import aiohttp
from aiohttp import web as aweb
from aula_solo import apuntar
from pruebas import test_equipos as doble
from solo_base import Falso, ROLES, igual, portales, registro, rust
from vdi import windows as pywin
from vdi.partes import equipos as pyequipos

apuntar(pyequipos.Modulo, "equipos")

EXE = b"MZ controladores de prueba para paridad" * 200
HUELLA = hashlib.sha256(EXE).hexdigest()


def preparar(a):
    a.equipos.t = doble.Almacen(a.equipos.m)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    for i, nombre, dueno, creador, so, estado, paso in (
        ("w_parado", "Win Parado", 4, 4, "win11", "apagado", ""),
        ("w_docente", "Win Docente", 4, 3, "win10", "apagado", "avisado"),
        ("w_vivo", "Win Vivo", 3, 3, "winserver", "listo", "preparado"),
        ("w_arranca", "Win Arranca", 3, 3, "win11", "arrancando", ""),
        ("l_parado", "Linux Parado", 4, 4, "linux", "apagado", ""),
    ):
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,windows)
               VALUES(?,?,?,?,'sin-plantilla',?,?,4096,2,'aislada',?,10,?,?)""",
            i, nombre, dueno, creador, i, "vdi-" + i, estado, so, paso,
        )
    for n in range(1, 5):
        a.hacer(
            """INSERT INTO medios(id,nombre,tipo,volumen,estado,dueno,creado,tocado)
               VALUES(?,?,'iso',?,'listo',1,?,?)""",
            f"m{n}", f"Medio {n}", f"vdi-medio-m{n}.iso", n, 1000,
        )
    # w_lleno ya tiene 4 medios conectados
    a.hacer(
        """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,windows)
           VALUES('w_lleno','Win Lleno',1,1,'sin-plantilla','w_lleno','vdi-w_lleno',4096,2,'aislada','apagado',10,'win11','')"""
    )
    for n in range(1, 5):
        a.hacer("INSERT INTO escritorio_medios VALUES('w_lleno',?,?)", f"m{n}", n - 1)


def cert_local(carpeta: Path):
    ca_k, ca_c = carpeta / "ca.key", carpeta / "ca.crt"
    srv_k, srv_r, srv_c = carpeta / "srv.key", carpeta / "srv.csr", carpeta / "srv.crt"
    ext = carpeta / "ext.cnf"
    ext.write_text("subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n")
    for cmd in (
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_k), "-out", str(ca_c), "-days", "1", "-subj", "/CN=TestCA", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign"],
        ["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(srv_k), "-out", str(srv_r), "-subj", "/CN=127.0.0.1"],
        ["openssl", "x509", "-req", "-in", str(srv_r), "-CA", str(ca_c), "-CAkey", str(ca_k), "-CAcreateserial", "-out", str(srv_c), "-days", "1", "-extfile", str(ext)],
    ):
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return ca_c, srv_c, srv_k


async def put_bin(cliente, url, sesiones, rol, datos):
    h = {"Origin": url}
    if rol:
        h["Cookie"] = "vdi_sesion=" + sesiones[rol]
    async with cliente.put(url + "/api/windows/controladores", headers=h, data=datos) as r:
        return r.status, await r.json()


async def principal():
    m = Falso()
    for i in ("w_parado", "w_docente", "w_vivo", "w_arranca", "l_parado", "w_lleno"):
        m.nuevo("vdi-" + i)
    m.vivos.add("w_vivo")

    # 1. Paridad de PUT /api/windows/controladores, GET /api/windows/{id}, POST /api/windows/{id}/cd y GET /api/estado
    with tempfile.TemporaryDirectory() as tmp:
        ca_cert, cert, clave = cert_local(Path(tmp))
        servir = {"modo": "ok", "pausa": None}

        async def handler(request):
            if servir["pausa"]:
                await servir["pausa"].wait()
            if servir["modo"] == "404":
                return aweb.Response(status=404, text="no")
            if servir["modo"] == "malo":
                return aweb.Response(body=b"otro contenido", content_type="application/octet-stream")
            return aweb.Response(body=EXE, content_type="application/octet-stream")

        srv_app = aweb.Application()
        srv_app.router.add_get("/virtio-win-guest-tools.exe", handler)
        runner = aweb.AppRunner(srv_app)
        await runner.setup()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(clave))
        site = aweb.TCPSite(runner, "127.0.0.1", 0, ssl_context=ctx)
        await site.start()
        puerto_https = site._server.sockets[0].getsockname()[1]

        try:
            cfg_win = dict(pywin.CONTROLADORES, tam=len(EXE), huella=HUELLA, url="https://127.0.0.1/virtio-win-guest-tools.exe")
            os.environ["VDI_PRUEBA_WINDOWS"] = json.dumps({
                "tam": len(EXE),
                "huella": HUELLA,
                "url": "https://127.0.0.1/virtio-win-guest-tools.exe",
                "ca": str(ca_cert),
                "puerto": puerto_https,
            })

            with mock.patch.object(pywin, "CONTROLADORES", cfg_win):
                async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
                    async with portales(preparar, m) as (a, original, datos, sesiones):
                        async with rust(datos) as base:
                            # Permisos sin sesión y por rol en las 4 rutas
                            for rol in (None, "alumno", "docente", "gestor"):
                                esperado = 401 if rol is None else 403
                                await igual(cliente, original, base, sesiones, rol, "POST", "windows/controladores", {}, esperado)
                                assert await put_bin(cliente, original, sesiones, rol, EXE) == await put_bin(cliente, base, sesiones, rol, EXE)
                                assert (await put_bin(cliente, base, sesiones, rol, EXE))[0] == esperado

                            # GET /api/windows/{id} antes de subir CD
                            await igual(cliente, original, base, sesiones, None, "GET", "windows/w_parado", estado=401)
                            await igual(cliente, original, base, sesiones, "alumno", "GET", "windows/w_parado", estado=200)
                            await igual(cliente, original, base, sesiones, "alumno", "GET", "windows/w_docente", estado=403)
                            await igual(cliente, original, base, sesiones, "docente", "GET", "windows/w_docente", estado=200)
                            await igual(cliente, original, base, sesiones, "admin", "GET", "windows/w_vivo", estado=200)
                            await igual(cliente, original, base, sesiones, "alumno", "GET", "windows/l_parado", estado=404)
                            await igual(cliente, original, base, sesiones, "admin", "GET", "windows/noexiste", estado=404)

                            # HEAD /api/windows/{id}
                            for url in (original, base):
                                async with cliente.head(url + "/api/windows/w_parado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]}) as r:
                                    assert r.status == 200

                            # POST /api/windows/{id}/cd sin CD aún -> 409; linux -> 400; vivo/ocupado -> 409; alumno sin creador -> 403
                            await igual(cliente, original, base, sesiones, None, "POST", "windows/w_parado/cd", {}, 401)
                            await igual(cliente, original, base, sesiones, "alumno", "POST", "windows/w_docente/cd", {}, 403)
                            await igual(cliente, original, base, sesiones, "alumno", "POST", "windows/l_parado/cd", {}, 400)
                            await igual(cliente, original, base, sesiones, "admin", "POST", "windows/w_arranca/cd", {}, 409)
                            await igual(cliente, original, base, sesiones, "admin", "POST", "windows/w_vivo/cd", {}, 409)
                            await igual(cliente, original, base, sesiones, "alumno", "POST", "windows/w_parado/cd", {}, 409)

                            # PUT con archivo incorrecto (corto, largo, alterado) -> 415 sin dejar restos
                            for malo in (EXE[:-1], EXE + b"x", b"x" + EXE[1:]):
                                py_r = await put_bin(cliente, original, sesiones, "admin", malo)
                                rs_r = await put_bin(cliente, base, sesiones, "admin", malo)
                                assert py_r == rs_r and py_r[0] == 415, (py_r, rs_r)
                            win_dir = datos / "windows"
                            assert not win_dir.exists() or list(win_dir.iterdir()) == []

                            # PUT correcto -> 200 y monta CD
                            py_ok = await put_bin(cliente, original, sesiones, "admin", EXE)
                            rs_ok = await put_bin(cliente, base, sesiones, "admin", EXE)
                            assert py_ok == rs_ok == (200, {"ok": True}), (py_ok, rs_ok)

                            # Verificar estado de windows en GET /api/estado para todos los roles
                            for rol in ROLES:
                                async with cliente.get(original + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones[rol]}) as rp, \
                                           cliente.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones[rol]}) as rr:
                                    ep, er = await rp.json(), await rr.json()
                                    assert ep["windows"] == er["windows"], (rol, ep["windows"], er["windows"])
                                    mw_p = {e["id"]: e.get("windows") for e in ep["escritorios"]}
                                    mw_r = {e["id"]: e.get("windows") for e in er["escritorios"]}
                                    assert mw_p == mw_r, (rol, mw_p, mw_r)

                            # POST /api/windows/{id}/cd ahora funciona (y es idempotente)
                            await igual(cliente, original, base, sesiones, "alumno", "POST", "windows/w_parado/cd", {}, 200)
                            await igual(cliente, original, base, sesiones, "alumno", "POST", "windows/w_parado/cd", {}, 200)
                            ver_con = await igual(cliente, original, base, sesiones, "alumno", "GET", "windows/w_parado", estado=200)
                            assert ver_con == {"paso": "", "cd": True}

                            # Con 4 medios ya conectados -> 409
                            await igual(cliente, original, base, sesiones, "admin", "POST", "windows/w_lleno/cd", {}, 409)

                            # POST /api/windows/controladores cuando el archivo ya existe -> 202 (no duplica CD)
                            await igual(cliente, original, base, sesiones, "admin", "POST", "windows/controladores", {}, 202)
                            await asyncio.sleep(0.15)

                        # Comprobar base SQLite y huella exacta del ISO montado (idéntica a Python!)
                        iso_esperada = pywin.imagen(EXE)
                        huella_esperada = hashlib.sha256(iso_esperada).hexdigest()
                        with closing(sqlite3.connect(datos / "portal.db")) as db:
                            assert registro(a.db) == registro(db)
                            aj = json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='windows_cd'").fetchone()[0])
                            assert aj["huella"] == huella_esperada, (aj["huella"], huella_esperada)
                            cd_id = aj["medio"]
                            m_row = db.execute("SELECT nombre,tipo,tam,recibido,estado,archivo FROM medios WHERE id=?", (cd_id,)).fetchone()
                            assert m_row == ("Preparar este Windows", "iso", len(iso_esperada), len(iso_esperada), "listo", "preparar-windows.iso")
                            comp = db.execute("SELECT con,valor FROM compartido WHERE tipo='medio' AND objeto=?", (cd_id,)).fetchall()
                            assert comp == [("rol", "docente")]
                            # Simular versión anterior del CD cambiando huella en ajustes -> al reiniciar debe rehacer el CD y migrar escritorio_medios
                            db.execute("UPDATE ajustes SET valor=? WHERE clave='windows_cd'", (json.dumps({"medio": cd_id, "huella": "vieja"}),))
                            db.commit()

                        async with rust(datos) as base:
                            ver_tras = await cliente.get(base + "/api/windows/w_parado", headers={"Cookie": "vdi_sesion=" + sesiones["admin"]})
                            assert ver_tras.status == 200 and await ver_tras.json() == {"paso": "", "cd": True}
                        with closing(sqlite3.connect(datos / "portal.db")) as db:
                            aj2 = json.loads(db.execute("SELECT valor FROM ajustes WHERE clave='windows_cd'").fetchone()[0])
                            assert aj2["huella"] == huella_esperada and aj2["medio"] != cd_id
                            assert db.execute("SELECT 1 FROM medios WHERE id=?", (cd_id,)).fetchone() is None
                            assert db.execute("SELECT count(*) FROM sobrantes").fetchone()[0] >= 1

                    # 2. Probar POST /api/windows/controladores con descarga real por HTTPS local (error 404, conflicto 409 y descarga ok)
                    otra = {}

                    def con_otra(a):
                        preparar(a)
                        otra["ficha"] = a.abrir_sesion(1)
                    async with portales(con_otra, m) as (_, _, datos2, sesiones2):
                        async with rust(datos2) as base2:
                            # Si la sesión se cierra mientras llega el archivo, no se guarda
                            u = aiohttp.client.URL(base2)
                            lee, escribe = await asyncio.open_connection(u.host, u.port)
                            escribe.write(f"PUT /api/windows/controladores HTTP/1.1\r\nHost: {u.authority}\r\nOrigin: {base2}\r\nCookie: vdi_sesion={otra['ficha']}\r\nContent-Length: {len(EXE)}\r\n\r\n".encode() + EXE[:100])
                            await escribe.drain()
                            for _ in range(200):
                                if any((datos2 / "windows").glob("*")):
                                    break
                                await asyncio.sleep(0.02)
                            assert any((datos2 / "windows").glob("*"))
                            async with cliente.post(base2 + "/api/salir", headers={"Origin": base2, "Cookie": "vdi_sesion=" + otra["ficha"]}, json={}) as r:
                                assert r.status == 200
                            escribe.write(EXE[100:])
                            linea = await asyncio.wait_for(lee.readline(), 20)
                            escribe.close()
                            assert b" 401 " in linea, linea
                            assert not list((datos2 / "windows").glob("*"))

                            # 2a. Servidor devuelve 404 -> fallo en GET /api/estado
                            servir["modo"] = "404"
                            async with cliente.post(base2 + "/api/windows/controladores", headers={"Origin": base2, "Cookie": "vdi_sesion=" + sesiones2["admin"]}, json={}) as r:
                                assert r.status == 202
                            for _ in range(40):
                                async with cliente.get(base2 + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones2["admin"]}) as r:
                                    w = (await r.json())["windows"]
                                    if not w["bajando"] and w["fallo"]:
                                        break
                                await asyncio.sleep(0.05)
                            assert not w["bajando"] and "404" in w["fallo"] and not w["cd"], w

                            # 2b. Descarga en pausa -> segunda petición devuelve 409
                            servir["modo"] = "ok"
                            servir["pausa"] = asyncio.Event()
                            async with cliente.post(base2 + "/api/windows/controladores", headers={"Origin": base2, "Cookie": "vdi_sesion=" + sesiones2["admin"]}, json={}) as r:
                                assert r.status == 202
                            async with cliente.post(base2 + "/api/windows/controladores", headers={"Origin": base2, "Cookie": "vdi_sesion=" + sesiones2["admin"]}, json={}) as r:
                                assert r.status == 409
                                assert "Ya se están descargando." == (await r.json())["error"]
                            servir["pausa"].set()
                            for _ in range(60):
                                async with cliente.get(base2 + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones2["admin"]}) as r:
                                    w = (await r.json())["windows"]
                                    if not w["bajando"] and w["cd"]:
                                        break
                                await asyncio.sleep(0.05)
                            assert w["cd"] and not w["bajando"] and w["fallo"] == "", w
        finally:
            os.environ.pop("VDI_PRUEBA_WINDOWS", None)
            await runner.cleanup()


asyncio.run(principal())
