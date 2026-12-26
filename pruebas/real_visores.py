"""Prueba real de los visores: escritorio Debian de verdad, Chromium y un cliente SPICE mínimo (el saludo y los mensajes del protocolo real).
Para y arranca esa instancia de pruebas. Antes: VDI_PUERTO_SPICE=8195 VDI_PUERTO_RDP=8196 RAM=4096 bash pruebas/instancia.sh nueva visores 8095
Uso, con un Python que tenga Playwright: python pruebas/real_visores.py [consola] [sonido] [firefox] [spice] [pantallas] [rdp] [enlace] [permiso]
Instala dentro del escritorio de pruebas, con apt, lo que a la plantilla le falte (sonido, xclip, xrdp)."""
import array, base64, ssl
from comun_visores import *
from mi_ip import MIA
from playwright.sync_api import sync_playwright, expect
CHROME = str(next((pathlib.Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome")))
SEGUNDOS = int(os.environ.get("SEGUNDOS", "75"))
errores = []
unidad = lambda que: subprocess.run(["systemctl", "--user", "show", "-P", que, "vdi-" + INST], capture_output=True, text=True).stdout.strip()
ENTORNO = ["-p", "WorkingDirectory=" + unidad("WorkingDirectory"), "-p", "NoNewPrivileges=yes", *(x for v in unidad("Environment").split() for x in ("-E", v))]

# Recoge cada muestra que sale del navegador hacia el altavoz, desde el hilo de audio: medir desde la página perdería bloques cuando está ocupada.
MEDIDOR = """registerProcessor('medidor',class extends AudioWorkletProcessor{ constructor(){super();this.b=new Float32Array(4096);this.n=0}
  process([e],[s]){ for(let c=0;c<s.length;c++) if(e[c]) s[c].set(e[c]); if(e[0]) this.b.set(e[0],this.n); else this.b.fill(0,this.n,this.n+128); this.n+=128; if(this.n===4096){this.port.postMessage(this.b);this.n=0} return true } });"""
MEDIR = """window.medida=[]; window.tardes=[]; const AC=window.AudioContext; window.AudioContext=class extends AC{ constructor(o){ super(o); window.ctx=this;
  const g=this.createGain(); let ya=false; Object.defineProperty(this,'destination',{value:g});
  this.audioWorklet.addModule('data:text/javascript;base64,MEDIDOR').then(()=>{ const m=new AudioWorkletNode(this,'medidor',{outputChannelCount:[2]}); g.connect(m); m.connect(super.destination); m.port.onmessage=(e)=>{ if(ya||=e.data.some(x=>Math.abs(x)>0.01)) medida.push(e.data); }; }); } };
  const st=AudioBufferSourceNode.prototype.start; let fin=0; AudioBufferSourceNode.prototype.start=function(t){ if(Math.abs(t-fin)>1e-4||t<ctx.currentTime) tardes.push([+ctx.currentTime.toFixed(3),+(t-fin).toFixed(4),+(t-ctx.currentTime).toFixed(4)]); fin=t+this.buffer.duration; return st.call(this,t); };""".replace("MEDIDOR", base64.b64encode(MEDIDOR.encode()).decode())
# En un seno de 1 kHz la segunda diferencia está acotada: donde se pasa, hay un salto.
CONTAR = """()=>{ const a=new Float32Array(medida.reduce((n,x)=>n+x.length,0)); let o=0; for(const x of medida){a.set(x,o);o+=x.length}
  let ini=a.findIndex(x=>Math.abs(x)>0.01), fin=a.length-1; while(fin>0&&Math.abs(a[fin])<0.01) fin--;
  const donde=[]; let silencios=0,racha=0; for(let i=ini+2;i<fin;i++){ if(Math.abs(a[i]-2*a[i-1]+a[i-2])>0.03){donde.push(+((i-ini)/48000).toFixed(2));i+=100;} racha=Math.abs(a[i])<0.0005?racha+1:0; if(racha===48)silencios++; }
  return {segundos:+((fin-ini)/48000).toFixed(2), saltos:donde.length, donde:donde.slice(0,8), silencios, tardes:tardes.slice(0,12)}; }"""


def instalar(i, orden, paquetes):
    if not vm(i, f"which {orden}"):
        print(vm(i, f"apt-get update >/dev/null 2>&1; apt-get install -y --no-install-recommends {paquetes} 2>&1 | tail -1", 250))


def tono(i, s):
    vm(i, f"""python3 - <<'F'
import wave,struct,math
w=wave.open('/tmp/t.wav','wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
w.writeframes(b''.join(struct.pack('<hh',v,v) for v in [int(16000*math.sin(2*math.pi*k/48)) for k in range(48)])*1000*{s}); w.close()
F""")


def pagina(nav, api=None, guion=None, permisos=None, **mas):
    c = nav.new_context(**{"locale": "es-ES", "viewport": {"width": 1280, "height": 800}, "bypass_csp": bool(guion), **mas})      # el medidor de sonido va en una dirección data:
    if permisos:
        c.grant_permissions(permisos)
    if api:
        k, v = api.galleta.split("=", 1)
        c.add_cookies([{"name": k, "value": v, "url": URL}])
    p = c.new_page()
    p.on("pageerror", lambda e: errores.append(str(e)))
    if guion:
        p.add_init_script(guion)
    return p


def consola(p, i):
    p.goto(f"{URL}/consola?id={i}")
    expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000)
    p.wait_for_timeout(1500)


def programa(a, i):
    c, d = a(f"visores/{i}/programa", {})
    assert c == 200, d
    return leer_vv(d["contenido"])


def dentro_copia(i, t):
    alumno(i, f"printf '{t}' | setsid xclip -selection clipboard -i >/dev/null 2>&1 &")
    time.sleep(1)


def dentro_pega(i):
    return alumno(i, "timeout 6 xclip -selection clipboard -o")


def a_la_vez(f, g):
    r = []
    t = threading.Thread(target=lambda: r.append(f()))
    t.start()
    g()
    t.join()
    return r[0]


def espera_corte(f, s=12):
    t = time.time()
    while time.time() - t < s:
        if f():
            return round(time.time() - t, 1)
        time.sleep(.2)


def arrancar_portal():
    """La unidad de pruebas es de usar y tirar: al pararla se olvida, así que se vuelve a crear con el mismo entorno."""
    subprocess.run(["systemd-run", "--user", "--quiet", "--unit=vdi-" + INST, "--collect", *ENTORNO, "bash", str(pathlib.Path(__file__).with_name("portal.sh")), os.environ["VENV"] + "/bin/python" if "VENV" in os.environ else sys.executable.replace("venv-pruebas", "venv")], check=True)


def prueba_consola(nav, a, i):
    instalar(i, "xclip", "xclip")
    p = pagina(nav, a, permisos=["clipboard-read", "clipboard-write"]); consola(p, i)
    medida = lambda: alumno(i, "xrandr | grep '*'") or ""
    p.get_by_role("button", name="Pantalla", exact=True).click()
    p.get_by_label("Tamaño del escritorio").select_option("1600x900"); p.wait_for_timeout(3500)
    ok("tamaño fijo", "1600x900" in medida(), medida())
    p.set_viewport_size({"width": 1000, "height": 700}); p.wait_for_timeout(2500); ok("no cambia con la ventana", "1600x900" in medida())
    p.get_by_label("Tamaño del escritorio").select_option("ventana"); p.wait_for_timeout(3500); ok("vuelve a ajustarse", "1600x900" not in medida(), medida())
    p.keyboard.press("Escape")
    # Teclado táctil: el campo recibe el texto ya hecho, con tildes y símbolos.
    p.get_by_role("button", name="Teclado", exact=True).click()
    alumno(i, "rm -f ~/t.txt; setsid mousepad ~/t.txt >/dev/null 2>&1 &"); p.wait_for_timeout(5000)
    t = "¿Qué tal, señor Núñez? ¡Bien! @#~€{}[]|\\ <a href='x'>\"ü\" ÁÉ à ê ç Ç 1+1=2; a_b-c/d (ok) ^ ` º·"
    p.locator("#tactil").focus(); p.keyboard.insert_text(t); p.wait_for_timeout(2500)
    p.evaluate("""()=>{const t=document.getElementById('tactil'), pon=(v,c)=>{t.value=v;t.dispatchEvent(new InputEvent('input',{isComposing:c,bubbles:true}))}; let b=t.value; pon(b+'\\n',false); b=t.value; pon(b+'camion',true); pon(b+'camión ',false);}""")
    p.wait_for_timeout(800); p.get_by_role("button", name="Ctrl", exact=True).click(); p.keyboard.insert_text("s"); p.wait_for_timeout(1500)
    l = (alumno(i, "cat ~/t.txt") or "").split("\n")
    ok("teclado táctil", l[0] == t, l[0]); ok("el corrector cambia la palabra", l[-1].strip() == "camión", l[-1])
    # Solo mirar
    p.get_by_role("button", name="Pantalla", exact=True).click(); p.get_by_label("Solo mirar").check(); p.keyboard.press("Escape")
    antes = alumno(i, "xdotool getmouselocation"); p.mouse.move(300, 300); p.mouse.move(520, 410); p.wait_for_timeout(500)
    ok("solo mirar no mueve nada", alumno(i, "xdotool getmouselocation") == antes)
    p.get_by_role("button", name="Pantalla", exact=True).click(); p.get_by_label("Solo mirar").uncheck(); p.keyboard.press("Escape")
    # Portapapeles sin pulsar nada (127.0.0.1 cuenta como sitio seguro)
    p.mouse.move(400, 10); p.evaluate("navigator.clipboard.writeText('copiado fuera\\ny más')"); p.mouse.move(400, 300); p.wait_for_timeout(900)
    x = dentro_pega(i); ok("lo de fuera entra solo", x == "copiado fuera\ny más", repr(x))
    dentro_copia(i, "copiado dentro ñ"); p.wait_for_timeout(700); x = p.evaluate("navigator.clipboard.readText()"); ok("lo de dentro sale solo", x == "copiado dentro ñ", repr(x))
    # Corte de red
    subprocess.run(["systemctl", "--user", "stop", "vdi-" + INST]); expect(p.locator("#red")).to_be_visible(timeout=20000); p.wait_for_timeout(4000); p.screenshot(path=FOTOS / "r1-corte.png")
    ok("avisa y cuenta atrás", "Reintento en" in p.locator("#red-texto").text_content(), p.locator("#red-texto").text_content())
    arrancar_portal(); expect(p.locator("#estado")).to_have_text("Conectado", timeout=30000); ok("vuelve solo", p.locator("#red").is_hidden()); p.context.close()
    # Móvil
    w = pagina(nav, a, viewport={"width": 390, "height": 780}, has_touch=True, is_mobile=True); consola(w, i)
    w.get_by_role("button", name="Teclado", exact=True).click(); w.wait_for_timeout(600); w.screenshot(path=FOTOS / "r2-movil.png")
    ok("teclas en el móvil", w.locator("#teclas").is_visible() and w.evaluate("document.activeElement.id") == "tactil")
    ancho = w.evaluate("Math.max(...[...document.querySelectorAll('.barra button')].filter(b=>b.offsetWidth).map(b=>b.getBoundingClientRect().right))"); ok("la barra cabe", ancho <= 390, ancho)
    w.context.close()


def oir(nav, a, i, empezar):
    """Lo que sale hacia el altavoz, y cuántos saltos («de_origen») traía ya lo que mandó la máquina."""
    p, crudo = pagina(nav, a, MEDIR), []
    p.on("websocket", lambda w: w.on("framereceived", lambda d: crudo.append(d if isinstance(d, bytes) else d.body)) if w.url.endswith("/sonido") else None)
    consola(p, i); p.mouse.click(700, 300); p.wait_for_timeout(1000); empezar(); p.wait_for_timeout(SEGUNDOS * 1000 + 8000)
    r = p.evaluate(CONTAR); p.context.close()
    v = array.array("h", b"".join(crudo))[::2]
    while v and abs(v[-1]) < 300:
        v.pop()
    k, n = next((k for k, x in enumerate(v) if abs(x) > 300), 0) + 2, 0
    while k < len(v):
        if abs(v[k] - 2 * v[k - 1] + v[k - 2]) > 1000:
            n, k = n + 1, k + 100
        k += 1
    return {**r, "de_origen": n}


def prueba_sonido(nav, a, i):
    instalar(i, "aplay", "alsa-utils"); tono(i, SEGUNDOS)
    r = oir(nav, a, i, lambda: alumno(i, "setsid aplay -q /tmp/t.wav >/dev/null 2>&1 &"))
    ok(f"{SEGUNDOS} s de sonido sin cortes", abs(r["segundos"] - SEGUNDOS) < .3 and r["silencios"] == 0 and r["saltos"] <= r["de_origen"] <= 1, r)


def prueba_firefox(nav, a, i):
    """En un escritorio de 2 GB, lo normal: con 1 GB, Firefox lo deja sin memoria. En su primer arranque el escritorio puede cortar
    un momento (se ve en «de_origen»), así que esa pasada solo se enseña y se exige la segunda. El navegador no puede añadir cortes en ninguna."""
    a(f"escritorios/{i}/apagar", {}); esperar(a, i, "apagado"); f = escritorio(a, "Firefox", ram=2048)
    if not vm(f, "which wpctl"):            # lo que ya lleva plantilla/user-data, para una plantilla anterior
        instalar(f, "wpctl", "pipewire pipewire-alsa pipewire-pulse wireplumber dbus-user-session rtkit alsa-utils")
        a(f"escritorios/{f}/apagar", {}); esperar(a, f, "apagado"); escritorio(a, "Firefox"); time.sleep(4)
    alumno(f, "wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0"); tono(f, SEGUNDOS)
    alumno(f, "mkdir -p /tmp/ff; echo 'user_pref(\"media.autoplay.default\", 0);' > /tmp/ff/user.js; echo '<audio src=t.wav autoplay controls>' > /tmp/t.html")
    for vez in (1, 2):
        r = oir(nav, a, f, lambda: alumno(f, "setsid firefox-esr --no-remote --profile /tmp/ff file:///tmp/t.html >/dev/null 2>&1 &"))
        alumno(f, "pkill firefox"); time.sleep(2)
        if vez == 1:
            print("DATO  Firefox, primera vez", r, flush=True)
        ok("el navegador no añade cortes", r["saltos"] <= r["de_origen"])
    ok("Firefox suena sin cortes", abs(r["segundos"] - SEGUNDOS) < .5 and r["silencios"] == 0 and r["saltos"] == 0, r)
    a(f"escritorios/{f}", metodo="DELETE"); time.sleep(3)


def prueba_spice(nav, a, i):
    instalar(i, "xclip", "xclip"); vv = programa(a, i); p = Principal(vv)
    ok("saludo y canales", p.agente == 1 and {(2, 0), (3, 0), (5, 0), (9, 0)} <= set(p.canales), p.canales)
    x = lambda: "keepalive" in subprocess.run(["ss", "-Htno", "state", "established", f"( sport = :{vv['proxy'].rsplit(':', 1)[1]} )"], capture_output=True, text=True).stdout
    ok("se vigila que el programa sigue ahí", espera_corte(x) is not None)
    p.del_agente(CAPS); p.al_agente(CAPS, struct.pack("<II", 1, 0b1100110)); ok("agente", p.del_agente(CAPS))
    im = Canal(vv, IMAGEN, 0, p.sesion); im.mandar(101, struct.pack("<BqBi", 1, 20 << 20, 1, 8 << 20)); im.leer_siempre()
    p.al_agente(MONITORES, struct.pack("<II", 1, 1) + struct.pack("<IIIii", 900, 1440, 32, 0, 0)); p.del_agente(3); time.sleep(4)
    ok("tamaño e imagen", (1440, 900) in im.tamanos and im.octetos > 100000, (im.tamanos, im.octetos))
    u = Canal(vv, USB, 0, p.sesion); ok("USB saluda", b"usb-redir" in (u.recibir(4) or (0, b""))[1])
    tono(i, 5); s = Canal(vv, AUDIO, 0, p.sesion); alumno(i, "setsid aplay -q /tmp/t.wav >/dev/null 2>&1 &"); n, t = 0, time.time()
    while time.time() - t < 7:
        x = s.recibir(1); n += len(x[1]) - 4 if x and x[0] == 101 and x[1][4:].strip(b"\0") else 0
    ok("sonido", n >= 4.9 * 192000, f"{n / 192000:.2f} s")
    q = pagina(nav, a); consola(q, i); p.recibir(.2)
    dentro_copia(i, "los dos a la vez ñ€"); q.wait_for_timeout(1500)
    ok("dentro -> navegador, con el programa abierto", q.locator("#texto").input_value() == "los dos a la vez ñ€"); ok("dentro -> programa", p.pegar() == "los dos a la vez ñ€")
    p.copiar("desde el programa áé\nsegunda"); time.sleep(.5); x = a_la_vez(lambda: dentro_pega(i), p.entregar); ok("programa -> dentro", x == "desde el programa áé\nsegunda", repr(x))
    q.get_by_role("button", name="Portapapeles", exact=True).click(); q.get_by_label("Texto compartido").fill("del navegador\ncon dos líneas"); q.get_by_role("button", name="Enviar al escritorio").click(); q.wait_for_timeout(700)
    x = dentro_pega(i); ok("navegador -> dentro", x == "del navegador\ncon dos líneas", repr(x)); ok("navegador -> programa", p.pegar() == x); q.context.close()
    # La ficha: ni segunda sesión, ni otra dirección, ni otro destino
    for que, f in (("segunda sesión", lambda: Principal(vv)), ("otra dirección", lambda: Canal(vv, IMAGEN, 0, p.sesion, desde="127.0.0.9")), ("ficha inventada", lambda: Principal({**vv, "host": "pupitre-" + "0" * 48})), ("otro destino", lambda: Principal({**vv, "host": "127.0.0.1", "port": PUERTO}))):
        try:
            f(); ok(que + " rechazada", False)
        except (ConnectionError, PermissionError) as err:
            ok(que + " rechazada", True, err)
    p.s.close(); n = espera_corte(lambda: "fin" in im.tipos); ok("al cerrar el principal se cortan los demás", n is not None, n)


def prueba_pantallas(nav, a, i):
    a(f"visores/{i}", {"pantallas": 2}); a(f"escritorios/{i}/apagar", {}); esperar(a, i, "apagado"); escritorio(a); time.sleep(4)
    vv = programa(a, i); p = Principal(vv); p.del_agente(CAPS)
    ims = [Canal(vv, IMAGEN, n, p.sesion) for n in (0, 1)]
    for im in ims:
        im.mandar(101, struct.pack("<BqBi", 1, 20 << 20, 1, 8 << 20)); im.leer_siempre()
    for q, hay in (([(1280, 800, 0, 0), (1366, 768, 1280, 0)], ("1280x800+0+0", "1360x768+1280+0")), ([(1280, 800, 0, 0)], ("1280x800+0+0", "Virtual-2 disconnected")), ([(1024, 700, 0, 0), (1280, 720, 1024, 0)], ("1024x700+0+0", "1280x720+1024+0"))):
        p.al_agente(MONITORES, struct.pack("<II", len(q), 1) + b"".join(struct.pack("<IIIii", h, w, 32, x, y) for w, h, x, y in q)); p.del_agente(3); time.sleep(6)
        x = alumno(i, "xrandr | grep conn"); ok(f"{len(q)} pantallas", all(h in x for h in hay), x.replace("\n", " | "))
    ok("la segunda llega al programa", (1280, 720) in ims[1].tamanos, ims[1].tamanos)
    p.s.close(); time.sleep(5); ok("al salir queda una", "Virtual-2 disconnected" in alumno(i, "xrandr | grep conn"))


def prueba_rdp(nav, a, i):
    a(f"visores/{i}", {"rdp": True, "rdp_usuario": "alumno"}); a(f"escritorios/{i}/apagar", {}); esperar(a, i, "apagado"); t = time.time(); escritorio(a); print("arranque", round(time.time() - t, 1), "s")
    x = vm(i, "for h in 10.0.2.2/22 10.0.2.2/8088 10.0.2.3/53 " + MIA + "/22 10.77.0.1/22; do timeout 3 bash -c \"exec 3<>/dev/tcp/$h\" 2>/dev/null && echo ABIERTO $h; done; curl -sS -m 10 -o /dev/null -w '%{http_code}' https://deb.debian.org/")
    ok("la segunda tarjeta no lleva a ningún sitio e internet sigue", x == "200", x)
    instalar(i, "xrdp", "xrdp xorgxrdp"); vm(i, "systemctl enable --now xrdp"); time.sleep(3)
    c, d = a(f"visores/{i}/rdp", {}); assert c == 200, d
    ficha = next(l for l in d["contenido"].split("\r\n") if l.startswith("loadbalanceinfo")).split(":s:")[1].encode()

    def entrar(f):
        s, cuerpo = socket.create_connection(("127.0.0.1", int(d["contenido"].split("\r\n")[0].rsplit(":", 1)[1])), 10), f + b"\r\n" + struct.pack("<BBHI", 1, 0, 8, 1)
        s.sendall(struct.pack(">BBHBBHHB", 3, 0, 11 + len(cuerpo), 6 + len(cuerpo), 0xE0, 0, 0, 0) + cuerpo)
        return s, s.recv(100)
    s, r = entrar(ficha); ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    z = ctx.wrap_socket(s); ok("xrdp contesta y negocia TLS a través del portal", r[11] == 2, z.version())
    ok("ficha inventada", entrar(b"Cookie: msts=pupitre-" + b"0" * 48)[1] == b"")
    ok("no queda ningún paso abierto", subprocess.run("ss -Htlnp | grep -c qemu", shell=True, capture_output=True, text=True).stdout.strip() == "0")


def prueba_aislamiento(nav, a, i):
    """Con la tarjeta de RDP puesta, dos escritorios siguen sin verse y sin ver al servidor."""
    a(f"visores/{i}", {"rdp": True}); a(f"escritorios/{i}/apagar", {}); esperar(a, i, "apagado"); escritorio(a)
    j = escritorio(a, "Vecino", visores={"rdp": True})
    for x in (i, j):
        # Con el equipo cargado tarda en abrir el puerto, y sin él abierto lo de abajo no probaría nada.
        vm(x, "cd /tmp; setsid python3 -m http.server 8000 >/dev/null 2>&1 & n=0; until curl -s -m 2 -o /dev/null http://127.0.0.1:8000/; do n=$((n+1)); [ $n -lt 60 ] || break; sleep .5; done", 90)
    ips = lambda x: vm(x, "ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1").split()
    ok("cada uno se oye a sí mismo", all(vm(x, "curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/") == "200" for x in (i, j)))
    # En un servidor que es él mismo una máquina virtual, su dirección puede ser la que el escritorio tiene en la tarjeta de RDP.
    mias = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], capture_output=True, text=True, check=True).stdout.split()
    otra = next(z for z in [MIA] + [t.split("/")[0] for t in mias if "/" in t] if not z.startswith(("10.0.2.", "10.77.")))
    for x, y in ((i, j), (j, i)):
        suya = next(z for z in ips(y) if z.startswith("10.77."))
        ok("por la tarjeta normal sale a internet", vm(x, "n=$(ip -o -4 addr | awk '/10.77/{print $2}'); curl -s -m 9 --interface $n -o /dev/null -w '%{http_code}' https://deb.debian.org/") == "200")
        r = vm(x, f"for d in 'eth {suya}' 'rdp 10.0.2.2' 'rdp 10.0.2.3' 'rdp {suya}' 'rdp {otra}' 'rdp 1.1.1.1'; do set -- $d; n=$(ip -o -4 addr | awk -v r=$1 '($4 ~ /^10.0.2/)==(r==\"rdp\"){{if($2!=\"lo\")print $2}}' | head -1); for p in 22 80 3389 8000 8088; do curl -s -m 2 --interface $n -o /dev/null http://$2:$p/ && echo LLEGA $d $p; done; done; echo fin", 90)
        ok("no llega a ningún sitio", r == "fin", r)
    a(f"escritorios/{j}", metodo="DELETE")
    for _ in range(100):
        if not any(e["id"] == j for e in a("estado")[1]["escritorios"]):
            break
        time.sleep(.3)


def prueba_enlace(nav, a, i):
    ruta = a(f"visores/{i}/enlace", {"dias": 1})[1]["ruta"]
    p = pagina(nav); pide = []; p.on("request", lambda r: pide.append(r.url)); p.on("websocket", lambda w: pide.append(w.url))
    a(f"escritorios/{i}/apagar", {}); esperar(a, i, "apagado")
    p.goto(URL + ruta); expect(p.get_by_role("heading", name="El escritorio está parado")).to_be_visible(); p.get_by_role("button", name="Iniciar", exact=True).click()
    expect(p.locator("#estado")).to_have_text("Conectado", timeout=60000); ok("enciende y abre sin cuenta", esperar(a, i, "listo"))
    ok("la ficha no va en ninguna dirección", not any(ruta.split("#")[1] in u.split("#")[0] for u in pide))
    b = vm(i, "cat /proc/sys/kernel/random/boot_id"); p.get_by_role("button", name="Forzar reinicio").click(); p.get_by_role("button", name="Reiniciar", exact=True).click(); time.sleep(3)
    ok("fuerza el reinicio", esperar(a, i, "listo") and vm(i, "cat /proc/sys/kernel/random/boot_id") != b)
    s = Api(); ok("nada más", s("estado")[0] == 401 and s(f"escritorios/{i}/apagar", {})[0] == 401)
    p.wait_for_timeout(3000); ok("sigue conectado", p.locator("#corte").is_hidden()); p.screenshot(path=FOTOS / "r3-enlace.png")
    a(f"visores/{i}/enlace", metodo="DELETE"); t = time.time(); expect(p.get_by_role("heading", name="Este enlace ya no sirve")).to_be_visible(timeout=20000); ok("al quitarlo se corta", True, f"{time.time() - t:.1f} s")
    p.screenshot(path=FOTOS / "r4-enlace-caducado.png"); p.context.close()


def prueba_permiso(nav, a, i):
    """Al cerrar la sesión del portal se cortan el programa, el sonido y la pantalla."""
    b = Api(); b("entrar", {"usuario": "docente", "clave": (DATOS / "clave-prueba").read_text()})
    vv = programa(b, i); p = Principal(vv); im = Canal(vv, IMAGEN, 0, p.sesion); im.mandar(101, struct.pack("<BqBi", 1, 20 << 20, 1, 8 << 20)); im.leer_siempre()
    q = pagina(nav, b); cerrados = []; q.on("websocket", lambda w: w.on("close", lambda _: cerrados.append(w.url.rsplit("/", 1)[1]))); consola(q, i); q.mouse.click(600, 300); q.wait_for_timeout(1500)
    q.route("**/api/estado", lambda r: r.fulfill(status=503, json={"error": "x"}))         # la página no se entera: tiene que cortar el portal
    b("salir", {}); n = espera_corte(lambda: "fin" in im.tipos); q.wait_for_timeout(6000)
    ok("se corta el programa", n is not None, n); ok("se cortan pantalla y sonido", {"pantalla", "sonido"} <= set(cerrados), cerrados); q.context.close()


if __name__ == "__main__":
    todas = [k[7:] for k in globals() if k.startswith("prueba_")]
    api = admin(); escr = escritorio(api)
    with sync_playwright() as pw:
        navegador = pw.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        for x in sys.argv[1:] or todas:
            print("==", x, flush=True)
            try:
                globals()["prueba_" + x](navegador, api, escr)
            except Exception as err:
                ok(x, False, repr(err)[:600])
            escritorio(api)
        navegador.close()
    ok("sin errores en las páginas", not errores, errores[:4])
    import comun_visores
    print("Fallos:", comun_visores.malos); sys.exit(bool(comun_visores.malos))
