"""«¿Qué ha cambiado?»: permisos, foto de la plantilla, filtro del ruido, diferencias y un escritorio que miente, calla o
contesta de más. El agente es de mentira. Los guiones se ejecutan aparte y sin privilegios sobre un árbol inventado."""
import asyncio
import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time

from solo_base import portales, registro, rust, sh_de_la_entrada     # pone la raíz del proyecto en la ruta y limpia el entorno
import aiohttp
from pruebas.test_portal import Falso

os.environ["VDI_PRUEBA_PRISA"] = "4"
GUIONES = Path(__file__).resolve().parents[1] / "src/bin/pupitre/solo/cambiado"
NOMBRES = ("paquetes", "manuales", "servicios", "cuentas", "sistema", "personales", "huellas", "verificar", "contenidos", "archivo")
TEXTOS = {(GUIONES / f"{n}.sh").read_text(): n for n in NOMBRES}
AHORA = int(time.time())
ANTES = AHORA - 86400


class Maquina:
    """Un escritorio inventado: sus programas y archivos, y cómo contesta."""
    def __init__(self, ruta):
        self.paquetes = {"bash": "5.2-1", "openssh-server": "1:9.2"}
        self.manuales = {"bash", "openssh-server"}
        self.servicios = {"ssh.service"}
        self.cuentas = ["root:0:/bin/bash", "alumno:1000:/bin/bash", "daemon:1:/usr/sbin/nologin"]
        # ruta -> (contenido, cambiado)
        self.etc = {"/etc/hosts": ("127.0.0.1 localhost\n", ANTES), "/etc/ssh/sshd_config": ("Port 22\nPermitRootLogin no\n", ANTES),
                    "/etc/fstab": ("# vacio\n", ANTES), "/etc/shadow": ("root:$y$SECRETO\n", ANTES)}
        self.casas, self.roto, self.raw, self.pedidos, self.sale, self.mudo = {}, "", {}, [], {}, False
        ruta.parent.mkdir(parents=True, exist_ok=True)
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(str(ruta))
        self.srv.listen(8)
        threading.Thread(target=self.escucha, daemon=True).start()

    def escucha(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.atiende, args=(c,), daemon=True).start()

    def atiende(self, c):
        with c, c.makefile("rb") as f:
            for linea in f:
                if self.mudo:
                    continue
                m = json.loads(linea.lstrip(b"\xff"))
                que, a = m["execute"], m.get("arguments", {})
                if que == "guest-sync":
                    r = a["id"]
                elif que == "guest-exec":
                    r = {"pid": len(self.sale) + 100}
                    self.sale[r["pid"]] = self.corre(a)
                else:
                    cod, out = self.sale[a["pid"]]
                    r = {"exited": True, "exitcode": cod, "out-data": base64.b64encode(out).decode()}
                try:
                    c.sendall((json.dumps({"return": r}) + "\n").encode())
                except OSError:
                    return

    def corre(self, a):
        guion, datos = sh_de_la_entrada(a["arg"], a["input-data"])
        que, arg = TEXTOS[guion], ["-c", guion, "sh", *datos]
        self.pedidos.append((que, arg[3:]))
        if que in self.raw:
            return 0, self.raw[que]
        filas = lambda d: b"".join(f"{t}.5 {t}.5 {len(x.encode())} {r}".encode() + b"\0" for r, (x, t) in d.items())
        if que == "paquetes":
            sale = "".join(f"ii \t{n}\t{v}\n" for n, v in self.paquetes.items())
        elif que == "manuales":
            sale = "".join(n + "\n" for n in self.manuales)
        elif que == "servicios":
            sale = "".join(f"{n} enabled enabled\n" for n in self.servicios)
        elif que == "cuentas":
            sale = "".join(n + "\n" for n in self.cuentas)
        elif que == "sistema":
            return 0, filas(self.etc)
        elif que == "personales":
            desde = int(arg[3])
            return 0, filas({r: v for r, v in self.casas.items() if v[1] >= desde})
        elif que == "huellas":
            return 0, b"".join(f"{hashlib.sha256(x.encode()).hexdigest()}  {r[1:]}".encode() + b"\0" for r, (x, _) in self.etc.items() if "shadow" not in r)
        elif que == "verificar":
            sale = self.roto + "FIN 0\n"
        elif que == "contenidos":
            desde = int(arg[3])
            todo = sorted(self.etc.items())[desde - 1:]
            # De dos en dos, para que haya que pedir más de una tanda
            sale = "".join(f"{r}\0{base64.b64encode(x.encode()).decode()}\0" for r, (x, _) in todo[:2])
            if len(todo) > 2:
                sale += f"MAS {desde + 2}\0"
        else:
            r = arg[3]
            return (0, self.etc[r][0].encode()) if r in self.etc else (3, b"")
        return 0, sale.encode()


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('deb','Debian','base-deb.qcow2','lista',1,1,'{\"so\":\"linux\"}')")
    ids = {r: a.uno("SELECT id FROM personas WHERE usuario=?", r)["id"] for r in ("docente", "alumno")}
    a.crear_persona("otro", "Otro", "A", "alumno", cifrada="externa$$")
    a.hacer("INSERT INTO docencia VALUES(?,'A')", ids["docente"])
    a.hacer("INSERT INTO categorias(id,nombre) VALUES('otra','Otra')")
    a.crear_persona("vecino", "Vecino", "", "docente", categoria="otra", cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,equipo) VALUES('sobra','Sobra','base-sobra.qcow2','lista',1,1,'{}')")
    creado = time.time() - 600
    for i, dueno, so, estado, desde in (("ref", "docente", "linux", "listo", creado), ("viejo", "docente", "linux", "listo", ANTES),
                                        ("deal", "alumno", "linux", "listo", creado), ("win", "alumno", "win11", "listo", creado),
                                        ("parado", "alumno", "linux", "apagado", creado), ("mudo", "alumno", "linux", "listo", creado),
                                        ("raro", "alumno", "linux", "listo", creado)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so) VALUES(?,?,?,?,'deb',?,?,1024,1,'aislada',?,?,?)",
                i, i.title(), ids[dueno], ids["docente"], i, "vdi-" + i, estado, desde, so)


async def principal():
    extra = {}

    def antes(a):
        preparar(a)
        for u in ("otro", "vecino"):
            extra[u] = a.abrir_sesion(a.uno("SELECT id FROM personas WHERE usuario=?", u)["id"])

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async with portales(antes, Falso()) as (_, _, datos, sesiones):
            sesiones.update(extra)
            m = {i: Maquina(datos / "agentes" / i) for i in ("ref", "viejo", "deal", "win", "parado", "mudo", "raro")}
            async with rust(datos) as base:
                async def pide(quien, ruta, d=None, estado=None):
                    h = {"Origin": base, **({"Cookie": "vdi_sesion=" + sesiones[quien]} if quien else {})}
                    async with cliente.post(f"{base}/api/escritorios/{ruta}", headers=h, json=d or {}) as r:
                        x = await r.json()
                        assert r.status < 500 and (estado is None or r.status == estado), (quien, ruta, r.status, x)
                        return x

                async def mira(quien, i, d=None, que="cambios"):
                    x = await pide(quien, f"{i}/{que}", d)
                    for _ in range(600):
                        if x.get("estado") != "mirando":
                            return x
                        await asyncio.sleep(0.05)
                        x = await pide(quien, f"{i}/{'cambios' if que == 'cambios/foto' else que}", {**(d or {}), "otra": False})
                    raise AssertionError(x)

                grupo = lambda x, i: next((g for g in x["grupos"] if g["id"] == i), None)
                nombres = lambda x, i: [f["nombre"] for f in grupo(x, i)["items"]] if grupo(x, i) else []

                # Quién entra
                await pide(None, "deal/cambios", estado=401)
                await pide("otro", "deal/cambios", estado=404)
                await pide("vecino", "deal/cambios", estado=404)
                await pide("alumno", "ref/cambios", estado=404)
                await pide("alumno", "deal/cambios/foto", estado=403)
                assert "Linux" in (await pide("alumno", "win/cambios", estado=409))["error"]
                assert "parado" in (await pide("alumno", "parado/cambios", estado=409))["error"]
                assert not any(x.pedidos for x in m.values())

                # Sin foto de la plantilla se dice qué no se puede comparar
                m["deal"].casas = {"/home/alumno/redes.txt": ("hola", AHORA), "/home/alumno/.bash_history": ("ls", AHORA)}
                x = await mira("alumno", "deal")
                assert x["estado"] == "hecho" and x["foto"] is None and not x["puede_guardar_foto"], x
                assert x["sin_comparar"] == ["los programas instalados o quitados", "los servicios que arrancan solos", "las cuentas del equipo"], x
                assert nombres(x, "personales") == ["/home/alumno/redes.txt"] and not grupo(x, "instalados"), x
                await pide("alumno", "deal/cambios/archivo", {"ruta": "/etc/hosts"}, 404)

                # La foto: solo de un escritorio propio, reciente y de quien da clase
                await pide("docente", "deal/cambios/foto", estado=409)
                await pide("docente", "viejo/cambios/foto", estado=409)
                await pide("admin", "ref/cambios/foto", estado=409)
                x = await mira("docente", "ref", que="cambios/foto")
                assert x["estado"] == "hecho" and x["foto"] and x["resumen"] == "No se ve ningún cambio.", x
                assert [a[0] for q, a in m["ref"].pedidos if q == "contenidos"] == ["1", "3"]

                # Nada cambiado
                m["deal"].casas = {}
                x = await mira("alumno", "deal")
                assert x["resumen"] == "No se ve ningún cambio." and x["grupos"] == [] and x["foto"] and x["sin_comparar"] == [], x

                # Un programa y tres archivos de configuración
                d = m["deal"]
                d.paquetes |= {"nginx": "1.22-9", "libnginx": "1.22-9", "bash": "5.2-2"}
                d.manuales.add("nginx")
                d.servicios.add("nginx.service")
                d.etc["/etc/hosts"] = ("127.0.0.1 localhost\n10.0.0.2 servidor\n", AHORA)
                d.etc["/etc/ssh/sshd_config"] = ("Port 2222\nPermitRootLogin no\n", AHORA)
                d.etc["/etc/fstab"] = ("# otro\npassword = hunter2\n", AHORA)
                d.etc["/etc/shadow"] = ("root:$y$OTRO\n", AHORA)
                d.etc["/etc/nginx/nginx.conf"] = ("worker_processes 1;\n", ANTES)
                d.cuentas.append("ana:1001:/bin/bash")
                d.roto = "??5??????   /usr/bin/ls\n??5?????? c /etc/hosts\nmissing     /usr/share/doc/x\n"
                await asyncio.sleep(1.5)
                x = await mira("alumno", "deal", {"otra": True})
                assert x["resumen"] == "Ha instalado nginx, ahora arranca solo nginx.service, ha creado la cuenta ana, ha cambiado 3 archivos de configuración y hay 1 archivo de programas que no están como venían.", x["resumen"]
                assert nombres(x, "instalados") == ["nginx"] and nombres(x, "dependencias") == ["libnginx"] and nombres(x, "actualizados") == ["bash"], x
                assert nombres(x, "config") == ["/etc/fstab", "/etc/hosts", "/etc/ssh/sshd_config"] and nombres(x, "config_nueva") == ["/etc/nginx/nginx.conf"], x
                assert nombres(x, "programas") == ["/usr/bin/ls (cambiado)"], x
                assert "shadow" not in json.dumps(x), x

                # Las diferencias, solo de lo que ha salido
                async def cambios(ruta, quien="alumno"):
                    return await mira(quien, "deal", {"ruta": ruta}, "cambios/archivo")
                assert (await cambios("/etc/ssh/sshd_config"))["lineas"] == ["-Port 22", "+Port 2222", " PermitRootLogin no"]
                l = (await cambios("/etc/fstab"))["lineas"]
                assert "hunter2" not in json.dumps(l) and any("oculta" in y for y in l), l
                assert (await cambios("/etc/nginx/nginx.conf"))["lineas"] == ["+worker_processes 1;"]
                for ruta in ("/etc/shadow", "/etc/passwd", "/home/alumno/redes.txt", "/etc/../etc/hosts", ""):
                    await pide("alumno", "deal/cambios/archivo", {"ruta": ruta}, 404)
                assert not any(a == ["/etc/shadow"] for q, a in d.pedidos if q == "archivo")
                await pide("otro", "deal/cambios/archivo", {"ruta": "/etc/hosts"}, 404)

                # Quien da clase lo ve sin volver a preguntar, y queda apuntado una vez
                veces = len(d.pedidos)
                for _ in range(2):
                    assert (await mira("docente", "deal"))["resumen"] == x["resumen"]
                assert len(d.pedidos) == veces
                await cambios("/etc/hosts", "docente")

                # Cinco mil archivos: se cuentan todos y se enseñan cincuenta
                d.casas = {f"/home/alumno/f{n:04}": ("x", AHORA) for n in range(5000)}
                await asyncio.sleep(1.5)
                x = await mira("alumno", "deal", {"otra": True})
                g = grupo(x, "personales")
                assert g["total"] == 5000 and len(g["items"]) == 50 and not g["cortado"], (g["total"], len(g["items"]))

                # Un escritorio que miente: etiquetas, letras de control, rutas raras y una respuesta enorme
                r = m["raro"]
                mala = "/home/alumno/<img src=x onerror=alert(1)>"
                r.casas = {mala: ("x", AHORA), "/home/alumno/a\nb\u202e": ("x", AHORA), "/home/../etc/x": ("x", AHORA), "relativa": ("x", AHORA), "/home/" + "a" * 5000: ("x", AHORA)}
                r.raw = {"paquetes": b"ii \t<script>\t1\nii \tbueno\t<b>\n", "cuentas": b"<i>:0:/bin/sh\nbien:1002:/bin/sh\n", "verificar": b"x" * (9 << 20),
                         "servicios": b"<svg> enabled\n\xff\xfe.service enabled\n", "sistema": b"basura\0" * 100000, "huellas": b"nada"}
                x = await mira("alumno", "raro")
                assert x["estado"] == "hecho", x
                assert nombres(x, "personales") == [mala], x
                assert nombres(x, "dependencias") == ["bueno"] and nombres(x, "cuentas") == ["bien"], x
                assert "si los archivos de los programas están enteros" in x["sin_comparar"], x
                assert len(json.dumps(x)) < 20000 and "<script>" not in json.dumps(x), x

                # Un agente mudo: se dice, y el portal sigue contestando
                m["mudo"].mudo = True
                t = time.monotonic()
                await pide("alumno", "mudo/cambios", estado=202)
                assert time.monotonic() - t < 2
                x = await mira("alumno", "mudo")
                assert x["estado"] == "fallo" and "no responde" in x["error"], x
                m["mudo"].mudo = False
                await asyncio.sleep(1.5)
                assert (await mira("alumno", "mudo", {"otra": True}))["estado"] == "hecho"
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                apuntado = [f"{x}" for x in registro(db)]
                suyas = [x for x in apuntado if "Mira qué ha cambiado en el escritorio «Deal»" in x]
                assert len(suyas) == 1 and "docente" in suyas[0], apuntado
                assert any("Guarda la foto de la plantilla «Debian»" in x for x in apuntado)
                assert any("Mira los cambios de /etc/hosts" in x for x in apuntado)
                assert "hunter2" not in "".join(apuntado)
                assert db.execute("SELECT plantilla,version FROM foto_plantilla").fetchall() == [("deb", 1)]
                # En un examen en curso, el alumnado no mira; quien da clase, sí
                db.execute("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('ex','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)")
                db.execute("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('ex','deal',4,'E',?,'dentro')", (time.time() + 86400,))
                db.execute("INSERT INTO foto_plantilla(plantilla,version,cuando,persona,datos) VALUES('sobra',1,1,1,x'00')")
                db.commit()
            async with rust(datos) as base:
                # Quitar del todo una plantilla se lleva su foto
                async def admin(metodo, ruta, d=None):
                    h = {"Origin": base, "Cookie": "vdi_sesion=" + sesiones["admin"]}
                    async with cliente.request(metodo, f"{base}/api/{ruta}", headers=h, json=d) as r:
                        assert r.status == 200, (ruta, r.status, await r.text())
                        return await r.json()
                await admin("DELETE", "plantillas/sobra")
                ids = [x["id"] for x in await admin("GET", "papelera")]
                await admin("POST", "papelera/vaciar", {"ids": ids})
                for _ in range(300):
                    if not await admin("GET", "papelera"):
                        break
                    await asyncio.sleep(0.1)
                assert not await admin("GET", "papelera")
                await pide("alumno", "deal/cambios", estado=409)
                await pide("alumno", "raro/cambios", estado=409)
                await pide("docente", "deal/cambios", estado=202)
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                assert db.execute("SELECT plantilla FROM foto_plantilla").fetchall() == [("deb",)]
                assert not db.execute("PRAGMA foreign_key_check").fetchall()


def guiones():
    """Los que recorren archivos, de verdad y sin privilegios, sobre un árbol inventado en lugar de «/»."""
    for n in NOMBRES:
        assert (GUIONES / f"{n}.sh").read_bytes().isascii(), n
        subprocess.run(["sh", "-n", GUIONES / f"{n}.sh"], check=True)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t).resolve()
        for r, x in {"etc/hosts": "uno\n", "etc/shadow": "no\n", "etc/ssl/private/a.key": "no\n", "etc/nginx/con espacio.conf": "dos\n",
                     "etc/binario": "\0\1", "etc/solo_root": "no\n", "etc/grande": "x" * 40000, "usr/local/bin/mio": "#!/bin/sh\n",
                     "home/a/nota.txt": "n", "home/a/.cache/x": "n", "root/r": "r"}.items():
            f = t / r
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(x)
            f.chmod(0o644)
        (t / "etc/solo_root").chmod(0o600)
        (t / "etc/enlace").symlink_to("shadow")
        (t / "opt").mkdir()

        def corre(n, *args):
            guion = (GUIONES / f"{n}.sh").read_text().replace("cd / ", f"cd '{t}' ")
            return subprocess.run(["sh", "-c", guion, "sh", *args], capture_output=True, cwd=t, timeout=60)

        rutas = {x.split(b" ", 3)[3].decode() for x in corre("sistema").stdout.split(b"\0") if x}
        assert {"/etc/hosts", "/etc/nginx/con espacio.conf", "/usr/local/bin/mio"} <= rutas, rutas
        rutas = {x.split(b" ", 3)[3].decode() for x in corre("personales", "0").stdout.split(b"\0") if x}
        assert rutas == {"/home/a/nota.txt", "/root/r"}, rutas
        assert corre("personales", str(int(time.time()) + 100)).stdout == b""
        x = corre("contenidos", "1").stdout.split(b"\0")[:-1]
        dentro = {x[n].decode(): base64.b64decode(x[n + 1]) for n in range(0, len(x), 2)}
        assert dentro == {"/etc/hosts": b"uno\n", "/etc/nginx/con espacio.conf": b"dos\n"}, dentro
        h = corre("huellas").stdout
        assert b"etc/hosts\0" in h and b"shadow" not in h and b"a.key" not in h, h
        assert corre("archivo", str(t / "etc/hosts")).stdout == b"uno\n"
        for r in ("etc/enlace", "etc/solo_root", "etc/no-esta"):
            assert corre("archivo", str(t / r)).returncode == 3, r


if __name__ == "__main__":
    guiones()
    asyncio.run(principal())
    print("Qué ha cambiado: todo bien.")
