"""Apagar un escritorio y pulsar Iniciar en cuanto se ve apagado, diez veces seguidas. Instancia «reinicio» propia; máquina desechable.

    VDI_PRUEBA_PORTAL=…/pupitre python pruebas/real_iniciar_tras_apagar.py"""
import os, pathlib, signal, subprocess, sys, time
import real_almacenaje as real

ok, CASA = real.ok, real.CASA


def quitar(): subprocess.run(["bash", str(real.AQUI / "pruebas/instancia.sh"), "quitar", "reinicio"], check=False)


def main():
    CASA.mkdir(parents=True, exist_ok=True); quitar()
    P = real.Portal("reinicio", int(os.environ.get("PUERTO", "8176"))); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=real.CLAVE))
    i = P.crear(nombre="Uno")
    ve = lambda: next(e for e in P("GET", "estado")["escritorios"] if e["id"] == i)["estado"]
    a_la_primera = 0
    for n in range(1, 11):
        t = time.time(); P("POST", f"escritorios/{i}/apagar")
        while ve() != "apagado":
            assert time.time() - t < 180, "no se apaga"
            time.sleep(0.05)
        tarda = time.time() - t
        try:
            P("POST", f"escritorios/{i}/encender"); a_la_primera += 1; dice = "aceptado"
        except AssertionError as err:
            dice = str(err)
            assert real.cuando(lambda: ve() == "listo" or intenta(P, i), 60), "no se deja iniciar"
        print(f"     {n}: apagado en {tarda:.1f} s; Iniciar: {dice}", flush=True)
        P.hasta(i, "listo", limite=240)
    ok("Iniciar se acepta a la primera las diez veces", a_la_primera == 10, f"{a_la_primera} de 10")
    P.matar(signal.SIGTERM)


def intenta(P, i):
    try: P("POST", f"escritorios/{i}/encender"); return True
    except AssertionError: return False


try: main()
except BaseException as err: real.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
finally:
    for x in real.Portal.todos:
        if x.p and x.p.poll() is None: x.p.kill(); x.p.wait()
    quitar()
print("TODO BIEN" if not real.malos else f"{real.malos} FALLOS"); sys.exit(bool(real.malos))
