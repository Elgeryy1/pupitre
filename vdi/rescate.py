"""Si nadie de administración puede entrar: contraseña temporal nueva desde la cuenta del servidor. Uso: python -m vdi.rescate <usuario>"""
import os, pathlib, sys
from .almacen import Almacen, clave_temporal

if __name__ == "__main__":
    datos = pathlib.Path(os.environ.get("VDI_DATOS", os.path.expanduser("~/vdi/datos")))
    if len(sys.argv) != 2 or not (datos / "portal.db").exists():
        raise SystemExit("Uso: VDI_DATOS=<carpeta de datos> python -m vdi.rescate <usuario de administración>")
    a = Almacen(str(datos / "portal.db"))
    p = a.uno("SELECT * FROM personas WHERE usuario=? AND rol='admin'", sys.argv[1])
    if not p:
        raise SystemExit("No hay ninguna cuenta de administración con ese usuario. Las que hay: " + ", ".join(x["usuario"] for x in a.todos("SELECT usuario FROM personas WHERE rol='admin'")))
    clave = clave_temporal()
    a.poner_clave(p["id"], clave, True)
    a.hacer("UPDATE personas SET activa=1 WHERE id=?", p["id"])
    a.anotar(p["usuario"], "Contraseña temporal puesta desde el servidor")
    print("Contraseña temporal:", clave)
