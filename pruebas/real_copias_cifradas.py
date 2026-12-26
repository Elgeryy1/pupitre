"""Copias cifradas con máquinas y discos reales: se copia un portal con escritorios dentro y se restaura por consola en limpio,
con la clave buena, con una mala y con un trozo estropeado. Solo en una máquina desechable: quita la instancia al acabar.

    VDI_PRUEBA_PORTAL=…/pupitre python pruebas/real_copias_cifradas.py

La clave de prueba se saca al azar y no se escribe en ningún archivo."""
import hashlib, json, os, pathlib, secrets, shutil, signal, subprocess, sys, time
import real_almacenaje as real

ok, CASA = real.ok, real.CASA
PUERTO = int(os.environ.get("PUERTO", "8181"))
FRASE, MALA = secrets.token_urlsafe(18), secrets.token_urlsafe(18)


def virsh(*a):
    return subprocess.run(["virsh", "-c", "qemu:///system", *a], capture_output=True, text=True, check=True).stdout


def quitar():
    subprocess.run(["bash", str(real.AQUI / "pruebas/instancia.sh"), "quitar", "cifra"], check=True)


def consola(P, que, copia, clave=None, entrada=""):
    env = {k: v for k, v in P.env.items() if k != "VDI_CLAVE_COPIAS"}
    if clave is not None:
        env["VDI_CLAVE_COPIAS"] = clave
    r = subprocess.run([os.environ["VDI_PRUEBA_PORTAL"], "copias", que, str(copia)], env=env, input=entrada, capture_output=True, text=True, timeout=1500)
    texto = (r.stdout + r.stderr).strip()
    print(f"     $ pupitre copias {que} → {r.returncode}: " + texto[-700:].replace("\n", " | "), flush=True)
    return r.returncode, texto


def manifiesto(copia):
    return json.loads((copia / "manifiesto.json").read_text())


def copiar(P):
    antes = {p.name for p in (CASA / "cifra-copias").glob("copia-*")}
    t = time.time()
    P("POST", "copias", espera=202)
    while P("GET", "copias")["trabajo"]:
        time.sleep(0.5)
    nuevas = sorted(p for p in (CASA / "cifra-copias").glob("copia-*") if p.name not in antes)
    assert len(nuevas) == 1, ("no hay copia nueva", P("GET", "copias")["aviso"])
    print(f"     copia en {time.time() - t:.1f} s", flush=True)
    return nuevas[0]


def con_la_frase(carpeta):
    """Archivos de la carpeta que llevan la frase escrita tal cual."""
    f = FRASE.encode()
    mal = []
    for p in carpeta.rglob("*"):
        if p.is_file() and not p.is_symlink():
            with p.open("rb") as x:
                resto = b""
                while trozo := x.read(1 << 20):
                    if f in resto + trozo:
                        mal.append(str(p.relative_to(carpeta)))
                        break
                    resto = trozo[-len(f):]
    return mal


def nada_hecho(P, que):
    discos = [n for n in P.m.volumenes() if n.startswith("vdicifra-")]
    ok(f"{que}: no deja ni portal ni discos", not (P.datos / "portal.db").exists() and not discos, f"{discos}")


def main():
    CASA.mkdir(parents=True, exist_ok=True)
    quitar()
    copias, aparte = CASA / "cifra-copias", CASA / "cifra-aparte"
    shutil.rmtree(aparte, ignore_errors=True)
    P = real.Portal("cifra", PUERTO)
    P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=real.CLAVE))
    ana = P("POST", "personas", dict(usuario="ana", nombre="Ana", grupo="G", rol="alumno"))["id"]
    marca = "marca-" + secrets.token_hex(12)
    a = P.crear(dueno=ana, nombre="Parado")
    P.vm(a, f"echo {marca} > /home/alumno/nota; sync")
    P.apagar(a)
    b = P.crear(dueno=ana, nombre="Encendido")
    P.vm(b, f"echo {marca}-vivo > /home/alumno/nota; sync")

    print("— Copia cifrada", flush=True)
    aj = P("GET", "copias")["ajustes"]
    P("POST", "copias/ajustes", {**{k: aj[k] for k in ("activa", "cada", "dia", "hora", "conservar", "carpeta")}, "cifrado": FRASE})
    ok("los ajustes dicen que se cifra y no devuelven la clave", P("GET", "copias")["cifrado"] is True and FRASE not in json.dumps(P("GET", "copias")))
    d = copiar(P)
    m = manifiesto(d)
    ok("la copia está cifrada y no se salta nada", bool(m.get("cifrado")) and not m["saltados"], f"{len(m['discos'])} discos {m['saltados']}")
    archivos = [x["archivo"] for x in m["discos"]] + [m["base"]["archivo"], m["datos"]["archivo"]]
    cabezas = {n: (d / n).read_bytes()[:8] if (d / n).stat().st_size < 1 << 24 else (d / n).open("rb").read(8) for n in archivos}
    ok("todos los archivos llevan la marca de cifrado", all(c == b"PUPCIF1\n" for c in cabezas.values()), f"{cabezas}")
    ok("la clave no está escrita ni en la copia ni en los datos del portal", not con_la_frase(d) and not con_la_frase(P.datos), f"{con_la_frase(d)} {con_la_frase(P.datos)}")
    listar, texto = consola(P, "listar", copias)
    ok("la consola la lista como cifrada", listar == 0 and "cifrada" in texto)
    ok("comprobar la da por buena sin clave", consola(P, "comprobar", d)[0] == 0)

    print("— Recuperar un escritorio suelto desde el portal", flush=True)
    P("DELETE", f"escritorios/{a}"); P.hasta(a, "papelera")
    x = next(x for x in P("GET", "papelera") if x["nombre"] == "Parado")
    P("DELETE", f"papelera/{x['id']}"); real.cuando(lambda: not P.e(a))
    P("POST", f"copias/{d.name}/recuperar", dict(escritorio=a), espera=202)
    while P("GET", "copias")["trabajo"]:
        time.sleep(0.5)
    ok("uno borrado del todo vuelve desde la copia cifrada", bool(P.e(a)), P("GET", "copias")["aviso"]["texto"])
    P.encender(a); ok("con lo suyo dentro", P.vm(a, "cat /home/alumno/nota") == marca); P.apagar(a)
    P.coherente("tras recuperar uno")
    m1_ids = {e["id"] for e in m["escritorios"]}
    P.apagar(b)
    P.matar(signal.SIGTERM)

    print("— Desastre: no queda nada", flush=True)
    copias.rename(aparte)
    quitar()
    d = aparte / d.name
    ok("todo borrado", not P.mios() and not P.datos.exists())

    print("— Clave mala", flush=True)
    rc, texto = consola(P, "restaurar", d, clave=MALA)
    ok("con una clave mala se niega y lo dice", rc != 0 and "Esa no es la clave de esta copia" in texto)
    nada_hecho(P, "clave mala")
    rc, texto = consola(P, "restaurar", d, entrada=MALA + "\n")
    ok("escrita a mano, igual", rc != 0 and "Esa no es la clave de esta copia" in texto)
    rc, texto = consola(P, "restaurar", d, entrada="")
    ok("sin escribir nada se niega", rc != 0 and "clave" in texto.lower())
    nada_hecho(P, "sin clave")

    print("— Copia estropeada, con la clave buena", flush=True)
    grande = max(m["discos"], key=lambda x: x["bytes"])["archivo"]

    def estropeada(nombre, tocar):
        otra = aparte / nombre / d.name
        shutil.copytree(d, otra)
        tocar(otra)
        return otra

    def byte(otra):
        with (otra / grande).open("r+b") as f:
            f.seek((otra / grande).stat().st_size // 2)
            c = f.read(1)
            f.seek(-1, 1)
            f.write(bytes([c[0] ^ 1]))

    def corte(otra):
        os.truncate(otra / grande, (otra / grande).stat().st_size - 100000)

    def rehecho(otra):
        """Cambia un trozo y rehace las huellas, como quien quiere colar algo: la firma con clave tiene que verlo."""
        byte(otra)
        j = manifiesto(otra)
        h = hashlib.sha256()
        with (otra / grande).open("rb") as f:
            while trozo := f.read(1 << 20):
                h.update(trozo)
        next(x for x in j["discos"] if x["archivo"] == grande)["sha256"] = h.hexdigest()
        j.pop("firma", None)
        j["firma"] = hashlib.sha256(json.dumps(j, sort_keys=True).encode()).hexdigest()
        (otra / "manifiesto.json").write_text(json.dumps(j))

    for nombre, tocar, dice in (("byte", byte, grande), ("corte", corte, grande), ("rehecho", rehecho, "manifiesto no coincide con la clave")):
        otra = estropeada(nombre, tocar)
        if nombre != "rehecho":
            rc, texto = consola(P, "comprobar", otra)
            ok(f"{nombre}: comprobar dice qué archivo está mal", rc != 0 and grande in texto)
        else:
            print("     (comprobar no usa la clave; con las huellas rehechas dice:)", flush=True)
            consola(P, "comprobar", otra)
        rc, texto = consola(P, "restaurar", otra, clave=FRASE)
        ok(f"{nombre}: restaurar se niega y lo dice", rc != 0 and dice in texto)
        nada_hecho(P, nombre)
        shutil.rmtree(otra.parent)

    print("— Restaurar en limpio con la clave buena", flush=True)
    t = time.time()
    rc, texto = consola(P, "restaurar", d, entrada=FRASE + "\n")
    ok("restaurado escribiendo la clave", rc == 0, f"{time.time() - t:.1f} s")
    ok("la clave no aparece en lo que dice la consola ni en los datos", FRASE not in texto and not con_la_frase(P.datos), f"{con_la_frase(P.datos)}")
    P.arrancar(); P("POST", "entrar", dict(usuario="jefa", clave=real.CLAVE))
    ok("los mismos escritorios", {e["id"] for e in P.filas("SELECT id FROM escritorios")} == m1_ids)
    P.coherente("en el portal restaurado")
    for i, que in ((a, marca), (b, marca + "-vivo")):
        real.cuando(lambda: P.e(i)["estado"] == "apagado")
        P.encender(i)
        ok("arranca con lo que tenía dentro", P.vm(i, "cat /home/alumno/nota") == que)
        P.apagar(i)
    d2 = copiar(P)
    ok("la copia siguiente sigue cifrada con la misma clave", manifiesto(d2).get("cifrado", {}).get("id") == m["cifrado"]["id"])
    ok("y se comprueba bien", consola(P, "comprobar", d2)[0] == 0)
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
            if x.p and x.p.poll() is None:
                x.p.kill()
        quitar()
        shutil.rmtree(CASA / "cifra-aparte", ignore_errors=True)
        print("TODO BIEN" if not real.malos else f"{real.malos} FALLOS")
        sys.exit(bool(real.malos))
