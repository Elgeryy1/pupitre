"""Taller de averías: se rompe algo en un escritorio, se arregla y se comprueba. Las averías están en averias.py.

No guarda nada: si la avería está puesta lo dice el propio escritorio, y la nota se enseña como propuesta y se olvida."""
import asyncio, concurrent.futures, functools
from aiohttp import web
from . import Parte
from .. import averias, windows
from ..almacen import Problema
from ..web import solo

A_LA_VEZ = 4


class Modulo(Parte):
    def __init__(self, portal):
        super().__init__(portal)
        self.hilos = concurrent.futures.ThreadPoolExecutor(A_LA_VEZ, "taller")     # propios: un escritorio lento no deja sin hilos al portal
        self.ocupados, self.cerrando = set(), False

    def rutas(self):
        g, r = functools.partial(solo, "alumno"), "/api/taller/{averia}/{id}"
        return [web.get("/api/taller", g(self.lista)), web.get(r, g(self.ver)), web.post(r + "/empezar", g(self.empezar)),
                web.post(r + "/comprobar", g(self.comprobar)), web.delete(r, g(self.quitar))]

    async def cerrar(self):
        self.cerrando = True
        self.hilos.shutdown(wait=False, cancel_futures=True)

    def invitado(self, uuid):
        return windows.invitado(self.a, self.m, uuid, lambda: not self.cerrando)

    def _que(self, r, que):
        """La avería y el escritorio de la petición, si esa persona puede y está en marcha."""
        a, e = averias.AVERIAS.get(r.match_info["averia"]), self.p.suyo(r, que)
        if not a:
            raise Problema("Esa avería no existe.", 404)
        if windows.es(e):
            raise Problema("Esta avería es para escritorios con Linux.", 409)
        if e.get("edita"):
            raise Problema("Con este escritorio se cambia una plantilla. Usa otro: la avería acabaría en los de todos.", 409)
        if e["estado"] != "listo":
            raise Problema("Inicia el escritorio y espera a que esté listo.", 409)
        return a, e

    async def _dentro(self, e, f):
        """f(invitado) en otro hilo. En cada escritorio, una cosa cada vez: comprobar a mitad de reiniciar no diría nada."""
        if e["id"] in self.ocupados:
            raise Problema("Ya se está haciendo algo en ese escritorio. Espera un momento.", 409)
        self.ocupados.add(e["id"])
        try:
            tarea = asyncio.get_running_loop().run_in_executor(self.hilos, lambda: f(self.invitado(e["uuid"])))
        except BaseException:
            self.ocupados.discard(e["id"])
            raise
        tarea.add_done_callback(lambda _: self.ocupados.discard(e["id"]))      # aunque quien lo pidió cierre la página, hasta que acabe de verdad
        return await asyncio.shield(tarea)

    async def lista(self, r):
        """Averías que se pueden practicar"""
        return web.json_response({"averias": [{**{k: a[k] for k in ("id", "titulo", "enunciado")}, "criterios": [{k: c[k] for k in ("id", "texto", "puntos")} for c in a["criterios"]]}
                                              for a in averias.AVERIAS.values()]})

    async def ver(self, r):
        """Si la avería está puesta en ese escritorio"""
        a, e = self._que(r, "ver")
        return web.json_response({"puesta": await self._dentro(e, lambda inv: averias.puesta(inv, a))})

    async def empezar(self, r):
        """Pone la avería. Si ya estaba, la quita entera y empieza de nuevo"""
        a, e = self._que(r, "cambiar")
        await self._dentro(e, lambda inv: averias.romper(inv, a))
        self.p.anotar(r, f"Pone la avería «{a['titulo']}» en «{e['nombre']}»")
        return web.json_response({"puesta": True})

    async def comprobar(self, r):
        """Mira si está arreglada y propone una nota. No la guarda ni la publica"""
        a, e = self._que(r, "comprobar")

        def mirar(inv):
            if not averias.puesta(inv, a):
                raise Problema("Esa avería no está puesta en este escritorio.", 409)
            return averias.comprobar(inv, a)
        return web.json_response(await self._dentro(e, mirar))

    async def quitar(self, r):
        """Quita la avería y todo lo que puso"""
        a, e = self._que(r, "cambiar")
        await self._dentro(e, lambda inv: averias.limpiar(inv, a))
        self.p.anotar(r, f"Quita la avería «{a['titulo']}» de «{e['nombre']}»")
        return web.json_response({"puesta": False})
