"""La dirección que enseña el portal en la red con internet es la que tiene la máquina dentro.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdialmacenaje y lo borra todo al acabar. Uso: python pruebas/real_ip_internet.py"""
import real_almacenaje as R
from real_almacenaje import CASA, CLAVE, PUERTO, Portal, cuando, limpiar, ok


def main():
    CASA.mkdir(exist_ok=True); limpiar()
    P = Portal("almacenaje", PUERTO); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
    i = P.crear(nombre="Con internet"); dicha = lambda: P("GET", f"recursos/escritorio/{i}/ip")["ip"]
    dentro = lambda: P.vm(i, "ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1").split()
    cuando(lambda: dicha(), 60)
    ok("el portal enseña la que tiene dentro", len(dicha()) == 1 and dicha()[0] in dentro(), f"portal {dicha()}, dentro {dentro()}")
    P.apagar(i); ok("apagado no se dice ninguna", dicha() == [], f"{dicha()}")


if __name__ == "__main__":
    try: main()
    except BaseException as err: R.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for p in Portal.todos:
            if p.p and p.p.poll() is None: p.matar()
        limpiar()
    print("FALLOS:", R.malos); raise SystemExit(bool(R.malos))
