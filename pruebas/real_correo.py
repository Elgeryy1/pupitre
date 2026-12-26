"""Prueba real del correo: el portal contra un servidor SMTP de verdad (aiosmtpd) que solo escucha en 127.0.0.1.

Manda los nueve correos de Pupitre sin cifrar, con STARTTLS y con TLS directo, con y sin contraseña, y después lo hace
contra un servidor que no existe, calla, rechaza la clave o al destinatario, contesta 4xx, corta a mitad o tiene un
certificado que no vale. La prueba de ajustes por dentro ya la cubre «rust/tests/correo_smtp.py»; aquí está lo demás.

No usa escritorios: motor simulado. Necesita openssl, aiohttp y aiosmtpd (no va en requisitos.txt) y el portal compilado.
Uso: python pruebas/real_correo.py rust/target/debug/pupitre [llegan] [noexiste calla clave rcpt 4xx corta cert]"""
import asyncio
from contextlib import closing
from email import policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rust/tests"))
import aiohttp
from solo_base import portales, rust                                    # borra las VDI_* al cargarse
os.environ["VDI_PRUEBA_CUIDADO_MS"] = "200"
os.environ["VDI_PRUEBA_PRISA"] = "1"
from correo_smtp import certificado
from recursos import con_f, inicio
from vdi.almacen import cifrar
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

CLAVE, USUARIO, SITIO = "clave-SMTP-ficticia-ñ1", "cuenta-ficticia", "https://portal.test"
DE, ENTRADA = "pupitre@centro.test", "Clave-de-prueba-1"
# Asunto y a quién llega cada uno.
TODOS = {"Prueba de Pupitre": "admin", "Pupitre: aviso de prueba": "admin", "Correo obligatorio en Pupitre": "admin",
         "Contraseña nueva en Pupitre": "docente", "Confirma tu correo en Pupitre": "nueva", "Pupitre: tienes un aviso": "alumno",
         "Pupitre: 2 problemas en el servidor": "admin", "Escritorios sin usar en Pupitre": "alumno",
         "Pupitre: aviso sobre tu reserva": "alumno"}
# Los que el portal manda solo y vuelve a intentar.
SOLOS = ["Escritorios sin usar en Pupitre", "Pupitre: 2 problemas en el servidor", "Pupitre: tienes un aviso"]
CONEXION = "El servidor de correo no responde, o su certificado no es válido."
CUENTA = "El servidor de correo no acepta el usuario o la contraseña."
MENSAJE = "El servidor de correo no ha aceptado el mensaje."
FALLOS = {"noexiste": CONEXION, "calla": CONEXION, "clave": CUENTA, "rcpt": MENSAJE, "4xx": MENSAJE, "corta": CONEXION, "cert": CONEXION}


def libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Buzon:
    def __init__(self):
        self.cartas, self.rcpt, self.data = [], None, None

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if self.rcpt:
            return self.rcpt
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        if self.data:
            return self.data
        self.cartas.append((list(envelope.rcpt_tos), envelope.content, session.ssl is not None))
        return "250 OK"


class Mudo:
    """calla: acepta la conexión y no dice nada. corta: se queda el mensaje y cierra sin contestar."""
    def __init__(self, modo):
        self.modo, self.intentos, self.cartas, self.quietos = modo, 0, [], []

    async def abrir(self):
        self.s = await asyncio.start_server(self.uno, "127.0.0.1", 0)
        self.port = self.s.sockets[0].getsockname()[1]

    async def uno(self, r, w):
        self.intentos += 1
        if self.modo == "calla":
            self.quietos.append(w)
            return
        para = []
        w.write(b"220 x\r\n")
        while linea := await r.readline():
            orden = linea[:4].upper()
            if orden == b"RCPT":
                para.append(linea.decode().partition("<")[2].partition(">")[0])
            if orden == b"DATA":
                w.write(b"354 sigue\r\n")
                cuerpo = b""
                while (x := await r.readline()) not in (b".\r\n", b""):
                    cuerpo += x
                self.cartas.append((para, cuerpo, False))
                break
            w.write(b"221 adios\r\n" if orden == b"QUIT" else b"250 bien\r\n")
        w.close()


def autentica(server, session, envelope, mechanism, auth_data):
    bien = auth_data.login == USUARIO.encode() and auth_data.password == CLAVE.encode()
    return AuthResult(success=bien, handled=False)


def relay(modo, tls=None, con_clave=False):
    b = Buzon()
    k = {"hostname": "127.0.0.1", "port": libre()}
    if modo == "tls":
        k["ssl_context"] = tls
    if modo == "starttls":
        k.update(tls_context=tls, require_starttls=True)
    if con_clave:       # Con TLS directo, aiosmtpd no sabe que la conexión ya va cifrada.
        k.update(authenticator=autentica, auth_required=True, auth_require_tls=modo == "starttls")
    c = Controller(b, **k)
    c.start()
    return c, b


def ajuste(puerto, modo="no", ca="", usuario=""):
    return {"servidor": "127.0.0.1" if modo == "no" else "localhost", "puerto": puerto, "cifrado": modo,
            "usuario": usuario, "remitente": DE, "ca": ca}


def filas(datos, sql, *a):
    """Con el portal parado: en marcha tiene la base para él solo."""
    with closing(sqlite3.connect(datos / "portal.db")) as db, db:
        return db.execute(sql, a).fetchall()


def poner(datos, clave, valor):
    filas(datos, "INSERT OR REPLACE INTO ajustes VALUES(?,?)", clave, json.dumps(valor))


def preparar(a):
    """Gente con tildes y algo que contar en cada correo. «anabel» y su escritorio no deben salir en ninguno."""
    inicio(a)
    ahora = time.time()
    a.ajustar("direccion", SITIO)
    for i in (3, 4):
        a.hacer("UPDATE personas SET clave=? WHERE id=?", cifrar(ENTRADA), i)
    for i, nombre, correo in ((1, "José Ángel Muñoz", "admin"), (3, "Concepción Núñez", "docente"), (4, "Begoña Ibáñez", "alumno")):
        a.hacer("UPDATE personas SET nombre=?, correo=?, avisos=1, cambiar=0 WHERE id=?", nombre, correo + "@centro.test", i)
    ana = a.crear_persona("anabel", "Anabel Secreta", "A", "alumno", cifrada="externa$$")[0]
    a.hacer("INSERT OR IGNORE INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('debian13xfce','Debian','base-debian13.qcow2','lista',1,1,'{\"so\":\"linux\"}')")
    for i, nombre, dueno, estado, visto in (("secreto", "Práctica secreta", ana, "error", ahora),
                                            ("viejo", "Programación «básica»", 4, "apagado", ahora - 40 * 86400),
                                            ("x", "Matemáticas", 4, "papelera", ahora)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,visto) VALUES(?,?,?,'debian13xfce',?,?,1024,1,'aislada',?,1,?)",
                i, nombre, dueno, "u-" + i, "vdi-" + i + ".qcow2", estado, visto)
    a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('escritorio','x','Matemáticas',4,4,'A',?,?)",
            ahora - 6 * 86400, ahora + 3600)
    a.ajustar("copias", {"activa": True, "desde": ahora})
    a.ajustar("copias_ultima", {"cuando": ahora, "ok": False, "texto": "No se ha leído /var/lib/secreto de Anabel"})
    a.hacer("INSERT INTO problemas VALUES('error','mal','Hay 1 escritorio con un error.','Mira en «Escritorios».',300,1,?,NULL,NULL)", ahora - 400)


class Portal:
    def __init__(self, cliente, base, sesiones):
        self.cliente, self.base, self.sesiones = cliente, base, sesiones

    async def __call__(self, rol, metodo, ruta, d=None):
        h = {"Origin": self.base}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        antes = time.monotonic()
        async with self.cliente.request(metodo, f"{self.base}/api/{ruta}", headers=h, json=d) as r:
            return r.status, await r.json(), time.monotonic() - antes


async def provocar(p):
    """Lo que hace que salga cada correo. Devuelve lo que contesta el portal a lo que se pide a mano."""
    res = {}
    for nombre, rol, ruta, d in (("probar", "admin", "acceso/correo/probar", {"para": "admin@centro.test"}),
                                 ("aviso", "admin", "cuidado/avisos/probar", {}),
                                 ("obligatorio", "admin", "acceso/ajustes/correo_obligatorio", {"roles": ["alumno"]}),
                                 ("recuperar", None, "acceso/recuperar", {"cuenta": "docente"}),
                                 ("confirmar", "alumno", "acceso/cuenta/correo", {"correo": "nueva@centro.test", "clave": ENTRADA})):
        res[nombre] = await p(rol, "POST", ruta, d)
    assert (await p("admin", "POST", "desuso", {"activo": True, "dias": 30, "aviso": 7, "tope": 5}))[0] == 200
    dia = time.strftime("%Y-%m-%d", time.localtime(time.time() + 5 * 86400))
    st, x, _ = await p("alumno", "POST", "reservas", {"recurso": "memoria", "ambito": "escritorio", "objeto": "e", "titulo": "Exposición de Lengua",
                                                      "fecha": dia, "desde": "10:00", "hasta": "11:00", "semanas": 1, "puestos": 1, "ram": 1024})
    assert st < 300, (st, x)
    x = (await p("alumno", "GET", f"reservas?recurso=memoria&desde={int(time.time())}&hasta={int(time.time()) + 30 * 86400}"))[1]
    st, x, _ = await p("docente", "DELETE", f"reservas/{x['reservas'][0]['id']}")
    assert st < 300, (st, x)
    return res


def leer(carta):
    para, crudo, _ = carta
    m = BytesParser(policy=policy.default).parsebytes(crudo)
    return str(m["Subject"]), para, m


async def llegan(cliente, tls, ca):
    for modo, con_clave in (("no", False), ("starttls", False), ("starttls", True), ("tls", False), ("tls", True)):
        c, b = relay(modo, tls, con_clave)
        try:
            async with portales(preparar, con_f()) as (_, _, datos, sesiones):
                poner(datos, "correo", ajuste(c.port, modo, "" if modo == "no" else ca, USUARIO if con_clave else ""))
                (datos / "secretos.json").write_text(json.dumps({"correo": CLAVE}))
                os.chmod(datos / "secretos.json", 0o600)
                async with rust(datos) as base:
                    res = await provocar(Portal(cliente, base, sesiones))
                    assert all(r[0] == 200 for r in res.values()), res
                    antes = time.monotonic()
                    while len(b.cartas) < len(TODOS) and time.monotonic() - antes < 30:
                        await asyncio.sleep(0.2)
                    await asyncio.sleep(3)      # Por si alguno sale dos veces.
        finally:
            c.stop()
        leidas = [leer(x) for x in b.cartas]
        assert sorted(a for a, _, _ in leidas) == sorted(TODOS), (modo, [a for a, _, _ in leidas])
        for asunto, para, m in leidas:
            assert para == [TODOS[asunto] + "@centro.test"], (asunto, para)
            assert str(m["From"]) == f"Pupitre <{DE}>" and str(m["To"]) == para[0], (m["From"], m["To"])
            assert m.get_content_type() == "text/plain" and m.get_content_charset() == "utf-8"      # solo texto: no hay HTML
            texto = m.get_content()
            for mal in (CLAVE, ENTRADA, "/var/", "/tmp/", "Anabel", "Práctica secreta", *sesiones.values()):
                assert mal not in texto + asunto, (asunto, mal)
            assert all(x.startswith(SITIO) for x in texto.split() if "://" in x), (asunto, texto)
        if modo == "starttls":
            assert all(x[2] for x in b.cartas)
        print(f"llegan · {modo}{' con clave' if con_clave else ''}: los {len(TODOS)}", flush=True)


async def fallo(cliente, nombre, tls, ca):
    mudo = c = b = None
    if nombre in ("calla", "corta"):
        mudo = Mudo(nombre)
        await mudo.abrir()
        cfg = ajuste(mudo.port)
    elif nombre == "noexiste":
        cfg = ajuste(libre())
    else:
        c, b = relay("starttls", tls, True)
        if nombre == "rcpt":
            b.rcpt = "550 5.1.1 No existe"
        if nombre == "4xx":
            b.data = "451 4.3.0 Luego"
        if nombre == "cert":
            with tempfile.TemporaryDirectory() as t:
                ca = certificado(Path(t))[1]
        cfg = ajuste(c.port, "starttls", ca, USUARIO)
    try:
        async with portales(preparar, con_f()) as (_, _, datos, sesiones):
            poner(datos, "correo", cfg)
            (datos / "secretos.json").write_text(json.dumps({"correo": "otra" if nombre == "clave" else CLAVE}))
            os.chmod(datos / "secretos.json", 0o600)
            tiempos = []
            async with rust(datos) as base:
                p = Portal(cliente, base, sesiones)

                async def pulso():
                    while True:
                        st, _, t = await p("admin", "GET", "estado")
                        assert st == 200
                        tiempos.append(t)
                        await asyncio.sleep(0.2)
                mirando = asyncio.create_task(pulso())
                res = await provocar(p)
                await asyncio.sleep(20)     # Los de fondo: con un servidor que calla, cada uno espera su plazo.
                assert not mirando.done(), mirando.exception()
                mirando.cancel()
                visto = (await p("admin", "GET", "cuidado"))[1]["correo"]
            for n in ("probar", "aviso", "confirmar"):
                assert (res[n][0], res[n][1].get("error")) == (502, FALLOS[nombre]), (n, res[n])
            assert res["recuperar"][0] == 200, res["recuperar"]     # no dice si la cuenta existe ni si ha salido
            assert visto["fallo"] == FALLOS[nombre], visto
            assert max(tiempos) < 1, max(tiempos)
            assert filas(datos, "SELECT count(*) FROM correos_reservas") == [(0,)]      # se borra al intentarlo
            assert filas(datos, "SELECT fallos,correo FROM avisos_solos WHERE persona=4 AND activo=1 AND cerrado IS NULL") == [(1, None)]
            assert filas(datos, "SELECT correo FROM desuso_avisos") == [(0,)]
            antes = sorted(leer(x)[0] for x in (mudo.cartas if mudo else b.cartas if b else []))
            intentos = f", {mudo.intentos} conexiones" if mudo else ""
            print(f"fallo · {nombre}: estado en {max(tiempos) * 1000:.0f} ms como mucho ({len(tiempos)} veces); "
                  f"probar tarda {res['probar'][2]:.2f} s{intentos}; entregados: {len(antes)}", flush=True)
            assert bool(antes) == (nombre == "corta"), antes
            # Vuelve el correo, se reinicia el portal y se da por pasada la espera de cada reintento.
            bien, buzon = relay("no")
            poner(datos, "correo", ajuste(bien.port))
            filas(datos, "UPDATE avisos_solos SET proximo=0")
            filas(datos, "UPDATE ajustes SET valor=json_remove(valor,'$.espera') WHERE clave='avisos_correo'")
            filas(datos, "UPDATE desuso SET pasada=0")
            try:
                async with rust(datos):
                    await asyncio.sleep(9)
            finally:
                bien.stop()
            despues = sorted(leer(x)[0] for x in buzon.cartas)
            assert despues == SOLOS, despues
            dobles = sorted(set(antes) & set(despues))
            print(f"          tras reiniciar llegan una vez: {', '.join(despues)}"
                  + (f"; ya habían llegado antes del corte: {', '.join(dobles)}" if dobles else ""), flush=True)
    finally:
        if c:
            c.stop()
        if mudo:
            mudo.s.close()


async def main():
    pedidos = sys.argv[2:] or ["llegan", *FALLOS]
    with tempfile.TemporaryDirectory() as t:
        tls, ca = certificado(Path(t))
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
            for n in pedidos:
                await (llegan(cliente, tls, ca) if n == "llegan" else fallo(cliente, n, tls, ca))
    print("bien")

asyncio.run(main())
