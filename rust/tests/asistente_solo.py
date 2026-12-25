"""Compara la parte «asistente» (8 rutas, claves Bearer, órdenes, peticiones y estado) frente a Python."""
import asyncio
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import threading
import time

import aiohttp
from solo_base import Falso, ROLES, de_la_entrada, igual, portales, registro, rust, sh_de_la_entrada, web
from vdi.partes.examen import FUERA


APPS = []
montar = web.montar


def apuntar(*x):
    APPS.append(montar(*x))
    return APPS[-1]


web.montar = apuntar


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def preparar(a):
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','Otra')")
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    ajena, _ = a.crear_persona("ajena", "Eva Gil", "Z", "alumno", categoria="otra", cifrada="externa$$")
    # Claves API para docente (id=3): lectura, asistente, todo, y segunda clave asistente
    caduca = time.time() + 30 * 86400
    for kid, nombre, permiso, ficha in (
        (10, "Lector", "lectura", "pup_lectura_test_1111"),
        (11, "Claude", "asistente", "pup_asistente_test_2222"),
        (12, "Total", "todo", "pup_todo_test_3333"),
        (13, "OtraIA", "asistente", "pup_otra_test_4444"),
    ):
        a.hacer(
            "INSERT INTO claves_api(id,persona,nombre,huella,final,permiso,creado,caduca) VALUES(?,3,?,?,?,?,?,?)",
            kid, nombre, sha256_hex("api:" + ficha), ficha[-4:], permiso, time.time(), caduca,
        )
    a.hacer(
        "INSERT OR IGNORE INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('debian13xfce','Debian','base-debian13.qcow2','lista',1,1,'{\"so\":\"linux\"}')"
    )
    for eid, nombre, dueno, estado, so in (
        ("e-doc", "Mio", 3, "listo", "linux"),
        ("e-alu", "Alu", 4, "listo", "linux"),
        ("e-off", "Parado", 3, "apagado", "linux"),
        ("e-win", "Win", 3, "listo", "win11"),
        ("e-aje", "Ajeno", ajena, "listo", "linux"),
    ):
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,tocado)
               VALUES(?,?,?,3,'debian13xfce',?,?,1024,1,'aislada',?,10,?,10)""",
            eid, nombre, dueno, eid, "vdi-" + eid, estado, so,
        )
    # Uno de otra categoría en pleno examen, que alcanza por su despliegue, y dos suyos que le han dado
    for did, dueno, visible in (("d-exa", 3, 1), ("d-ocu", 1, 0), ("d-nor", 1, 1)):
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible,restaurable) VALUES(?,?,?,'general',1,?,0)", did, did, dueno, visible)
    for eid, dueno, did in (("e-exa", ajena, "d-exa"), ("e-ocu", 3, "d-ocu"), ("e-nor", 3, "d-nor")):
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,tocado,despliegue)
               VALUES(?,?,?,1,'debian13xfce',?,?,1024,1,'aislada','listo',10,'linux',10,?)""",
            eid, eid, dueno, eid, "vdi-" + eid, did,
        )
    a.hacer("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('x','Final',3,'D','grupo','otra/Z','Z',1,60,?,'{}','curso',1)",
             json.dumps({"red": "todo"} | dict.fromkeys((*FUERA, "otros"), False)))
    a.hacer("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e-exa',?,'Eva',?,'dentro')", ajena, time.time() + 86400)
    a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca) VALUES('pt2','e-exa','Antes','vdi-pt2',1700000000,'manual',1,20,NULL)")
    a.hacer(
        "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca) VALUES('pt1','e-alu','Antes','vdi-pt1',1700000000,'manual',1,20,NULL)"
    )
    a.hacer(
        "INSERT INTO tareas(id,titulo,detalle,carpeta,autor,recoge,estado,creado) VALUES('t1','Apache','Lee esto','Apache',3,1,'borrador',10)"
    )
    a.hacer("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) VALUES('t1','e-alu',4,'Alumno','alumno','A')")
    a.hacer("INSERT INTO tarea_archivos(tarea,ruta,archivo,tamano) VALUES('t1','guia.txt','a1',10)")


class AgenteSimulado:
    """Servidor Unix que habla el protocolo QEMU guest-agent (guest-exec / guest-exec-status)."""

    def __init__(self, ruta: Path, respuesta_fn):
        self.ruta = ruta
        self.respuesta_fn = respuesta_fn
        self.parar = threading.Event()
        self.recibidas = []
        ruta.parent.mkdir(parents=True, exist_ok=True)
        if ruta.exists():
            ruta.unlink()
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(ruta))
        self.srv.listen(4)
        self.srv.settimeout(0.1)
        self.hilo = threading.Thread(target=self._bucle, daemon=True)
        self.hilo.start()

    def _bucle(self):
        pid_seq = 100
        resultados = {}
        while not self.parar.is_set():
            try:
                conn, _ = self.srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                buf = b""
                while not self.parar.is_set():
                    try:
                        chunk = conn.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        linea, buf = buf.split(b"\n", 1)
                        msg = json.loads(linea.decode())
                        op = msg.get("execute")
                        args = msg.get("arguments", {})
                        if op == "guest-sync":
                            resp = {"return": args.get("id")}
                        elif op == "guest-exec":
                            pid_seq += 1
                            sh_de = de_la_entrada if len(args["arg"]) == 4 else sh_de_la_entrada
                            sh_de(args["arg"], args["input-data"])
                            self.recibidas.append(args)
                            resultados[pid_seq] = self.respuesta_fn(args)
                            resp = {"return": {"pid": pid_seq}}
                        elif op == "guest-exec-status":
                            cod, out = resultados.get(args.get("pid"), (0, b""))
                            resp = {
                                "return": {
                                    "exited": True,
                                    "exitcode": cod,
                                    "out-data": base64.b64encode(out).decode(),
                                }
                            }
                        else:
                            resp = {"return": {}}
                        conn.sendall((json.dumps(resp) + "\n").encode())

    def cerrar(self):
        self.parar.set()
        self.srv.close()
        self.hilo.join(timeout=2)
        if self.ruta.exists():
            self.ruta.unlink()


async def api_req(cliente, url, metodo, ruta, ficha=None, sesion=None, datos=None):
    h = {}
    if ficha:
        h["Authorization"] = "Bearer " + ficha
    elif sesion:
        h["Cookie"] = "vdi_sesion=" + sesion
        h["Origin"] = url
    else:
        h["Origin"] = url
    async with cliente.request(metodo, url + "/api/" + ruta, headers=h, json=datos) as r:
        ct = r.headers.get("Content-Type", "")
        body = await r.json() if "json" in ct else await r.read()
        return r.status, ct, body


async def principal():
    m = Falso()
    for d in ("base-debian13.qcow2", "vdi-e-doc", "vdi-e-alu", "vdi-e-off", "vdi-e-win", "vdi-e-aje", "vdi-pt1", "vdi-e-exa", "vdi-e-ocu", "vdi-e-nor", "vdi-pt2"):
        m.nuevo(d)
    for u in ("e-doc", "e-alu", "e-win", "e-aje", "e-exa", "e-ocu", "e-nor"):
        m.vivos.add(u)

    k_lec = "pup_lectura_test_1111"
    k_asi = "pup_asistente_test_2222"
    k_tod = "pup_todo_test_3333"
    k_otr = "pup_otra_test_4444"

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(preparar, m) as (a, original, datos, sesiones):
            async with rust(datos) as base:
                # 1. Permisos sin sesión y alumno en las 8 rutas
                rutas_8 = (
                    ("GET", "asistente", None),
                    ("GET", "asistente/pupitre_mcp.py", None),
                    ("GET", "escritorios/e-doc/captura", None),
                    ("POST", "ordenes/e-doc", {"orden": "ls"}),
                    ("POST", "asistente/peticiones", {"accion": "apagar", "escritorios": ["e-doc"]}),
                    ("GET", "asistente/peticiones/noexiste", None),
                    ("POST", "asistente/peticiones/noexiste/aprobar", {}),
                    ("DELETE", "asistente/permisos/e-doc", None),
                )
                for rol in (None, "alumno"):
                    esp = 401 if rol is None else 403
                    for met, rut, body in rutas_8:
                        await igual(cliente, original, base, sesiones, rol, met, rut, body, esp)

                # 2. GET /api/asistente (con sesión y con cada clave Bearer)
                f_ses = await igual(cliente, original, base, sesiones, "docente", "GET", "asistente", estado=200)
                assert f_ses["clave"] is None and f_ses["usuario"] == "docente"
                for k in (k_lec, k_asi, k_tod):
                    py_r = await api_req(cliente, original, "GET", "asistente", ficha=k)
                    rs_r = await api_req(cliente, base, "GET", "asistente", ficha=k)
                    assert py_r[:1] == rs_r[:1] == (200,) and py_r[2] == rs_r[2], (k, py_r, rs_r)

                # 3. GET /api/asistente/pupitre_mcp.py (byte a byte idéntico a Python)
                async with cliente.get(original + "/api/asistente/pupitre_mcp.py", headers={"Cookie": "vdi_sesion=" + sesiones["docente"]}) as rp, \
                           cliente.get(base + "/api/asistente/pupitre_mcp.py", headers={"Cookie": "vdi_sesion=" + sesiones["docente"]}) as rr:
                    assert rp.status == rr.status == 200
                    assert rp.headers["Content-Type"] == rr.headers["Content-Type"] == "text/x-python; charset=utf-8"
                    assert rp.headers["Content-Disposition"] == rr.headers["Content-Disposition"] == 'attachment; filename="pupitre_mcp.py"'
                    bp, br = await rp.read(), await rr.read()
                    assert bp == br and b"MCPServer" in br
                # Clave lectura/asistente -> 403; todo -> 200
                for k, esp in ((k_lec, 403), (k_asi, 403), (k_tod, 200)):
                    py_r = await api_req(cliente, original, "GET", "asistente/pupitre_mcp.py", ficha=k)
                    rs_r = await api_req(cliente, base, "GET", "asistente/pupitre_mcp.py", ficha=k)
                    assert py_r[0] == rs_r[0] == esp

                # 4. GET /api/escritorios/{id}/captura
                await igual(cliente, original, base, sesiones, "docente", "GET", "escritorios/e-off/captura", estado=409)
                await igual(cliente, original, base, sesiones, "docente", "GET", "escritorios/e-aje/captura", estado=404)
                for hdr in ({"Cookie": "vdi_sesion=" + sesiones["docente"]}, {"Authorization": "Bearer " + k_lec}):
                    async with cliente.get(original + "/api/escritorios/e-alu/captura", headers=hdr) as rp, \
                               cliente.get(base + "/api/escritorios/e-alu/captura", headers=hdr) as rr:
                        assert rp.status == rr.status == 200
                        assert rr.content_type == "image/jpeg" and rr.headers["Cache-Control"] == "no-store"
                        assert len(await rr.read()) > 0

                next(x for x in APPS if x[web.PORTAL].a is a)[web.PORTAL].por_nombre["examen"].cargar()     # Python los tiene en memoria
                # Ni en un examen ni en lo que le han dado sin dejarle: cada acción pasa por las mismas reglas que en el portal
                await igual(cliente, original, base, sesiones, "docente", "GET", "escritorios/e-ocu/captura", estado=404)
                for datos_p, esp in (
                    ({"accion": "restaurar", "escritorios": ["e-exa"]}, 409),
                    ({"accion": "eliminar", "escritorios": ["e-doc", "e-exa"]}, 409),
                    ({"accion": "volver", "escritorio": "e-exa", "punto": "pt2"}, 409),
                    ({"accion": "restaurar", "escritorios": ["e-nor"]}, 403),
                    ({"accion": "eliminar", "escritorios": ["e-nor"]}, 403),
                    ({"accion": "apagar", "escritorios": ["e-ocu"]}, 404),
                    ({"accion": "ordenes", "escritorio": "e-ocu"}, 404),
                ):
                    py_r = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos=datos_p)
                    rs_r = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos=datos_p)
                    assert (py_r[0], py_r[2]) == (rs_r[0], rs_r[2]) and py_r[0] == esp, (datos_p, py_r, rs_r)

                # 5. POST /api/ordenes/{id}: validaciones, falta_permiso y ejecución por agente simulado
                for malo in ({}, {"orden": ""}, {"orden": "   "}, {"orden": 5}, {"orden": "a\0b"}, {"orden": "x" * 4001},
                             {"orden": "ls", "segundos": 0}, {"orden": "ls", "segundos": 121}, {"orden": "ls", "segundos": "9"}, {"orden": "ls", "segundos": True}):
                    py_r = await api_req(cliente, original, "POST", "ordenes/e-doc", ficha=k_asi, datos=malo)
                    rs_r = await api_req(cliente, base, "POST", "ordenes/e-doc", ficha=k_asi, datos=malo)
                    assert (py_r[0], py_r[2]) == (rs_r[0], rs_r[2]) and py_r[0] == 400, (malo, py_r, rs_r)

                # Clave lectura -> 403; ajeno -> 404; otro alumno sin permiso -> 403 con falta_permiso; parado -> 409; Windows sin root -> 409
                for rut, k, datos_o, esp in (
                    ("ordenes/e-doc", k_lec, {"orden": "ls"}, 403),
                    ("ordenes/e-aje", k_asi, {"orden": "ls"}, 404),
                    ("ordenes/e-alu", k_asi, {"orden": "ls"}, 403),
                    ("ordenes/e-off", k_asi, {"orden": "ls"}, 409),
                    ("ordenes/e-win", k_asi, {"orden": "dir"}, 409),
                ):
                    py_r = await api_req(cliente, original, "POST", rut, ficha=k, datos=datos_o)
                    rs_r = await api_req(cliente, base, "POST", rut, ficha=k, datos=datos_o)
                    assert (py_r[0], py_r[2]) == (rs_r[0], rs_r[2]) and py_r[0] == esp, (rut, py_r, rs_r)
                assert (await api_req(cliente, base, "POST", "ordenes/e-alu", ficha=k_asi, datos={"orden": "ls"}))[2]["falta_permiso"] == "e-alu"

                # Ejecutar orden real contra el agente simulado Unix en Rust
                modo_ag = {"cod": 3, "out": b"hola\n"}
                ag_doc = AgenteSimulado(datos / "agentes" / "e-doc", lambda _: (modo_ag["cod"], modo_ag["out"]))
                ag_alu = AgenteSimulado(datos / "agentes" / "e-alu", lambda _: (0, b"ok-alu\n"))
                try:
                    st, _, body = await api_req(cliente, base, "POST", "ordenes/e-doc", ficha=k_asi, datos={"orden": "echo 'a'\n echo b", "root": True, "segundos": 7})
                    assert st == 200 and body == {"codigo": 3, "salida": "hola\n", "a_medias": False, "recortada": False}, (st, body)
                    # Salida >= 16000 bytes -> recortada
                    modo_ag["cod"], modo_ag["out"] = 0, b"A" * 8000 + b"B" * 8000
                    st, _, body = await api_req(cliente, base, "POST", "ordenes/e-doc", ficha=k_asi, datos={"orden": "seq 1 99999"})
                    assert st == 200 and body["recortada"] is True and "[… falta un trozo …]" in body["salida"]
                    # Código 125 vacío -> 409
                    modo_ag["cod"], modo_ag["out"] = 125, b""
                    st, _, body = await api_req(cliente, base, "POST", "ordenes/e-doc", ficha=k_asi, datos={"orden": "whoami"})
                    assert st == 409 and "root" in body["error"]
                    # Sin agente -> 504
                    st, _, _ = await api_req(cliente, base, "POST", "ordenes/e-win", ficha=k_asi, datos={"orden": "dir", "root": True})
                    assert st == 504

                    # 6. Peticiones: ordenes + aprobación en persona + permiso + retirada
                    # Con sesión directa -> 400
                    await igual(cliente, original, base, sesiones, "docente", "POST", "asistente/peticiones", {"accion": "ordenes", "escritorio": "e-alu"}, 400)
                    # Validaciones de accion
                    for malo in ({"accion": "otra"}, {"accion": None}, {"accion": "ordenes", "escritorio": "e-alu", "minutos": 4}, {"accion": "ordenes", "escritorio": "e-alu", "minutos": 61}):
                        py_r = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos=malo)
                        rs_r = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos=malo)
                        assert (py_r[0], py_r[2]) == (rs_r[0], rs_r[2]) and py_r[0] == 400

                    # Crear petición ordenes en ambos y comparar campos deterministas
                    py_s, _, py_p = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "ordenes", "escritorio": "e-alu", "minutos": 5})
                    rs_s, _, rs_p = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "ordenes", "escritorio": "e-alu", "minutos": 5})
                    assert py_s == rs_s == 201
                    for k_campo in ("accion", "titulo", "consecuencia", "afecta", "clave", "estado", "resultado"):
                        assert py_p[k_campo] == rs_p[k_campo], (k_campo, py_p, rs_p)

                    # GET /api/estado muestra peticiones_ia para sesión docente y NO para clave API ni alumno
                    async with cliente.get(base + "/api/estado", headers={"Cookie": "vdi_sesion=" + sesiones["docente"]}) as r:
                        est_d = await r.json()
                        assert [x["id"] for x in est_d["peticiones_ia"]] == [rs_p["id"]]
                    async with cliente.get(base + "/api/estado", headers={"Authorization": "Bearer " + k_asi}) as r:
                        assert "peticiones_ia" not in (await r.json())

                    # Ni la clave que pidió ni otra clave todo pueden aprobar (403); otra clave no la ve (404); admin no puede aprobarla (404)
                    for k in (k_asi, k_tod):
                        assert (await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_p['id']}/aprobar", ficha=k, datos={}))[0] == 403
                    assert (await api_req(cliente, base, "GET", f"asistente/peticiones/{rs_p['id']}", ficha=k_otr))[0] == 404
                    assert (await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_p['id']}/aprobar", sesion=sesiones["admin"], datos={}))[0] == 404
                    assert (await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_p['id']}/inventada", sesion=sesiones["docente"], datos={}))[0] == 404

                    # Aprobar en ambos
                    py_a = await api_req(cliente, original, "POST", f"asistente/peticiones/{py_p['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    rs_a = await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_p['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    assert py_a[0] == rs_a[0] == 200 and rs_a[2]["ok"] is True
                    # Repetir -> 409
                    assert (await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_p['id']}/aprobar", sesion=sesiones["docente"], datos={}))[0] == 409
                    # GET estado de petición -> hecha
                    assert (await api_req(cliente, base, "GET", f"asistente/peticiones/{rs_p['id']}", ficha=k_asi))[2]["estado"] == "hecha"

                    # Ahora k_asi PUEDE ejecutar órdenes en e-alu, pero k_otr NO
                    st, _, body = await api_req(cliente, base, "POST", "ordenes/e-alu", ficha=k_asi, datos={"orden": "ls"})
                    assert st == 200 and body["salida"] == "ok-alu\n"
                    assert (await api_req(cliente, base, "POST", "ordenes/e-alu", ficha=k_otr, datos={"orden": "ls"}))[0] == 403

                    # Retirar permiso: 403 con clave, 200 con sesión -> k_asi vuelve a recibir 403
                    assert (await api_req(cliente, base, "DELETE", "asistente/permisos/e-alu", ficha=k_asi))[0] == 403
                    assert (await api_req(cliente, base, "DELETE", "asistente/permisos/e-alu", sesion=sesiones["docente"]))[0] == 200
                    assert (await api_req(cliente, base, "POST", "ordenes/e-alu", ficha=k_asi, datos={"orden": "ls"}))[0] == 403

                    # 7. Varios (grupo, rechazar, aprobar apagar, volver, repartir, clase)
                    for g in ("general/Z", "general/", "otra/A", 5):
                        py_r = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "apagar", "grupo": g})
                        rs_r = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "apagar", "grupo": g})
                        assert (py_r[0], py_r[2]) == (rs_r[0], rs_r[2]) and py_r[0] == 404

                    # Apagar por grupo general/A -> afecta a Alumno: Alu
                    py_s, _, py_v = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "apagar", "grupo": "general/A"})
                    rs_s, _, rs_v = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "apagar", "grupo": "general/A"})
                    assert py_s == rs_s == 201
                    for k_campo in ("accion", "titulo", "consecuencia", "afecta"):
                        assert py_v[k_campo] == rs_v[k_campo], (k_campo, py_v, rs_v)
                    # Rechazar
                    assert (await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_v['id']}/rechazar", sesion=sesiones["docente"], datos={}))[0] == 200
                    assert (await api_req(cliente, base, "GET", f"asistente/peticiones/{rs_v['id']}", ficha=k_asi))[2]["estado"] == "rechazada"
                    # Volver a pedir y aprobar apagar
                    _, _, rs_v2 = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "apagar", "grupo": "general/A"})
                    ap_s, _, ap_b = await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_v2['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    assert ap_s == 200 and ap_b == {"ok": True, "resultado": {"hechos": 1, "fallos": []}}, (ap_s, ap_b)

                    # Volver a punto pt1
                    py_s, _, py_pt = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "volver", "escritorio": "e-alu", "punto": "pt1"})
                    rs_s, _, rs_pt = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "volver", "escritorio": "e-alu", "punto": "pt1"})
                    assert py_s == rs_s == 201
                    for k_campo in ("accion", "titulo", "afecta"):
                        assert py_pt[k_campo] == rs_pt[k_campo], (k_campo, py_pt, rs_pt)
                    ap_s, _, ap_b = await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_pt['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    assert ap_s == 200 and ap_b == {"ok": True, "resultado": {"hechos": 1}}, (ap_s, ap_b)

                    # Repartir tarea t1
                    py_s, _, py_t = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "repartir", "tarea": "t1"})
                    rs_s, _, rs_t = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "repartir", "tarea": "t1"})
                    assert py_s == rs_s == 201
                    for k_campo in ("accion", "titulo", "consecuencia", "afecta"):
                        assert py_t[k_campo] == rs_t[k_campo], (k_campo, py_t, rs_t)
                    ap_s, _, ap_b = await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_t['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    assert ap_s == 200 and ap_b == {"ok": True, "resultado": {"tarea": "t1", "personas": 1}}, (ap_s, ap_b)
                    # Repartir ya activa -> 409
                    assert (await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "repartir", "tarea": "t1"}))[0] == 409

                    # Clase: paridad de titulo/consecuencia/afecta y contraseñas ocultas para la clave
                    d_cl = {"accion": "clase", "grupo": "A", "plantilla": "debian13xfce", "ram": 1024, "cpu": 1, "red": "internet", "nombres": ["Alumno", "Nuria Sol"]}
                    py_s, _, py_cl = await api_req(cliente, original, "POST", "asistente/peticiones", ficha=k_asi, datos=d_cl)
                    rs_s, _, rs_cl = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos=d_cl)
                    assert py_s == rs_s == 201
                    for k_campo in ("accion", "titulo", "consecuencia", "afecta"):
                        assert py_cl[k_campo] == rs_cl[k_campo], (k_campo, py_cl, rs_cl)
                    ap_s, _, ap_b = await api_req(cliente, base, "POST", f"asistente/peticiones/{rs_cl['id']}/aprobar", sesion=sesiones["docente"], datos={})
                    assert ap_s == 200 and ap_b["resultado"]["cuentas_nuevas"] == 1
                    clave_nuria = next(p["clave"] for p in ap_b["personas"] if p["clave"])
                    # La contraseña NO aparece en GET /api/asistente/peticiones/{n}
                    ver_cl = (await api_req(cliente, base, "GET", f"asistente/peticiones/{rs_cl['id']}", ficha=k_asi))[2]
                    assert clave_nuria not in json.dumps(ver_cl) and ver_cl["resultado"]["cuentas_nuevas"] == 1

                    # Tope de 5 peticiones pendientes -> la 6.ª devuelve 429
                    for _ in range(5):
                        st, _, _ = await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "eliminar", "escritorios": ["e-doc"]})
                        assert st == 201
                    assert (await api_req(cliente, base, "POST", "asistente/peticiones", ficha=k_asi, datos={"accion": "eliminar", "escritorios": ["e-doc"]}))[0] == 429
                finally:
                    ag_doc.cerrar()
                    ag_alu.cerrar()

            with closing(sqlite3.connect(datos / "portal.db")) as db:
                # Verificar mensaje al alumno por el permiso y llave apuntada en registro sin contraseñas
                msgs = db.execute("SELECT texto FROM mensajes WHERE persona=4").fetchall()
                assert any("Mi asistente de IA puede trabajar" in m[0] for m in msgs), msgs
                regs = registro(db)
                assert any(r[5] == "Claude (…2222)" and "Ejecuta en «Mio»" in r[1] for r in regs), regs
                assert clave_nuria not in json.dumps(regs)


asyncio.run(principal())
