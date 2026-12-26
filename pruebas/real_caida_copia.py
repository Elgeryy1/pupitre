"""Matar el portal con la copia de un disco en marcha: al volver, su disco temporal se quita enseguida. Es el trozo corto de real_almacenaje.py.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdialmacenaje y lo borra todo al acabar. Uso: python pruebas/real_caida_copia.py"""
import time

import real_almacenaje as R
from real_almacenaje import CASA, CLAVE, PUERTO, Portal, copias, cuando, limpiar, ok


def main():
    CASA.mkdir(exist_ok=True); limpiar()
    P = Portal("almacenaje", PUERTO); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
    c = P.crear(nombre="En marcha"); P.vm(c, "dd if=/dev/urandom of=/home/alumno/gordo bs=1M count=600 status=none; echo mio > /home/alumno/nota; sync", 120)
    d1 = P.copia()[0]; time.sleep(1.1)
    P.copia(False); enc = cuando(lambda: any("-copia-" in n for n in P.mios()), 60); P.matar()
    quedan = [n for n in P.mios() if "-copia-" in n]; t = time.time(); P.arrancar()
    limpio = cuando(lambda: not any("-copia-" in n for n in P.mios()), 120); tarda = time.time() - t
    ok("la copia estaba en marcha al matar el portal", enc and quedan, f"{quedan}")
    ok("al volver, el disco temporal se quita enseguida", limpio and tarda < 20, f"{tarda:.1f} s, quitado {limpio}")
    ok("solo queda la copia de antes, entera", copias.todas(d1.parent) == [d1] and not copias.comprobar(d1) and not list(d1.parent.glob(".copia*")), f"{copias.todas(d1.parent)}")
    ok("la máquina sigue viva con lo suyo", P.vm(c, "cat /home/alumno/nota") == "mio")
    P.copia(); ok("y se puede volver a copiar", len(copias.todas(d1.parent)) == 2 and not any("-copia-" in n for n in P.mios())); P.coherente("tras caer copiando")


if __name__ == "__main__":
    try: main()
    except BaseException as err: R.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for p in Portal.todos:
            if p.p and p.p.poll() is None: p.matar()
        limpiar()
    print("FALLOS:", R.malos); raise SystemExit(bool(R.malos))
