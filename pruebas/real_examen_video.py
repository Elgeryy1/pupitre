"""Prueba real de la grabación de exámenes: dos alumnos, reinicio del portal a mitad, vídeo que se reproduce en el navegador y quién no puede verlo.
Misma instancia y uso que real_examen.py."""
import json, os, pathlib, re, shutil, stat, subprocess, sys, tempfile, time
import real_examen as R
from real_examen import A, ANA, DATOS, DOC, DOS, E, EVA, INST, NADA, URL, a, adm, alumno, bd, bien, estado, examen, expect, foto, hasta, ok, pagina, puesto, sync_playwright, vm

VIDEOS = DATOS / "videos"
trozos = lambda x, i: bd("SELECT * FROM examen_videos WHERE examen=? AND escritorio=? ORDER BY desde", x, i)
video = lambda x, i: next(u for y in bien(DOC, "examenes") if y["id"] == x for u in y["puestos"] if u["escritorio"] == i)["video"]
mudos = []


def grabadores():
    """Los ffmpeg de esta instancia, y con qué prioridad corren."""
    g = subprocess.run(["systemctl", "--user", "show", f"vdi-{INST}", "-p", "ControlGroup", "--value"], capture_output=True, text=True).stdout.strip()
    l = [int(p) for p in pathlib.Path("/sys/fs/cgroup" + g + "/cgroup.procs").read_text().split()]
    return [p for p in l if pathlib.Path(f"/proc/{p}/comm").read_text().strip() == "ffmpeg"]


def trabaja(i, quien):
    """Algo que se pueda leer luego en el vídeo: una ventana que escribe, y ratos quietos."""
    vm(i, f"cat > /tmp/hace.sh <<'F'\nfor v in 1 2 3 4 5 6 7 8 9; do echo \"{quien}, paso $v, $(date +%T)\"; ls --color=always /etc | head -12; sleep 25; done\nF\nchmod 755 /tmp/hace.sh"); alumno(i, "setsid xfce4-terminal --geometry=100x30+80+60 -x bash /tmp/hace.sh >/dev/null 2>&1 &")


def principal(nav):
    for i in (A, E): bien(adm, f"escritorios/{i}/encender", {}) if estado(i) == "apagado" else None
    ok("dos escritorios en marcha", all(hasta(lambda: estado(i) == "listo", 120) is not None for i in (A, E)))
    pd = pagina(nav, DOC); pd.on("console", lambda m: mudos.append(m.text) if m.type == "error" else None); pd.goto(f"{URL}/#examenes"); pd.get_by_role("button", name="Preparar un examen").first.click(); d = pd.locator("dialog[open]")
    ok("viene apagada", not d.get_by_label("Grabar la pantalla de cada escritorio").is_checked()); d.get_by_label("Abrirlo con escritorio remoto").check(); d.get_by_label("Grabar la pantalla de cada escritorio").check(); ok("  y no casa con el escritorio remoto", not d.get_by_label("Abrirlo con escritorio remoto").is_checked())
    d.get_by_label("Grabar la pantalla de cada escritorio").scroll_into_view_if_needed(); foto(pd, "20-preparar-grabacion"); d.get_by_role("button", name="Cancelar").click()
    pa = pagina(nav, ANA); pa.goto(f"{URL}/consola?id={A}"); expect(pa.locator("#estado")).to_have_text("Conectado", timeout=30000)

    x = bien(DOC, "examenes", examen(titulo="Examen grabado", minutos=3, grabar=True, extra=[dict(persona=a, minutos=1)]))["id"]; time.sleep(5)
    ok("sin leer el aviso no se graba a nadie", trozos(x, A) == trozos(x, E) == [] and grabadores() == []); pa.locator(".panel-examen.antes").wait_for(timeout=15000); foto(pa, "21-aviso-consola"); ok("  y la pantalla que tenía abierta se cierra", pa.locator("#corte").is_visible())
    pe = pagina(nav, EVA, viewport={"width": 390, "height": 844}); pe.goto(URL); pe.locator(".graba-aviso button").wait_for(); foto(pe, "22-aviso-movil"); trabaja(A, "Ana"); trabaja(E, "Eva")
    pe.locator(".graba-aviso button").click(); hasta(lambda: puesto(x, E)["visto"], 10); ok("Eva lo confirma y se la graba solo a ella", hasta(lambda: trozos(x, E), 15) is not None and trozos(x, A) == [])
    pa.get_by_role("button", name="Enterado, entrar").click(); expect(pa.locator("#estado")).to_have_text("Conectado", timeout=30000); pa.locator(".senal.graba").wait_for(); ok("Ana lo confirma y entra", hasta(lambda: trozos(x, A), 15) is not None); pa.wait_for_timeout(1500)
    if pa.locator(".panel-examen button").is_visible(): pa.locator(".panel-examen button").click()
    foto(pa, "23-se-ve-todo-el-rato"); g = hasta(lambda: len(grabadores()) == 2, 10); ps = grabadores()
    ok("graba el servidor, con la prioridad más baja", g is not None and all(os.sched_getscheduler(p) == os.SCHED_IDLE for p in ps), [os.sched_getscheduler(p) for p in ps]); ok("  sin sonido ni nada más que imagen", all(b"-an" in pathlib.Path(f"/proc/{p}/cmdline").read_bytes().split(b"\0") for p in ps))
    ok("carpeta y archivos solo para el portal", stat.S_IMODE(VIDEOS.stat().st_mode) == 0o700 and {stat.S_IMODE(f.stat().st_mode) for f in VIDEOS.iterdir()} == {0o600}, [f.name for f in VIDEOS.iterdir()][:1])
    ANA(f"visores/{A}/programa", {}); ok("el panel dice que va bien", hasta(lambda: video(x, A)["va"] == video(x, E)["va"] == "graba", 10) is not None); pd.wait_for_timeout(2500); foto(pd, "24-panel-grabando")

    # Ana se va: se sigue grabando. Y ffmpeg se muere: se avisa, se apunta y vuelve solo
    pa.context.close(); time.sleep(12); ok("se desconecta y se sigue grabando", video(x, A)["va"] == "graba"); VIDEOS.chmod(0o500); os.kill(ps[0], 9)
    n = hasta(lambda: any(video(x, i)["va"] == "cortada" for i in (A, E)), 40); pd.wait_for_timeout(5000); aviso = pd.locator(".nota.mal").count(); foto(pd, "25-panel-cortada"); VIDEOS.chmod(0o700); m = hasta(lambda: video(x, A)["va"] == video(x, E)["va"] == "graba", 30); ok("si se corta, el docente lo ve y vuelve sola", n is not None and aviso and m is not None, f"avisa a los {n} s, vuelve en {m} s")
    antes = {i: puesto(x, i)["fin"] for i in (A, E)}; subprocess.run(["systemctl", "--user", "restart", f"vdi-{INST}"], check=True); hasta(lambda: DOC("estado")[0] == 200, 30)
    ok("tras reiniciar el portal sigue grabando", (n := hasta(lambda: len(grabadores()) == 2, 30)) is not None, f"{n} s"); ok("  con lo de antes recuperado", hasta(lambda: sum(not t["cerrado"] for i in (A, E) for t in trozos(x, i)) == 2, 20) is not None)
    s, r = EVA(f"escritorios/{E}/apagar", {}); ok("Eva apaga: no es un fallo", hasta(lambda: video(x, E)["va"] == "apagado", 60) is not None)
    hasta(lambda: estado(E) == "apagado", 90); s, r = EVA(f"escritorios/{E}/encender", {}); ok("  y se puede volver a encender", s < 300, r); ok("  y al encender vuelve", (n := hasta(lambda: video(x, E)["va"] == "graba", 90)) is not None, f"{n} s")

    ok("Eva acaba", hasta(lambda: puesto(x, E)["fase"] == "hecho", 240) is not None); ok("  Ana sigue con su tiempo extra y se la sigue grabando", puesto(x, A)["fase"] == "dentro" and video(x, A)["va"] == "graba"); ok("Ana acaba", hasta(lambda: puesto(x, A)["fase"] == "hecho", 150) is not None)
    ok("todo cerrado, sin procesos sueltos", hasta(lambda: not grabadores() and not bd("SELECT 1 FROM examen_videos WHERE cerrado=0"), 40) is not None)
    for i, q in ((A, "Ana"), (E, "Eva")):
        l, u = trozos(x, i), puesto(x, i); huecos = [round(q["desde"] - p["hasta"], 1) for p, q in zip(l, l[1:])]; print(f"    {q}: {len(l)} trozos, {sum(t['hasta'] - t['desde'] for t in l):.0f} s grabados de {u['fin'] - u['visto']:.0f}, {sum(t['bytes'] for t in l) / 1e6:.2f} MB, huecos {huecos}"); ok(f"{q}: nada antes del aviso ni después del final", l[0]["desde"] >= u["visto"] - .1 and max(t["hasta"] for t in l) <= u["fin"] + .1, f"{max(t['hasta'] for t in l) - u['fin']:.1f} s")
    ok("no hay archivos sueltos", {f.name for f in VIDEOS.iterdir()} == {t["archivo"] for t in bd("SELECT archivo FROM examen_videos")}); ok("el reinicio no cuenta como desconexión de Eva", puesto(x, E)["cortes"] <= 1, puesto(x, E)["cortes"])
    ver(nav, x, pd)


def ver(nav, x, pd):
    # Quién puede
    r = f"examenes/{x}/grabacion/{A}"
    for c, q in ((EVA, "otro alumno"), (ANA, "ni ella misma"), (DOS, "otro docente del grupo")): s, d = c(r); ok(f"no la ve: {q}", s == 403, d["error"])
    f = bien(DOC, r); u = f"examenes/grabacion/{f['pase']}/{f['trozos'][0]['n']}"; ok("ni con la dirección exacta del vídeo", EVA(u)[0] == 403 and DOS(u)[0] == 404)
    pe = pagina(nav, EVA); s = pe.goto(f"{URL}/api/{u}").status; ok("  ni en su navegador", s == 403, s); print("     marcas:", [m["texto"] for m in f["marcas"]])
    # Reproductor, con un trozo estropeado por en medio
    l = trozos(x, A); v = l[1] if len(l) > 2 else l[0]; copia = pathlib.Path(tempfile.mkdtemp()) / "x"; shutil.copy(VIDEOS / v["archivo"], copia)
    pd.reload(); pd.get_by_role("button", name="Ver grabación").first.wait_for(); t0 = time.time(); pd.get_by_role("button", name="Ver grabación").first.click(); w = pd.locator("dialog.reproductor"); w.wait_for(); vivo = "()=>[...document.querySelectorAll('.pantalla-video video')].find(v=>!v.hidden)"
    pd.wait_for_function(f"()=>{{const v=({vivo})();return v&&v.readyState>=2&&v.videoWidth>0}}", timeout=20000); print(f"    abrir el vídeo: {time.time() - t0:.2f} s"); ok("el vídeo se abre en el navegador", True, pd.evaluate(f"()=>{{const v=({vivo})();return [v.videoWidth,v.videoHeight,v.duration]}}")); foto(pd, "26-reproductor")
    luz = f"()=>{{const v=({vivo})(),c=document.createElement('canvas');c.width=c.height=40;const g=c.getContext('2d');g.drawImage(v,0,0,40,40);return g.getImageData(0,0,40,40).data.reduce((a,b)=>a+b)/6400}}"; ok("  y se ve algo, no una pantalla negra", pd.evaluate(luz) > 70, pd.evaluate(luz))
    rel = lambda: w.locator(".mandos-video .cuenta-atras").text_content(); h0 = rel(); w.get_by_role("button", name="Reproducir").click(); pd.wait_for_timeout(6000); h1 = rel(); ok("avanza", h1 != h0, f"{h0} -> {h1} en 6 s"); w.get_by_label("Velocidad").select_option("16"); t = time.time()
    n = hasta(lambda: w.get_by_role("button", name="Reproducir").is_visible(), 90); ok("llega al final sin tocar nada, saltando lo quieto", n is not None, f"{(f['hasta'] - f['desde']):.0f} s de examen en {time.time() - t:.0f} s, hasta las {rel()}"); foto(pd, "27-reproductor-final")
    m = w.locator(".marcas button.m-intento").first; m.click(); pd.wait_for_timeout(1500); ok("las marcas llevan a su momento", m.locator(".cuenta-atras").text_content()[:5] == rel()[:5], (m.text_content(), rel())); w.locator("input[type=range]").focus(); pd.keyboard.press("n"); pd.wait_for_timeout(800); foto(pd, "28-marca"); w.get_by_role("button", name="Cerrar").click()
    (VIDEOS / v["archivo"]).write_bytes(os.urandom(4000)); pd.get_by_role("button", name="Ver grabación").first.click(); w.wait_for(); pd.wait_for_function(f"()=>{{const v=({vivo})();return v&&v.readyState>=2&&v.videoWidth>0}}", timeout=20000); w.get_by_label("Velocidad").select_option("16"); w.get_by_role("button", name="Reproducir").click(); n = hasta(lambda: w.get_by_role("button", name="Reproducir").is_visible(), 90)
    fin = rel(); ok("con un trozo estropeado se ve el resto", n is not None and fin > time.strftime("%H:%M:%S", time.localtime(l[-1]["desde"])), fin); w.get_by_role("button", name="Cerrar").click(); shutil.copyfile(copia, VIDEOS / v["archivo"])
    # Descarga entera, conservar y borrar desde la página
    pd.get_by_role("button", name="Ver grabación").first.click(); w.wait_for()
    with pd.expect_download() as z: w.get_by_role("link", name="Descargar").click()
    y = pathlib.Path(z.value.path()); s = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(y)], capture_output=True, text=True).stdout or 0); real = l[-1]["hasta"] - l[0]["desde"]; ok("se descarga en un solo vídeo que dura lo mismo", abs(s - real) < 3, f"«{z.value.suggested_filename}», {s:.0f} s de {real:.0f}"); subprocess.run(["ffmpeg", "-v", "error", "-ss", str(s / 3), "-i", str(y), "-frames:v", "1", "-y", str(R.FOTOS / "29-fotograma.png")])
    ok("  y no deja copias", len(list(VIDEOS.iterdir())) == len(bd("SELECT 1 FROM examen_videos"))); w.get_by_role("button", name="Conservar…").click(); c = pd.locator("dialog[open]").last; c.get_by_label("Motivo").fill("Reclamación de la nota"); c.get_by_role("button", name="Conservar").click(); pd.wait_for_timeout(1500)
    ok("se conserva con motivo", puesto(x, A)["conservar"] == "Reclamación de la nota"); q = [z["que"] for z in bd("SELECT que FROM registro WHERE que LIKE '%rabación%' ORDER BY id")]; ok("Actividad lo apunta todo", all(any(t in y for y in q) for t in ("Ve la grabación de Ana", "Descarga la grabación de Ana", "Conserva la grabación de Ana")), q[-3:])
    m = pagina(nav, DOC, viewport={"width": 390, "height": 844}, color_scheme="dark"); m.goto(f"{URL}/#examenes"); m.get_by_role("button", name="Ver grabación").first.click(); m.locator("dialog.reproductor").wait_for(); m.wait_for_timeout(2500); foto(m, "30-reproductor-movil"); ok("cabe en el móvil", m.evaluate("(()=>{const d=document.querySelector('dialog.reproductor');return d.scrollWidth<=d.clientWidth})()"))
    g = pagina(nav, adm); g.goto(f"{URL}/#examenes"); g.get_by_role("button", name="Grabaciones").click(); g.locator("dialog[open]").wait_for(); foto(g, "31-ajustes"); g.context.close()
    # Días y borrado
    bd("UPDATE examen_videos SET hasta=hasta-40*86400, desde=desde-40*86400"); bien(adm, "examenes/grabaciones", dict(dias=30, tope=20, fps=1)); ok("a los 30 días se borra la de Eva y queda la conservada", trozos(x, E) == [] and {f.name for f in VIDEOS.iterdir()} == {t["archivo"] for t in trozos(x, A)})
    bien(DOC, f"examenes/{x}/desbloquear", {}); hasta(lambda: DOC(f"examenes/{x}", None, "DELETE")[0] == 200, 20); ok("al quitar el examen no queda nada", not list(VIDEOS.iterdir()) and not trozos(x, A) and not bd("SELECT 1 FROM examen_marcas WHERE examen=?", x))


if __name__ == "__main__":
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR"), args=["--no-sandbox"] if os.environ.get("SIN_CAJA") else [])
        try:
            if "ver" in sys.argv: p = pagina(nav, DOC); p.goto(f"{URL}/#examenes"); ver(nav, bd("SELECT id FROM examenes WHERE grabar=1 ORDER BY creado DESC")[0]["id"], p)
            else: principal(nav)
            mal = [m for m in mudos if "403" not in m and "decode" not in m.lower()]; ok("sin errores en las páginas ni quejas de la CSP", not R.errores and not [m for m in mal if "Content Security" in m or "TypeError" in m], (R.errores, mal[:4]))
        finally: nav.close()
    print("FALLOS:", R.comun.malos); sys.exit(R.comun.malos > 0)
