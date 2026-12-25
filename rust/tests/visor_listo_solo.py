"""Saber si cada forma de abrir un escritorio ya responde, con el motor simulado y máquinas de mentira en 127.0.0.1.
Responde, tarda, no responde nunca, se para a mitad, sin permiso, nadie mirando y pocas preguntas a la vez."""
import asyncio
import base64
from contextlib import asynccontextmanager, suppress
import json
import os
import random
import socket

import aiohttp
from solo_base import portales, rust, sh_de_la_entrada

PLAZO, REPASO = 6, .2       # la pantalla espera la sexta parte; lo que va bien se vuelve a mirar a los 20 repasos
HOSTIL = "<img src=x onerror=alert(1)>"
TODO = dict(ssh=True, web=True, quien={q: [dict(con="rol", valor="alumno")] for q in ("ssh", "web")})


def libre(n=1):
    """El primero de n puertos seguidos sin dueño."""
    while True:
        b = random.randrange(20000, 30000)
        try:
            for p in range(b, b + n):
                with socket.socket() as s:
                    s.bind(("127.0.0.1", p))
            return b
        except OSError:
            pass


class Maquina:
    """Cómo se porta la de un escritorio. Se cambia a mitad de la prueba."""
    def __init__(self):
        self.pantalla, self.rdp, self.puertos, self.sshd, self.agente, self.lento = True, True, [22, 8000], True, True, 0


class Casa:
    def __init__(self):
        self.maquinas, self.toques, self.servidores, self.a_la_vez, self.tope = {}, [], [], 0, 0

    async def poner(self, datos, uuid):
        m = self.maquinas[uuid] = Maquina()

        async def pantalla(_, e):
            self.toques.append((uuid, "pantalla"))
            if m.pantalla:
                e.write(b"RFB 003.008\n")
                await e.drain()
            e.close()

        async def rdp(l, e):
            self.toques.append((uuid, "rdp"))
            with suppress(OSError, asyncio.IncompleteReadError):
                cab = await l.readexactly(4)
                await l.readexactly(cab[3] - 4)
                if m.rdp:
                    e.write(bytes([3, 0, 0, 19, 14, 0xd0, 0, 0, 0x12, 0x34, 0, 2, 0, 8, 0, 1, 0, 0, 0]))
                else:
                    e.write(f"HTTP/1.1 200 {HOSTIL}\r\n\r\n".encode())
                await e.drain()
            e.close()

        async def agente(l, e):
            with suppress(OSError):
                while x := await l.readline():
                    o = json.loads(x)
                    if o["execute"] == "guest-sync":
                        r = o["arguments"]["id"]
                    elif not m.agente:
                        break
                    elif o["execute"] == "guest-exec":
                        a = o["arguments"]
                        assert "sshd" in sh_de_la_entrada(a["arg"], a["input-data"])[0], a
                        self.toques.append((uuid, "agente"))
                        self.a_la_vez += 1
                        self.tope = max(self.tope, self.a_la_vez)
                        await asyncio.sleep(m.lento)
                        self.a_la_vez -= 1
                        r = dict(pid=1)
                    else:
                        sale = "".join(f"0.0.0.0:{p}\n" for p in m.puertos) + HOSTIL + "\n" + ("sshd\n" if m.sshd else "")
                        r = dict(exited=True, exitcode=0, **{"out-data": base64.b64encode(sale.encode()).decode()})
                    e.write(json.dumps({"return": r}).encode() + b"\n")
                    await e.drain()
            e.close()

        for carpeta, f in (("pantallas", pantalla), ("agentes", agente)):
            self.servidores.append(await asyncio.start_unix_server(f, datos / carpeta / uuid))
        s = await asyncio.start_server(rdp, "127.0.0.1", 0)
        self.servidores.append(s)
        (datos / "pasos" / uuid).write_text(json.dumps({"3389": s.sockets[0].getsockname()[1]}))


SESIONES = {}
MUCHOS = [f"n{n}" for n in range(9)]


def preparar(a):
    """«a» es del alumno, con escritorio remoto y una web a la vista de su clase; «b», de otro alumno; «n…», de un tercero."""
    def escritorio(i, dueno, visores='{"rdp":true}'):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,visores,encendido)"
                " VALUES(?,?,?,?,'debian13xfce',?,?,1024,1,'aislada','listo',1,'linux',?,5)", i, i, dueno, dueno, i, "vdi-" + i, visores)
    escritorio("a", 4)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    for quien, sus in (("otro", ["b"]), ("muchos", MUCHOS)):
        p = a.crear_persona(quien, quien.title(), "B", "alumno", cifrada="externa$$")[0]
        SESIONES[quien] = a.abrir_sesion(p)
        for i in sus:
            escritorio(i, p, "")
    a.hacer("INSERT INTO web_compartida(escritorio,puerto,cuando) VALUES('a',8000,1)")


@asynccontextmanager
async def montaje(plazo=PLAZO):
    casa = Casa()
    base = libre(8)
    entorno = dict(VDI_PRUEBA_VISOR=f"{plazo},{REPASO}", VDI_PUERTO_SSH=str(base), VDI_PUERTOS_WEB=f"{base + 1}-{base + 6}",
                   VDI_PUERTO_RDP=str(base + 7))
    async with portales(preparar) as (_, _, datos, sesiones), aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as c:
        sesiones.update(SESIONES)
        for n in ("pantallas", "agentes", "pasos"):
            (datos / n).mkdir()
        for i in ("a", "b", *MUCHOS):
            await casa.poner(datos, i)
        antes = {k: os.environ.get(k) for k in entorno}
        os.environ.update(entorno)
        try:
            async with rust(datos) as url:
                async def pide(quien, metodo, ruta, d=None, estado=200):
                    h = {"Origin": url}
                    if quien:
                        h["Cookie"] = "vdi_sesion=" + sesiones[quien]
                    async with c.request(metodo, f"{url}/api/{ruta}", headers=h, json={} if d is None and metodo == "POST" else d) as r:
                        assert r.status == estado, (quien, ruta, r.status, await r.text())
                        return await r.json()
                await pide("admin", "POST", "ajustes/entradas", TODO)
                pide.url, pide.sesiones = url, sesiones
                yield casa, pide
        finally:
            for k, v in antes.items():
                os.environ.pop(k) if v is None else os.environ.update({k: v})
            for s in casa.servidores:
                s.close()


async def escritorio(pide, quien="alumno", i="a", ruta="estado"):
    return next((e for e in (await pide(quien, "GET", ruta))["escritorios"] if e["id"] == i), None)


async def hasta(pide, vale, plazo=20, **x):
    """Pide la página hasta que el escritorio está como se espera, como haría quien la mira."""
    fin = asyncio.get_running_loop().time() + plazo
    while not vale(e := await escritorio(pide, **x)):
        assert asyncio.get_running_loop().time() < fin, ("no llega", e.get("abre"), e.get("abre_mal"))
        await asyncio.sleep(.1)
    return e


def todo(e, como):
    return all(e.get("abre", {}).get(f) == v for f, v in como.items())


BIEN = dict(navegador="si", rdp="si", ssh="si", web="si")


async def responde():
    async with montaje() as (casa, pide):
        # Nadie ha pedido la página: no se toca ninguna máquina. Tampoco con la página escondida.
        await asyncio.sleep(1)
        assert not casa.toques, casa.toques
        e = await escritorio(pide, ruta="estado?oculto")
        await asyncio.sleep(.5)
        assert not casa.toques and e["abre"] == dict.fromkeys(BIEN, "espera"), (casa.toques, e)
        await hasta(pide, lambda e: todo(e, BIEN))
        assert {u for u, _ in casa.toques} == {"a"}, "solo lo que sale en la página de quien mira"
        # La pantalla, una vez que está, no se vuelve a mirar; lo demás, de tarde en tarde y solo si alguien mira.
        antes = len(casa.toques)
        await asyncio.sleep(REPASO * 25)
        assert len(casa.toques) == antes
        await escritorio(pide)
        await asyncio.sleep(1)
        nuevas = casa.toques[antes:]
        assert ("a", "agente") in nuevas and ("a", "pantalla") not in nuevas, nuevas


async def tarda():
    async with montaje() as (casa, pide):
        m = casa.maquinas["a"]
        m.rdp, m.puertos = False, []
        e = await hasta(pide, lambda e: todo(e, dict(navegador="si", ssh="si", rdp="espera", web="espera")))
        assert "abre_mal" not in e
        await asyncio.sleep(1)
        m.rdp, m.puertos = True, [8000]
        await hasta(pide, lambda e: todo(e, BIEN))
        # Deja de responder después: un tropiezo no lo quita; dos, vuelve a prepararse.
        m.rdp = False
        await hasta(pide, lambda e: todo(e, dict(rdp="espera")), plazo=30)
        m.rdp = True
        await hasta(pide, lambda e: todo(e, BIEN))


async def nunca():
    async with montaje() as (casa, pide):
        m = casa.maquinas["a"]
        m.rdp, m.puertos, m.sshd = False, [22], False
        # Sin servidor SSH se sabe en cuanto contesta; lo demás, pasado el plazo.
        e = await hasta(pide, lambda e: todo(e, dict(ssh="no", rdp="espera")))
        assert "openssh-server" in e["abre_mal"]["ssh"]
        e = await hasta(pide, lambda e: todo(e, dict(navegador="si", rdp="no", web="no")))
        assert "Reinicia" in e["abre_mal"]["rdp"] and "puerto 8000" in e["abre_mal"]["web"], e["abre_mal"]
        assert HOSTIL not in json.dumps(e) and "onerror" not in json.dumps(e)
        # Agente mudo y pantalla que no saluda: otra máquina, otra frase.
        otra = casa.maquinas["b"]
        otra.agente, otra.pantalla = False, False
        e = await hasta(pide, lambda e: todo(e, dict(navegador="no", ssh="no", web="no")), quien="otro", i="b")
        assert "qemu-guest-agent" in e["abre_mal"]["ssh"] and "pantalla" in e["abre_mal"]["navegador"], e["abre_mal"]
        # Y si al final contesta, se arregla solo.
        m.rdp, m.puertos, m.sshd = True, [8000], True
        e = await hasta(pide, lambda e: todo(e, BIEN))
        assert "abre_mal" not in e


async def se_para():
    async with montaje() as (casa, pide):
        casa.maquinas["a"].lento = 2
        await hasta(pide, lambda e: todo(e, dict(navegador="si", rdp="si", ssh="espera")))
        await pide("alumno", "POST", "escritorios/a/apagar")
        e = await hasta(pide, lambda e: e["estado"] == "apagado")
        assert "abre" not in e and "abre_mal" not in e, e
        await asyncio.sleep(2.5)      # lo que estaba en el aire acaba y no se apunta a nadie
        antes = len(casa.toques)
        for _ in range(5):
            await escritorio(pide)
            await asyncio.sleep(.2)
        assert len(casa.toques) == antes, "parado no se le pregunta"
        casa.maquinas["a"].lento, casa.maquinas["a"].rdp = 0, False
        await pide("alumno", "POST", "escritorios/a/encender")
        e = await hasta(pide, lambda e: e["estado"] == "listo")
        assert e["abre"]["rdp"] == "espera", "lo sabido del encendido anterior no vale"


async def sin_permiso():
    async with montaje() as (casa, pide):
        await pide(None, "GET", "estado", estado=401)
        for _ in range(3):
            assert await escritorio(pide, "otro", "a") is None
            await asyncio.sleep(.3)
        assert "a" not in {u for u, _ in casa.toques}, "mirar la propia página no pregunta a escritorios ajenos"
        # El docente ve el ajeno: solo las formas que puede usar, sin preguntar por dentro (ni SSH ni web).
        e = await hasta(pide, lambda e: todo(e, dict(navegador="si", rdp="si")), quien="docente")
        assert set(e["abre"]) == {"navegador", "rdp"}, e["abre"]
        assert ("a", "agente") not in casa.toques
        # Sin permiso para entrar por SSH o ver webs, tampoco se pregunta por ello.
        await pide("admin", "POST", "ajustes/entradas", dict(ssh=False, web=False))
        e = await hasta(pide, lambda e: todo(e, dict(navegador="si", rdp="si")))
        assert set(e["abre"]) == {"navegador", "rdp"}, e["abre"]


async def pocas():
    async with montaje() as (casa, pide):
        for i in MUCHOS:
            casa.maquinas[i].lento = .5
        inicio = asyncio.get_running_loop().time()
        e = await escritorio(pide, "muchos", "n0")
        assert asyncio.get_running_loop().time() - inicio < 1 and e["abre"]["ssh"] == "espera", "la página no espera a las máquinas"
        for i in MUCHOS:
            await hasta(pide, lambda e: todo(e, dict(navegador="si", ssh="si")), quien="muchos", i=i)
        assert 1 < casa.tope <= 3, casa.tope


async def main():
    import sys
    partes = dict(responde=responde, tarda=tarda, nunca=nunca, se_para=se_para, sin_permiso=sin_permiso, pocas=pocas)
    for n in sys.argv[2:] or partes:
        await partes[n]()
        print("bien", n, flush=True)

if __name__ == "__main__":
    asyncio.run(main())
