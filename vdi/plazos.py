"""Llamadas que pueden no volver nunca: una carpeta de red desconectada, un libvirt colgado."""
import threading
from .almacen import Problema


class Plazo:
    """Hace la llamada en un hilo aparte y espera un rato. Mientras ese hilo siga preso no se gasta otro: las siguientes fallan al momento."""
    def __init__(self, texto):
        self.texto, self.preso = texto, None

    def __call__(self, f, plazo=15):
        res = {}

        def dentro():
            try:
                res["bien"] = f()
            except BaseException as err:
                res["mal"] = err
        if not self.preso or not self.preso.is_alive():
            self.preso = threading.Thread(target=dentro, daemon=True, name="con plazo")
            self.preso.start()
            self.preso.join(plazo)
        if "mal" in res:
            raise res["mal"]
        if "bien" not in res:
            raise Problema(self.texto, 504)
        return res["bien"]
