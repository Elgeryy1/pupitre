import logging, os
from aiohttp import web
from .motor import Motor
from .web import montar

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
os.umask(0o077)
e = os.environ.get


async def app():
    return montar(e("VDI_DATOS", os.path.expanduser("~/vdi/datos")), Motor(e("VDI_PREFIJO", "vdi")), ram_max=int(e("VDI_RAM_MAX", "16384")))

web.run_app(app(), host=e("VDI_ESCUCHA", "127.0.0.1"), port=int(e("VDI_PUERTO", "8088")), access_log=None, shutdown_timeout=5)
