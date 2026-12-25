"""La gráfica entera para un escritorio, con un /sys y un motor de mentira. Solo Rust."""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time

import aiohttp
from solo_base import portales, rust
import sys_falso
from sys_falso import A, B, EN_USO, INCOMPLETA, INTEL

E = ("h1", "h2", "h3", "a1")
DOCENTE, ALUMNO = 3, 4


def preparar(a):
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('base','Base','vdi-base','lista',0,2)")
    for i, dueno in zip(E, (DOCENTE, DOCENTE, DOCENTE, ALUMNO)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado) "
                "VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','apagado',0)", i, i, dueno, dueno, i, "vdi-" + i)


class Portal:
    def __init__(self, cliente, base, datos, sesiones):
        self.cliente, self.base, self.datos, self.sesiones = cliente, base, datos, sesiones

    async def __call__(self, rol, metodo, ruta, d=None, estado=200):
        h = {"Origin": self.base}
        if rol:
            h["Cookie"] = "vdi_sesion=" + self.sesiones[rol]
        async with self.cliente.request(metodo, f"{self.base}/api/{ruta}", headers=h, json=d) as r:
            x = await r.json()
            assert r.status == estado, (rol, metodo, ruta, d, r.status, x)
            return x

    def bd(self, sql, *args):
        with closing(sqlite3.connect(self.datos / "portal.db", timeout=10)) as db, db:
            return db.execute(sql, args).fetchall()

    def puestas(self):
        return dict((e, d) for d, e in self.bd("SELECT direccion,escritorio FROM graficas_puestas"))

    async def escritorio(self, rol, i):
        return next(e for e in (await self(rol, "GET", "estado"))["escritorios"] if e["id"] == i)

    async def marcar(self, rol, i, usos=("tarjeta",), estado=200):
        return await self(rol, "POST", f"recursos/escritorio/{i}/usos", {"usos": list(usos)}, estado)

    async def iniciar(self, i, estado=200, rol="docente"):
        return await self(rol, "POST", f"escritorios/{i}/encender", {}, estado)

    async def parar(self, *es):
        for i in es or E:
            if self.bd("SELECT estado FROM escritorios WHERE id=?", i)[0][0] != "apagado":
                await self("admin", "POST", f"escritorios/{i}/forzar", {})

    async def compartir(self, con):
        r = next(x for x in (await self("admin", "GET", "recursos"))["recursos"] if x["id"] == "tarjeta")
        await self("admin", "POST", "recursos/tarjeta", {"nombre": r["nombre"], "detalle": r["detalle"], "obligatoria": False, "activo": True, "con": con})

    async def hasta_que(self, que, segundos=15):
        for _ in range(segundos * 5):
            if await que():
                return
            await asyncio.sleep(0.2)
        raise AssertionError("no llega")


def reserva(p, n, escritorio, persona, desde, hasta):
    ahora = time.time()
    p.bd("INSERT OR REPLACE INTO reservas(id,serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) "
         "VALUES(?,?,'tarjeta','Entreno',?,'general','escritorio',?,1,?,?,50,0,1)", n, str(n), persona, escritorio, ahora + desde, ahora + hasta)


async def lista_y_permisos(p, falso):
    l = {t["direccion"]: t for t in (await p("admin", "GET", "graficas"))["tarjetas"]}
    assert set(l) == {A, B, INTEL, EN_USO, INCOMPLETA}, l
    assert l[A]["motivo"] is None and l[A]["van"] == [A, "0000:01:00.1"], l[A]   # el puente se queda
    assert l[B]["motivo"] is None and l[B]["van"] == [B], l[B]
    assert "pantalla" in l[INTEL]["motivo"] and "i915" in l[INTEL]["motivo"], l[INTEL]
    assert "usando el sistema" in l[EN_USO]["motivo"] and "nvidia" in l[EN_USO]["motivo"], l[EN_USO]
    assert "incompleto" in l[INCOMPLETA]["motivo"] and "0000:04:00.1" in l[INCOMPLETA]["motivo"], l[INCOMPLETA]
    for rol in ("gestor", "docente", "alumno"):
        await p(rol, "GET", "graficas", estado=404)
    await p(None, "GET", "graficas", estado=401)

    r = {x["id"]: x for x in (await p("admin", "GET", "recursos"))["recursos"]}["tarjeta"]
    assert r["unidades"] == 2 and r["se_puede"] and r["compartida"] == [] and not r["obligatoria"], r
    # Las unidades las cuenta el servidor y no se elimina.
    await p("admin", "POST", "recursos/tarjeta", {"nombre": r["nombre"], "detalle": r["detalle"], "unidades": 99, "obligatoria": False, "activo": True})
    assert {x["id"]: x for x in (await p("admin", "GET", "recursos"))["recursos"]}["tarjeta"]["unidades"] == 2
    await p("admin", "DELETE", "recursos/tarjeta", estado=409)
    # Sin compartir, ni se ve ni se puede marcar.
    assert "tarjeta" not in [x["id"] for x in (await p("docente", "GET", "recursos"))["recursos"]]
    await p.marcar("docente", "h1", estado=404)
    await p("docente", "POST", "recursos/tarjeta", {"nombre": "x"}, 403)
    await p.compartir([{"con": "rol", "valor": "docente"}])
    for i in ("h1", "h2", "h3"):
        await p.marcar("docente", i)
    await p.marcar("alumno", "a1", estado=404)


async def una_tarjeta_un_escritorio(p, falso):
    await p.iniciar("h1")
    await p.iniciar("h2")
    assert p.puestas() == {"h1": A, "h2": B}, p.puestas()
    assert "ocupada" in (await p.iniciar("h3", 409))["error"] or "encendido sin hora de fin" in (await p.iniciar("h3", 409))["error"]
    assert set(p.puestas()) == {"h1", "h2"} and p.bd("SELECT estado FROM escritorios WHERE id='h3'") == [("apagado",)]
    await p.parar("h1")
    await p.iniciar("h3")
    assert p.puestas() == {"h2": B, "h3": A}, p.puestas()
    l = {t["direccion"]: t for t in (await p("admin", "GET", "graficas"))["tarjetas"]}
    assert (l[A]["escritorio"], l[B]["escritorio"]) == ("h3", "h2") and l[A]["de"], l

    # Muchos a la vez: tantos como tarjetas, y cada uno con la suya.
    await p.parar()
    await p.compartir([{"con": "rol", "valor": "docente"}, {"con": "persona", "valor": str(ALUMNO)}])
    await p.marcar("alumno", "a1")

    async def uno(i):
        async with p.cliente.post(f"{p.base}/api/escritorios/{i}/encender", headers={"Origin": p.base, "Cookie": "vdi_sesion=" + p.sesiones["admin"]}, json={}) as r:
            return i, r.status
    res = dict(await asyncio.gather(*map(uno, E)))
    assert sorted(res.values()) == [200, 200, 409, 409], res
    assert sorted(p.puestas().values()) == [A, B] and set(p.puestas()) == {i for i, s in res.items() if s == 200}, (res, p.puestas())
    await p.parar()

    # Sin permiso, aunque el escritorio ya la tuviera marcada.
    await p.compartir([{"con": "rol", "valor": "docente"}])
    assert "permiso" in (await p.iniciar("a1", 409, "alumno"))["error"]
    assert "a1" not in p.puestas()


async def en_uso_no_se_toca(p, falso):
    """Las dos que se podían ceder las coge el sistema: nada en /sys cambia, y nada se enciende con ellas."""
    falso.controlador(A, "nvidia")
    falso.controlador(B, "amdgpu")
    antes = falso.foto()
    l = (await p("admin", "GET", "graficas"))["tarjetas"]
    assert all(t["motivo"] for t in l), l
    assert "ninguna gráfica reservada para máquinas" in (await p.iniciar("h1", 409))["error"]
    assert not p.puestas() and p.bd("SELECT estado FROM escritorios WHERE id='h1'") == [("apagado",)]
    await asyncio.sleep(6)      # una vuelta del reloj, que es quien para cosas solo
    assert falso.foto() == antes
    # Basta un aparato del grupo en manos del sistema para no ofrecer la tarjeta.
    falso.controlador(A, "vfio-pci")
    falso.controlador("0000:01:00.1", "snd_hda_intel")
    l = {t["direccion"]: t for t in (await p("admin", "GET", "graficas"))["tarjetas"]}
    assert "0000:01:00.1" in l[A]["motivo"], l[A]
    await p.iniciar("h1", 409)
    falso.controlador("0000:01:00.1", "vfio-pci")
    falso.controlador(B, "vfio-pci")


async def reservas_y_plazos(p, falso):
    await p.iniciar("h1")
    await asyncio.sleep(1.1)
    await p.iniciar("h2")
    # Alguien ha reservado una para dentro de 5 minutos: sobra quien la cogió el último, y se le avisa antes.
    reserva(p, 1, "a1", ALUMNO, 300, 3900)
    await p.compartir([{"con": "rol", "valor": "docente"}, {"con": "persona", "valor": str(ALUMNO)}])

    async def avisado():
        return ((await p.escritorio("docente", "h2"))["fin"] or {}).get("por") == "grafica"
    await p.hasta_que(avisado)
    assert (await p.escritorio("docente", "h1"))["fin"] is None
    fin = (await p.escritorio("docente", "h2"))["fin"]
    assert 200 < fin["hora"] - time.time() <= 300, fin
    # Si se anula, deja de haber plazo.
    p.bd("DELETE FROM reservas WHERE id=1")

    async def sin_aviso():
        return (await p.escritorio("docente", "h2"))["fin"] is None
    await p.hasta_que(sin_aviso)
    # Llega la hora: se para el último y el otro sigue.
    reserva(p, 1, "a1", ALUMNO, -200, 3600)

    async def parado():
        return p.bd("SELECT estado FROM escritorios WHERE id='h2'") == [("apagado",)]
    await p.hasta_que(parado)
    assert p.bd("SELECT aviso FROM escritorios WHERE id='h2'") == [("La gráfica está reservada por otra persona.",)]
    assert p.bd("SELECT motivo,detalle FROM paradas WHERE escritorio='h2'") == [
        ("grafica", "La gráfica está reservada por otra persona.")]
    assert p.bd("SELECT estado FROM escritorios WHERE id='h1'") == [("listo",)]
    # Otro no puede colarse en la reservada, y se le dice cuándo queda libre.
    assert "Queda libre el" in (await p.iniciar("h3", 409))["error"]
    # Quien la reservó sí, y sabe hasta cuándo.
    await p.iniciar("a1", rol="alumno")
    assert p.puestas() == {"h1": A, "a1": B}, p.puestas()
    assert p.bd("SELECT reserva FROM graficas_puestas WHERE escritorio='a1'") == [(1,)]
    reserva(p, 1, "a1", ALUMNO, -200, 600)

    async def avisado_del_fin():
        return ((await p.escritorio("alumno", "a1"))["fin"] or {}).get("por") == "reserva"
    await p.hasta_que(avisado_del_fin)
    # Al acabar la reserva se para, aunque nadie más espere la tarjeta.
    p.bd("UPDATE usa SET hasta=? WHERE escritorio='a1'", time.time() - 100)
    p.bd("UPDATE reservas SET fin=? WHERE id=1", time.time() - 100)

    async def parado_a1():
        return p.bd("SELECT estado FROM escritorios WHERE id='a1'") == [("apagado",)]
    await p.hasta_que(parado_a1)
    assert p.bd("SELECT aviso FROM escritorios WHERE id='a1'") == [("Ha terminado la reserva de la gráfica.",)]
    assert p.bd("SELECT motivo FROM paradas WHERE escritorio='a1'") == [("reserva",)]
    assert p.bd("SELECT estado FROM escritorios WHERE id='h1'") == [("listo",)]
    p.bd("DELETE FROM reservas")
    await p.parar()


async def cortes(falso, datos, sesiones, cliente):
    """El portal muere o el servidor se reinicia: la ocupación sale de la base y de libvirt, no de lo apuntado."""
    async def con(que):
        async with rust(datos) as base:
            await que(Portal(cliente, base, datos, sesiones))

    async def dos(p):
        await p.iniciar("h1")
        await p.iniciar("h2")
    await con(dos)

    async def sigue(p):     # el portal se ha reiniciado y las máquinas siguen en marcha
        await p.iniciar("h3", 409)
        assert p.puestas() == {"h1": A, "h2": B}
    await con(sigue)
    p = Portal(cliente, "", datos, sesiones)
    # El servidor se ha reiniciado, una ha acabado en error y queda el apunte de un escritorio que ya no está.
    p.bd("UPDATE escritorios SET estado='apagado' WHERE id='h1'")
    p.bd("UPDATE escritorios SET estado='error' WHERE id='h2'")
    p.bd("INSERT OR REPLACE INTO graficas_puestas VALUES('0000:09:00.0','borrado',0)")

    async def libres(p):
        assert not p.puestas(), p.puestas()
        await p.iniciar("h3")
        await p.iniciar("a1", rol="alumno")
        assert sorted(p.puestas().values()) == [A, B]
        await p.parar()
    await con(libres)


async def main():
    carpeta = Path(tempfile.mkdtemp(prefix="sys-falso-"))
    try:
        falso = sys_falso.montar(carpeta / "sys")
        os.environ["VDI_PRUEBA_SYS"] = str(carpeta / "sys")
        os.environ["VDI_PRUEBA_COMPARTIDA"] = "1"      # para mirar y mover la base desde fuera
        async with aiohttp.ClientSession() as cliente, portales(preparar) as (_, _, datos, sesiones):
            async with rust(datos) as base:
                p = Portal(cliente, base, datos, sesiones)
                for paso in (lista_y_permisos, una_tarjeta_un_escritorio, en_uso_no_se_toca, reservas_y_plazos):
                    await paso(p, falso)
                    print("bien:", paso.__name__)
            await cortes(falso, datos, sesiones, cliente)
            print("bien: cortes")
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
