"""El parche se aplica solo a una copia temporal. Redes abre y vigila ambos procesos."""
import importlib.util
import os
import random
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

rust = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(rust.parent))
from vdi.almacen import Almacen

with tempfile.TemporaryDirectory(dir=rust/"target") as carpeta:
    copia = Path(carpeta)/"vdi"
    copia.mkdir()
    shutil.copyfile(rust.parent/"vdi/redes.py", copia/"redes.py")
    subprocess.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", rust/"conmutador.patch"], cwd=carpeta, check=True)
    spec = importlib.util.spec_from_file_location("vdi.redes_prueba", copia/"redes.py")
    redes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(redes)
    # Otra prueba a la vez cogería el mismo primer puerto libre justo al reiniciar el proceso
    redes.PUERTOS = random.sample(redes.PUERTOS, 100)
    os.environ["PYTHONPATH"] = str(rust.parent)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    a = Almacen(":memory:")
    a.db.executescript(redes.ESQUEMA)
    a.hacer("ALTER TABLE redes ADD COLUMN proteger INTEGER NOT NULL DEFAULT 0")
    a.hacer("INSERT INTO redes VALUES(1,'Prueba','personal',1,'general','','10.100.1.0/24',1,0,0,1)")
    a.hacer("INSERT INTO tarjetas VALUES('a',1,0,2)")
    r = redes.Redes(a)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tarjeta:
        tarjeta.bind(("127.0.0.1", 0))
        puerto = tarjeta.getsockname()[1]
        a.hacer("INSERT INTO enchufes VALUES(?,'a',1,'52:54:01:00:00:61')", puerto)
        os.environ["VDI_CONMUTADOR"] = "ruta-relativa"
        try:
            r.abrir()
            raise AssertionError("Se necesita una ruta absoluta")
        except ValueError:
            pass
        for ruta in (None, sys.argv[1]):
            if ruta:
                os.environ["VDI_CONMUTADOR"] = ruta
            else:
                os.environ.pop("VDI_CONMUTADOR", None)
            try:
                r.abrir()
                anterior = a.ajuste("conmutador")
                for vuelta in range(2):
                    if vuelta:
                        r.proceso.kill()
                        r.proceso.wait(timeout=3)
                        r.proceso.stdin.close()
                        r.vigilar()
                    assert a.ajuste("conmutador") == anterior
                    assert r.proceso.args[0] == (ruta or sys.executable)
                    r.cuenta = {}
                    r.mandar('{"cuenta":1}')
                    for _ in range(100):
                        if puerto in r.cuenta:
                            break
                        time.sleep(.02)
                    assert r.cuenta == {puerto:[0,0,0]}, r.cuenta
            finally:
                r.cerrar()
            assert r.proceso.returncode == 0
    a.db.close()
