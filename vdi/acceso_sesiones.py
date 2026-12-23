"""Cuánto dura una sesión y cuándo se cierra sola. Que la página pregunte cómo van los escritorios no es estar delante:
el navegador avisa aparte cuando alguien toca el teclado, el ratón o la pantalla."""
import asyncio, json, logging, time
from aiohttp import web
from .almacen import EXTERNA, Problema
from .historial import huella
from .web import ENTRA, GALLETA, PERSONA, cuerpo, ficha_de, segura

log = logging.getLogger("vdi")
SESION = {"horas": 12, "inactiva": 120}         # inactiva: minutos sin tocar nada, 0 para no cerrar
NUNCA = 1e12


class Sesiones:
    """sesiones.caduca es siempre lo que manda; plazos.fin, hasta dónde se puede alargar. «Ver como» no tiene plazo: su hora no se alarga."""

    def sesion(self):
        return {**SESION, **(self.a.ajuste("sesion") or {})}

    def duracion(self):
        return self.sesion()["horas"] * 3600

    def _tope(self):
        minutos = self.sesion()["inactiva"]
        return time.time() + minutos * 60 if minutos else NUNCA

    def estrenar(self, sesion, fin):
        self.a.hacer("INSERT INTO plazos(huella,fin) VALUES(?,?) ON CONFLICT(huella) DO UPDATE SET fin=excluded.fin", sesion, fin)
        self.a.hacer("UPDATE sesiones SET caduca=? WHERE huella=?", min(fin, self._tope()), sesion)

    def al_entrar(self, r, persona, ficha):
        h, por = huella(ficha), r.get(ENTRA) or {}
        self.estrenar(h, time.time() + self.duracion())
        self.a.hacer("UPDATE plazos SET proveedor=?, salida=?, abierta=? WHERE huella=?", por.get("proveedor"), por.get("salida"), time.time(), h)
        p = self.a.uno("SELECT * FROM personas WHERE id=?", persona)
        if not p["correo_pedido"] and self.debe_correo(p):          # desde la próxima vez que entra, no a media clase
            self.a.hacer("UPDATE personas SET correo_pedido=? WHERE id=?", time.time(), persona)

    # Salir también de la web por la que se entró (SAML)
    async def salida_de(self, p):
        """Adónde llevar el navegador al salir, o None. La sesión de aquí se cierra igual, conteste o no el proveedor."""
        x = p and not p.get("suplente") and self.a.uno("SELECT proveedor, salida FROM plazos WHERE huella=? AND salida IS NOT NULL", p.get("sesion"))
        v = x and self.proveedor(x["proveedor"], activo=True)
        if not v or not v["ajustes"].get("salir", True) or not v["ajustes"]["idp"].get("salida"):
            return None
        try:
            return await asyncio.to_thread(self.cliente(v).salir, json.loads(x["salida"]))
        except Exception:
            log.exception("salida de «%s»", v["nombre"])
            return None

    async def salida(self, r):
        """Vuelta de cerrar la sesión en un proveedor SAML, o petición suya de cerrarla aquí (navegador)"""
        v = self.proveedor(r.match_info["prov"], activo=True)
        if not v or v["tipo"] != "saml" or "SAMLRequest" not in r.query:
            return web.Response(status=303, headers={"Location": "/"})      # la de aquí ya estaba cerrada
        (nombre, indices), vuelve = await asyncio.to_thread(self.cliente(v).pide_salir, r.rel_url.raw_query_string, dict(r.query))
        for s in self.a.todos("SELECT z.huella, z.salida, p.usuario FROM plazos z JOIN sesiones s ON s.huella=z.huella JOIN personas p ON p.id=s.persona WHERE z.proveedor=? AND z.salida IS NOT NULL", v["id"]):
            x = json.loads(s["salida"])
            if x["n"] == nombre and (not indices or x["i"] in indices):
                self.a.hacer("DELETE FROM sesiones WHERE huella=?", s["huella"])
                self.a.anotar(s["usuario"], f"Sale desde {v['nombre']}")
        return web.Response(status=303, headers={"Location": vuelve})

    def retomar_sesiones(self):
        """Las que ya había al arrancar, también las de antes de que existieran los plazos."""
        self.a.hacer("INSERT OR IGNORE INTO plazos(huella,fin) SELECT huella, caduca FROM sesiones WHERE huella NOT IN(SELECT huella FROM suplencias)")
        self.a.hacer("UPDATE sesiones SET caduca=MIN(caduca,?) WHERE huella IN(SELECT huella FROM plazos)", self._tope())

    def _ajuste_sesion(self, d):
        horas, inactiva = d.get("horas"), d.get("inactiva")
        if type(horas) is not int or not 1 <= horas <= 168 or type(inactiva) is not int or inactiva and not 10 <= inactiva <= 720:
            raise Problema("Una sesión dura entre 1 y 168 horas, y se cierra tras 10 a 720 minutos sin usarse o nunca.")
        self.a.ajustar("sesion", {"horas": horas, "inactiva": inactiva})
        self.a.hacer("UPDATE plazos SET fin=MIN(fin,?)", time.time() + horas * 3600)
        self.a.hacer("UPDATE sesiones SET caduca=MIN(?,(SELECT fin FROM plazos z WHERE z.huella=sesiones.huella)) WHERE caduca>? AND huella IN(SELECT huella FROM plazos)", self._tope(), time.time())
        return "cuánto dura una sesión"

    def plazo(self, p):
        """Segundos que le quedan si no hace nada, y los que le quedan como mucho."""
        x = self.a.uno("SELECT s.caduca, z.fin FROM sesiones s LEFT JOIN plazos z ON z.huella=s.huella WHERE s.huella=?", p["sesion"]) if p.get("sesion") else None
        if not x:
            raise Problema("Una clave de API no tiene sesión que alargar.", 409)
        ahora = time.time()
        return {"quedan": max(0, int(x["caduca"] - ahora)), "fin": max(0, int((x["fin"] or x["caduca"]) - ahora)), "inactiva": self.sesion()["inactiva"] * 60 if x["fin"] else 0,
                "renovable": bool(x["fin"]) and p["clave"] != EXTERNA}

    async def sesion_ver(self, r):
        """Lo que le queda a tu sesión (navegador)"""
        return web.json_response(self.plazo(r[PERSONA]))

    async def sesion_aqui(self, r):
        """Hay alguien delante: la sesión no se cierra por inactividad (navegador)"""
        p = r[PERSONA]
        self.plazo(p)
        # Quien ve el portal como otra persona sigue siendo quien es: que al volver no se encuentre la suya cerrada.
        self.a.hacer("UPDATE sesiones SET caduca=MIN(?,(SELECT fin FROM plazos z WHERE z.huella=sesiones.huella)) WHERE caduca>? AND huella IN(SELECT huella FROM plazos) "
                     "AND huella IN(?,(SELECT volver FROM suplencias WHERE huella=?))", self._tope(), time.time(), p["sesion"], p["sesion"])
        return web.json_response(self.plazo(p))

    async def sesion_seguir(self, r):
        """Empieza a contar otra vez la duración de tu sesión, sin cerrar nada: clave (navegador)"""
        p, d = r[PERSONA], await cuerpo(r)
        if not self.plazo(p)["renovable"]:
            raise Problema("Tu cuenta entra desde otra web. Cuando acabe la sesión, vuelve a entrar.", 409)
        await self.demostrar(r, d)
        self.estrenar(p["sesion"], time.time() + self.duracion())
        res = web.json_response(self.plazo(p))
        if huella(f := ficha_de(r)) == p["sesion"]:
            res.set_cookie(GALLETA, f, max_age=self.duracion(), httponly=True, samesite="Strict", path="/", secure=segura(r))
        return res
