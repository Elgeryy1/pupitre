"""Prueba real de un Windows ya instalado y preparado con el CD de Pupitre: órdenes, tareas, prácticas, captura y espacio.
Entorno: INSTANCIA, PUERTO, ESCRITORIO (id), USUARIO y CLAVE (archivo con la contraseña de esa cuenta del portal; no se muestra). Windows no se instala solo: su licencia la acepta una persona."""
import hashlib, http.client, io, json, os, pathlib, sqlite3, sys, time, zipfile
from urllib.parse import quote
INST, PUERTO, E = os.environ.get("INSTANCIA", "windows"), int(os.environ.get("PUERTO", "8154")), os.environ["ESCRITORIO"]
DATOS, FOTOS = pathlib.Path.home() / "vdi/instancias" / INST, pathlib.Path.home() / "vdi/fotos" / INST
FOTOS.mkdir(parents=True, exist_ok=True)
malos, GALLETA = 0, ""


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, dato, flush=True)


def ped(metodo, ruta, d=None, crudo=None):
    global GALLETA
    c = http.client.HTTPConnection("127.0.0.1", PUERTO, timeout=300)
    c.request(metodo, "/api/" + ruta, crudo if crudo is not None else json.dumps(d or {}) if metodo == "POST" else None,
              {"Origin": f"http://127.0.0.1:{PUERTO}", "Cookie": GALLETA, **({} if crudo is not None else {"Content-Type": "application/json"})})
    r = c.getresponse(); x = r.read()
    if g := r.getheader("Set-Cookie"): GALLETA = g.split(";")[0]
    return r.status, json.loads(x) if "json" in (r.getheader("Content-Type") or "") else x


def bien(*a, **k):
    s, x = ped(*a, **k)
    if s >= 300: ok(f"{a[0]} {a[1]}", False, (s, x)); raise SystemExit(1)
    return x


def fila(sql, *a):
    db = sqlite3.connect(DATOS / "portal.db", timeout=10); db.row_factory = sqlite3.Row
    f = db.execute(sql, a).fetchone(); db.close(); return dict(f) if f else None


def espera(f, s=90):
    fin = time.time() + s
    while time.time() < fin:
        if v := f(): return v
        time.sleep(.3)
    return f()


def ps(orden, segundos=60):
    x = bien("POST", f"ordenes/{E}", {"orden": orden, "segundos": segundos, "root": True})
    return x


def ordenes():
    t = time.time(); x = ps("'ñandú €'; whoami; Write-Error 'mal'; [Environment]::OSVersion.Version.Build"); ok("orden con tildes, salida y error", "ñandú €" in x["salida"] and "mal" in x["salida"], (x, f"{time.time()-t:.1f} s"))
    x = ps("cmd /c exit 7"); ok("código de salida", x["codigo"] == 7, x)
    t = time.time(); x = ps("'antes'; Start-Process ping '-t','127.0.0.1' -NoNewWindow; Start-Sleep 60", 4); ok("se corta al pasarse de tiempo", x["codigo"] == 124 and time.time() - t < 20, (x, f"{time.time()-t:.1f} s"))
    x = ps("@(Get-Process ping -EA SilentlyContinue).Count"); ok("y no deja nada en marcha, y un error silenciado no cuenta", x["salida"].strip() == "0" and x["codigo"] == 0, x)
    s, x = ped("POST", f"ordenes/{E}", {"orden": "whoami"}); ok("sin administración, lo dice", s == 409 and "Windows" in x["error"], x)


def tareas():
    grande, chico = os.urandom(60 * 2**20), "Años, ñandús y €\r\n".encode()
    t = bien("POST", "tareas", {"titulo": "Prueba de Windows: ñ", "escritorios": [E], "recoge": True})["id"]
    for n, d in (("Leeme ñ.txt", chico), ("datos/grande [1].bin", grande), ("vacío.txt", b"")): bien("PUT", f"tareas/{t}/archivos?nombre={quote(n)}", crudo=d)
    yo = lambda: bien("GET", f"tareas/{t}")["personas"][0]
    a = time.time(); bien("POST", f"tareas/{t}/repartir"); espera(lambda: yo()["reparto"] in ("hecho", "error"), 200); x = yo(); ok("reparte 60 MB", x["reparto"] == "hecho", (x["reparto"], x["reparto_aviso"], f"{time.time()-a:.1f} s"))
    carpeta = bien("GET", f"tareas/{t}")["carpeta"]
    x = ps("$d=@(Get-ChildItem C:\\Users -Directory|%{Join-Path $_.FullName 'Desktop\\" + carpeta + "'}|?{Test-Path -LiteralPath $_})[0];Get-ChildItem -LiteralPath $d -Recurse|%{$h=if(-not $_.PSIsContainer){(Get-FileHash -LiteralPath $_.FullName).Hash};"
           "\"$($_.FullName.Substring($d.Length+1))|$h|$((Get-Acl -LiteralPath $_.FullName).Owner)\"};Set-Content -LiteralPath \"$d\\Entregar\\mio ñ.txt\" 'hecho en Windows' -Encoding UTF8;[IO.Directory]::CreateDirectory(\"$d\\Entregar\\sub\")|Out-Null;Copy-Item -LiteralPath \"$d\\datos\\grande [1].bin\" \"$d\\Entregar\\sub\\\"")["salida"]
    ok("llegan enteros, con tildes y corchetes", hashlib.sha256(grande).hexdigest().upper() in x and hashlib.sha256(chico).hexdigest().upper() in x and "grande [1].bin" in x and "vacío.txt" in x, x)
    ok("y son de quien usa el equipo", all("\\docente" in l for l in x.splitlines() if "|" in l))
    a = time.time(); bien("POST", f"tareas/{t}/recoger", {"escritorio": E}); espera(lambda: yo()["entrega"] in ("hecho", "vacia", "error"), 200); x = yo(); ok("recoge la entrega", x["entrega"] == "hecho", ({k: x[k] for k in ("entrega", "entrega_aviso", "n", "bytes")}, f"{time.time()-a:.1f} s"))
    z = zipfile.ZipFile(io.BytesIO(bien("GET", f"tareas/{t}/entregas.zip"))); d = {n.rsplit("/", 1)[-1]: z.read(n) for n in z.namelist()}
    ok("el zip lleva lo del alumno", b"hecho en Windows" in d.get("mio ñ.txt", b"") and d.get("grande [1].bin") == grande, sorted(z.namelist()))
    t2 = bien("POST", "tareas", {"titulo": "Otra vez", "escritorios": [E]})["id"]; bien("PUT", f"tareas/{t2}/archivos?nombre=a.txt", crudo=b"a"); bien("POST", f"tareas/{t2}/repartir"); ok("otra tarea seguida", espera(lambda: bien("GET", f"tareas/{t2}")["personas"][0]["reparto"] == "hecho"))
    x = ps("Remove-Item -LiteralPath \"$(@(Get-ChildItem C:\\Users -Directory|%{Join-Path $_.FullName 'Desktop\\" + carpeta + "'}|?{Test-Path -LiteralPath $_})[0])\" -Recurse; Get-ChildItem C:\\Users\\*\\Desktop\\'Otra vez'|Split-Path|%{Remove-Item \"$_\\Otra vez\" -Recurse}; @(Get-ChildItem C:\\ProgramData\\Pupitre\\paso-*).Count")
    ok("sin restos del reparto", x["salida"].strip() == "0", x)
    for i in (t, t2): bien("DELETE", f"tareas/{i}")


def practica():
    c = lambda tipo, pasa, tiempo=10, **k: ({"texto": f"{tipo} {k}"[:190], "puntos": 1, "tiempo": tiempo, "comprobacion": {"tipo": tipo, **k}}, pasa)
    ps("net user maria_pp /add /random >$null; net localgroup ventas_pp /add >$null; net localgroup ventas_pp maria_pp /add >$null; $u=(Get-CimInstance Win32_UserProfile|?{-not $_.Special}|sort LastUseTime -Desc)[0].LocalPath; 'uno   dos ñ' | Set-Content \"$u\\pp.txt\" -Encoding Unicode; 'raiz' | Set-Content C:\\pp.txt;"
       "$w='$l=New-Object Net.HttpListener;$l.Prefixes.Add(\"http://127.0.0.1:8089/\");$l.Start();while(1){$c=$l.GetContext();$b=[Text.Encoding]::UTF8.GetBytes(\"<h1>Hola ñ</h1>\");$c.Response.ContentType=\"text/html; charset=utf-8\";$c.Response.OutputStream.Write($b,0,$b.Length);$c.Response.Close()}'; Set-Content C:\\ProgramData\\pp-web.ps1 $w -Encoding UTF8;"
       "schtasks /create /tn pp-web /tr 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\\ProgramData\\pp-web.ps1' /sc once /st 00:00 /ru SYSTEM /f >$null; schtasks /run /tn pp-web >$null; Start-Sleep 3")
    casos = [c("archivo", True, ruta="~/pp.txt", contiene="uno dos ñ"), c("archivo", False, ruta="~/pp.txt", contiene="tres"), c("archivo", True, ruta="C:\\pp.txt", contiene="raiz"), c("archivo", False, ruta="~/no.txt", contiene=""),
             c("archivo", True, ruta="C:\\Windows", contiene=""), c("servicio", True, servicio="TermService", arranque=False), c("servicio", False, servicio="nada", arranque=False), c("servicio", True, servicio="Dnscache", arranque=True),
             c("puerto", True, puerto=3389, protocolo="tcp"), c("puerto", False, puerto=81, protocolo="tcp"), c("web", True, puerto=8089, camino="/", sitio="", contiene="Hola ñ"), c("web", False, puerto=81, camino="/", sitio="", contiene=""),
             c("usuario", True, usuario="maria_pp", grupo="ventas_pp"), c("usuario", False, usuario="nadie_pp", grupo=""), c("grupo", True, grupo="ventas_pp"), c("grupo", False, grupo="nada_pp"),
             c("paquete", True, paquete="Virtio-win-guest-tools"), c("paquete", False, paquete="LibreOffice"), c("permisos", None, ruta="C:\\pp.txt", modo="644", dueno="", grupo=""),
             c("orden", True, orden="(Get-Service TermService).Status", como="admin", codigo=0, salida="Running", compara="contiene"), c("orden", None, 3, orden="Start-Sleep 30", como="admin", codigo=0, salida="", compara="contiene"),
             c("orden", None, orden="whoami", como="persona", codigo=0, salida="", compara="contiene"), c("orden", False, orden="exit 3", como="admin", codigo=0, salida="", compara="contiene")]
    p = bien("POST", "practicas", {"titulo": "Windows", "criterios": [x for x, _ in casos]})["id"]
    a = time.time(); bien("POST", f"practicas/{p}/probar", {"escritorio": E, "pasada": "resuelta"}); r = espera(lambda: (lambda y: y if y["estado"] != "probando" else None)(bien("GET", f"practicas/{p}/prueba")), 300)
    for (x, pasa), y in zip(casos, r["criterios"] or []): ok(x["texto"], y["pasa"] is pasa, (y["pasa"], y["dice"], y["salida"][:160]) if y["pasa"] is not pasa or pasa is None else y["dice"])
    ok("la práctica entera", len(r["criterios"] or []) == len(casos), f"{time.time()-a:.1f} s para {len(casos)} comprobaciones")
    bien("DELETE", f"practicas/{p}")
    ps("schtasks /end /tn pp-web >$null; schtasks /delete /tn pp-web /f >$null; net user maria_pp /delete >$null; net localgroup ventas_pp /delete >$null; Remove-Item C:\\pp.txt,C:\\ProgramData\\pp-web.ps1,C:\\Users\\*\\pp.txt")


def lo_demas():
    s, x = ped("GET", f"escritorios/{E}/captura"); ok("captura", s == 200 and len(x) > 5000, len(x)); (FOTOS / "captura-windows.jpg").write_bytes(x) if s == 200 else None
    s, x = ped("GET", f"escritorios/{E}/miniatura"); ok("miniatura", s in (200, 204), s)
    def disco(): return bien("GET", f"discos/{E}")["ocupado"] / 2**20
    ps("$f=[IO.File]::Create('C:\\relleno.bin');$b=New-Object byte[] 1048576;(New-Object Random).NextBytes($b);1..1500|%{$f.Write($b,0,$b.Length)};$f.Close();Write-VolumeCache C", 110); lleno = disco(); ps("Remove-Item C:\\relleno.bin"); time.sleep(3)
    s, x = ped("POST", f"discos/{E}/liberar"); espera(lambda: fila("SELECT estado FROM escritorios WHERE id=?", E)["estado"] == "listo" and disco() < lleno - 1000, 120); ok("«liberar espacio» devuelve lo borrado", disco() < lleno - 1000, (s, f"{lleno:.0f} MB → {disco():.0f} MB"))


if __name__ == "__main__":
    bien("POST", "entrar", {"usuario": os.environ.get("USUARIO", "docente"), "clave": pathlib.Path(os.environ["CLAVE"]).read_text().strip()})
    for f in (ordenes, tareas, practica, lo_demas):
        if len(sys.argv) < 2 or f.__name__ in sys.argv[1:]:
            print("—", f.__name__)
            try: f()
            except SystemExit: pass
    print("FALLOS", malos); sys.exit(bool(malos))
