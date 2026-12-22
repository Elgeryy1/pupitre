import logging, os, sys
from aiohttp import web
from . import tls
from .almacen import NoArranca
from .motor import Motor
from .version import VERSION
from .web import con_hilos, montar, proxys

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
os.umask(0o077)
e = os.environ.get
datos, escucha = e("VDI_DATOS", os.path.expanduser("~/vdi/datos")), e("VDI_ESCUCHA", "127.0.0.1")
cifrado = tls.desde_entorno(e, datos, escucha)

async def app():
    con_hilos()
    return montar(datos, Motor(e("VDI_PREFIJO", "vdi")), ram_max=int(e("VDI_RAM_MAX", "16384")), tls=cifrado, proxys=proxys(e("VDI_PROXY", "")))

logging.getLogger("vdi").info("Pupitre %s", VERSION)
try:
    web.run_app(app(), host=escucha, port=int(e("VDI_PUERTO", "8088")), ssl_context=cifrado and cifrado.ctx, access_log=None, shutdown_timeout=5)
except NoArranca as err:
    print(err, file=sys.stderr, flush=True)
    sys.exit(err.codigo)
