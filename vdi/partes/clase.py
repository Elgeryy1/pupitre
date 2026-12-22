"""La clase: despliegues (despliegues.py), tareas con archivos (tareas.py) y el aula en vivo (aula.py)."""
import functools
from . import Parte
from .. import aula, despliegues, tareas, web


class Modulo(despliegues.Despliegues, aula.Aula, tareas.Tareas, Parte):
    esquema = despliegues.ESQUEMA + aula.ESQUEMA + tareas.ESQUEMA
    columnas = {**despliegues.COLUMNAS, **tareas.COLUMNAS}
    cada, galleta = 2, web.GALLETA
    cuerpo = staticmethod(web.cuerpo)

    def __init__(self, portal):
        super().__init__(portal)
        self.abrir_aula()

    def quien(self, r): return r[web.PERSONA]
    def anotar(self, r, que): self.p.anotar(r, que)

    def rutas(self):
        g, d = functools.partial(web.solo, "alumno"), functools.partial(web.solo, "docente")
        return self.rutas_despliegues(d) + self.rutas_aula(g, d) + self.rutas_tareas(g, d)

    def al_crear(self, persona, e, datos): self.al_crear_en_despliegue(persona, e, datos)
    def al_usar(self, persona, e, que): self.uso_despliegue(persona, e, que)

    def estado(self, persona, res):
        self.estado_despliegues(persona, res)       # el primero: quita lo oculto
        self.estado_aula(persona, res)
        self.estado_tareas(persona, res)

    def al_cambiar(self, e, antes):
        self.al_cambiar_despliegues(e, antes)
        self.al_cambiar_aula(e, antes)
        self.al_cambiar_tareas(e, antes)

    def al_borrar(self, e):
        self.al_borrar_tareas(e)
        self.a.hacer("DELETE FROM ayudas WHERE escritorio=? AND atendida IS NULL", e["id"])

    def al_cambiar_dueno(self, e, nuevo):
        self.a.hacer("UPDATE escritorios SET despliegue=NULL, pieza=NULL WHERE id=?", e["id"])      # el despliegue es de personas concretas
        self.al_borrar(e)
        self.a.hacer("UPDATE tarea_para SET reparto='sin' WHERE escritorio=?", e["id"])      # sus tareas eran de la otra persona

    async def abrir(self): self.abrir_tareas()

    async def cerrar(self): self.cerrando = True

    async def tarea(self):
        self.tarea_aula()
        self.seguir_borrando()
        await self.tarea_tareas()
