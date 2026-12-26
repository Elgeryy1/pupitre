"""Un portal con los discos repartidos en otro almacén (otro sistema de archivos): mudarlos, copia completa y restaurar en limpio por
consola cuando ese almacén ya no existe. Solo en una máquina desechable con «sudo» sin contraseña: monta un disco virtual de 32 GB
(disperso) en /mnt/pupitre-otro y al acabar lo borra. Instancia «mudar» propia.

    VDI_PRUEBA_PORTAL=…/pupitre python pruebas/real_otro_almacen.py"""
import json, os, pathlib, secrets, shutil, signal, subprocess, sys, time
import real_almacenaje as real

ok, CASA, AQUI = real.ok, real.CASA, real.AQUI
PUERTO, OTRO = int(os.environ.get("PUERTO", "8174")), pathlib.Path("/mnt/pupitre-otro")
MARCA = {k: f"marca-{k}-{secrets.token_hex(6)}" for k in ("molde", "suelto", "hijo", "alli", "segundo")}


def paso(t): print(f"\n— {t}  [{time.strftime('%H:%M:%S')}]", flush=True)
def sudo(*a): subprocess.run(["sudo", "-n", *map(str, a)], check=True)
def virsh(*a, check=True): return subprocess.run(["virsh", "-c", "qemu:///system", *a], capture_output=True, text=True, check=check).stdout


def sin_otro():
    for p in virsh("pool-list", "--all", "--name").split():
        if p.startswith("vdi-a"):
            virsh("pool-destroy", p, check=False); virsh("pool-undefine", p, check=False)
    sudo("sh", "-c", f"mountpoint -q {OTRO} && umount {OTRO}; rm -rf {OTRO} {OTRO}.img")


def con_otro():
    sin_otro(); sudo("mkdir", "-p", OTRO); sudo("truncate", "-s", "32G", f"{OTRO}.img"); sudo("mkfs.ext4", "-q", "-F", "-m", "0", f"{OTRO}.img")
    sudo("mount", "-o", "loop", f"{OTRO}.img", OTRO); sudo("chown", f"{os.getuid()}:{os.getgid()}", OTRO); sudo("chmod", "755", OTRO)


def quitar(): subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), "quitar", "mudar"], check=False)


def alli(): return sorted(p.name for p in (OTRO / "discos").glob("*")) if (OTRO / "discos").is_dir() else []


def bases():
    """De qué archivo sale cada disco de la instancia, mirando su cabecera."""
    res = {}
    virsh("pool-refresh", "vdi")
    for l in virsh("vol-list", "vdi").splitlines()[2:]:
        if (x := l.split()) and x[0].startswith("vdimudar-"):
            y = virsh("vol-dumpxml", "--pool", "vdi", x[0])
            res[x[0]] = y.split("<backingStore>")[1].split("<path>")[1].split("</path>")[0] if "<backingStore>" in y else None
    return res


def arranca(P, ids, que):
    for n, i in ids.items():
        try:
            P.encender(i)
            sale = P.vm(i, "cat /home/alumno/nota /home/alumno/molde 2>/dev/null")
            ok(f"{que}: «{n}» arranca con lo suyo dentro", sale == ids_marcas[n], f"{sale!r}")
            if n == "hijo":
                d = P.vm(i, "d=$(lsblk -bndo NAME,SIZE | awk '$2==5368709120{print $1}'); mount /dev/$d /mnt && cat /mnt/nota; umount /mnt")
                ok(f"{que}: y su segundo disco", d == MARCA["segundo"], f"{d!r}")
            P.apagar(i)
        except AssertionError as err:
            ok(f"{que}: «{n}» arranca con lo suyo dentro", False, str(err))


ids_marcas = {"suelto": MARCA["suelto"] , "hijo": f"{MARCA['hijo']}\n{MARCA['molde']}", "alli": f"{MARCA['alli']}\n{MARCA['molde']}"}


def nuevo_portal(con):
    P = real.Portal("mudar", PUERTO)
    P.env.pop("VDI_ALMACENES", None)
    if con: P.env["VDI_ALMACENES"] = f"Grande={OTRO}"
    return P


def main():
    CASA.mkdir(parents=True, exist_ok=True); quitar(); shutil.rmtree(CASA / "mudar-copias", ignore_errors=True); shutil.rmtree(CASA / "mudar-aparte", ignore_errors=True)
    con_otro()
    paso("Un portal con dos almacenes")
    P = nuevo_portal(True); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=real.CLAVE))
    ana = P("POST", "personas", dict(usuario="ana", nombre="Ana", grupo="G", rol="alumno"))["id"]
    ver = lambda i: next(c for c in P("GET", "almacenes")["cosas"] if c["id"] == i)

    def mover(tipo, i, a):
        P("POST", "almacenes/mover", {"tipo": tipo, "id": i, "almacen": a}, espera=202)
        real.cuando(lambda: (t := P("GET", "almacenes")["traslado"]) and t["fase"] != "moviendo", 600)
        return P("GET", "almacenes")["traslado"]

    s = P.crear(dueno=ana, nombre="Suelto"); P.vm(s, f"echo {MARCA['suelto']} > /home/alumno/nota; sync"); P.apagar(s)
    p = P.crear(nombre="Preparar"); P.vm(p, f"echo {MARCA['molde']} > /home/alumno/molde; sync")
    P("POST", "almacenes", {"uso": "plantillas", "almacen": "Grande"})
    P("POST", "plantillas", dict(escritorio=p, nombre="Molde", detalle=""))
    ok("plantilla lista en el otro almacén", real.cuando(lambda: P.filas("SELECT 1 FROM plantillas WHERE nombre='Molde' AND estado='lista'"), 300) and len(alli()) == 1, f"{alli()}")
    molde = P.filas("SELECT id FROM plantillas WHERE nombre='Molde'")[0]["id"]
    real.cuando(lambda: not P.e(p) or P.e(p)["estado"] == "apagado", 120)
    h = P.crear(molde, dueno=ana, nombre="Hijo", encender=False)
    import sqlite3
    db = sqlite3.connect(P.datos / "portal.db", timeout=20)
    with db: db.execute("UPDATE escritorios SET disco2=?, disco2_gb=5 WHERE id=?", (f"vdimudar-{h}-d2.qcow2", h))
    db.close()
    P.encender(h)
    P.vm(h, f"echo {MARCA['hijo']} > /home/alumno/nota; d=$(lsblk -bndo NAME,SIZE | awk '$2==5368709120{{print $1}}'); mkfs.ext4 -q /dev/$d && mount /dev/$d /mnt && echo {MARCA['segundo']} > /mnt/nota && umount /mnt; sync"); P.apagar(h)
    P("POST", "almacenes", {"uso": "escritorios", "almacen": "Grande"})
    a = P.crear(molde, dueno=ana, nombre="Alli"); P.vm(a, f"echo {MARCA['alli']} > /home/alumno/nota; sync"); P.apagar(a)
    ok("el nuevo nace en el otro almacén", ver(a)["almacen"] == "Grande", ver(a)["almacen"])
    ids = {"suelto": s, "hijo": h, "alli": a}

    paso("Mudar escritorios al otro almacén")
    for n in ("suelto", "hijo"):
        t = mover("escritorio", ids[n], "Grande")
        ok(f"«{n}» se muda", t["fase"] == "hecho" and ver(ids[n])["almacen"] == "Grande", f"{t}")
    P("POST", f"discos/{s}/puntos", dict(nombre="en el otro"))
    ok("punto de un escritorio mudado", real.cuando(lambda: P.filas("SELECT 1 FROM puntos WHERE escritorio=?", s), 120))
    arranca(P, ids, "mudados")
    print(f"     en el otro almacén: {alli()}", flush=True)

    paso("Copia completa")
    P("POST", "copias", espera=202)
    ok("la copia termina", real.cuando(lambda: not P("GET", "copias")["trabajo"], 900), f"{P('GET', 'copias')['aviso']}")
    copia = sorted((CASA / "mudar-copias").glob("copia-*"))[-1]
    m = json.loads((copia / "manifiesto.json").read_text())
    ok("no se salta nada", not m["saltados"], f"{len(m['discos'])} discos, saltados {m['saltados']}")
    antes = {e["id"]: (e["nombre"], e["volumen"], e["disco2"]) for e in P.filas("SELECT * FROM escritorios")}
    P.matar(signal.SIGTERM)
    aparte = CASA / "mudar-aparte"; (CASA / "mudar-copias").rename(aparte)

    for vuelta, con in (("sin el otro almacén", False), ("con otro almacén vacío", True)):
        paso(f"Restaurar en limpio por consola {vuelta}")
        quitar(); sin_otro()
        if con: con_otro()
        P = nuevo_portal(con)
        t = time.time()
        r = subprocess.run([os.environ["VDI_PRUEBA_PORTAL"], "copias", "restaurar", str(aparte / copia.name)], env=P.env, capture_output=True, text=True, timeout=1500, stdin=subprocess.DEVNULL)
        print("     " + (r.stdout + r.stderr).strip().replace("\n", "\n     "), flush=True)
        ok(f"{vuelta}: restaura", r.returncode == 0, f"{time.time() - t:.1f} s")
        b = bases(); malas = {k: v for k, v in b.items() if v and v.startswith(str(OTRO))}
        ok(f"{vuelta}: ningún disco apunta al almacén de antes", b and not malas, f"{malas or len(b)}")
        P.arrancar(); P("POST", "entrar", dict(usuario="jefa", clave=real.CLAVE))
        ok(f"{vuelta}: los mismos escritorios", {e["id"]: (e["nombre"], e["volumen"], e["disco2"]) for e in P.filas("SELECT * FROM escritorios")} == antes)
        real.cuando(lambda: not P.filas("SELECT 1 FROM escritorios WHERE estado NOT IN('apagado','error')"), 120)
        arranca(P, ids, vuelta)
        ok(f"{vuelta}: el punto sigue", P.filas("SELECT 1 FROM puntos WHERE escritorio=?", s))
        if con:
            t = mover("escritorio", ids["alli"], "Grande")
            ok("y se puede volver a mudar", t["fase"] == "hecho", f"{t}")
            arranca(P, {"alli": ids["alli"]}, "mudado otra vez")
        P.matar(signal.SIGTERM)


if __name__ == "__main__":
    try:
        main()
    except BaseException as err:
        real.malos += 1
        import traceback; traceback.print_exc()
        print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for x in real.Portal.todos:
            if x.p and x.p.poll() is None: x.p.kill(); x.p.wait()
        if not os.environ.get("DEJAR"):
            quitar(); sin_otro(); shutil.rmtree(CASA / "mudar-aparte", ignore_errors=True); shutil.rmtree(CASA / "mudar-copias", ignore_errors=True)
        print("TODO BIEN" if not real.malos else f"{real.malos} FALLOS")
        sys.exit(bool(real.malos))
