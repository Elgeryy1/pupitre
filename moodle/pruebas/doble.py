"""Hace de Pupitre para probar los plugins sin escritorios de verdad: cumple moodle/PUPITRE.md, firmas incluidas, y sirve de ejemplo de ese lado.

Cada «escritorio» es una nota de texto. Entregar copia la nota; lo que se cambie después no llega a lo entregado. Si la nota contiene FALLA, no se
puede guardar. El tamaño del recibo es inventado; la huella es la de la nota. Solo biblioteca estándar. Escucha en 8147 y guarda en /datos."""
import hashlib, hmac, html, http.server, json, os, re, secrets, threading, time, urllib.parse, uuid

CONEXION, SECRETO = os.environ.get("DOBLE_CONEXION", ""), os.environ.get("DOBLE_SECRETO", "")
MOODLE, DATOS = os.environ.get("DOBLE_MOODLE", ""), os.environ.get("DOBLE_DATOS", "/datos")
TARDA, MARGEN, PASE = float(os.environ.get("DOBLE_TARDA", "8")), 60, 60
PROTOCOLO, BASE = "PUPITRE-MOODLE-1", "/api/moodle/v1/"
PLANTILLAS = {"ubuntu": "Ubuntu de clase", "debian": "Debian sin escritorio"}


class No(Exception):
    def __init__(self, texto, codigo=409):
        super().__init__(texto)
        self.codigo = codigo


def firma(secreto, *lineas):
    return hmac.new(secreto.encode(), "\n".join([PROTOCOLO, *map(str, lineas)]).encode(), "sha256").hexdigest()


class Doble:
    def __init__(self):
        self.cerrojo, self.vistas, self.pases, self.sesiones, self.archivo = threading.RLock(), {}, {}, {}, os.path.join(DATOS, "doble.json")
        try:
            with open(self.archivo, encoding="utf-8") as f:
                self.x = json.load(f)
        except FileNotFoundError:
            self.x = {"escritorios": {}, "entregas": {}, "copias": {}}

    def guardar(self):
        with open(self.archivo + ".nuevo", "w", encoding="utf-8") as f:
            json.dump(self.x, f, ensure_ascii=False)
        os.replace(self.archivo + ".nuevo", self.archivo)

    def comprobar(self, h, ruta, cuerpo):
        """Quién habla. Todo lo que falla responde igual: no se dice cuál de las comprobaciones ha sido."""
        fecha, unica, ahora = h.get("X-Pupitre-Fecha", ""), h.get("X-Pupitre-Unica", ""), time.time()
        buena = firma(SECRETO, "peticion", CONEXION, "POST", ruta, fecha, unica, hashlib.sha256(cuerpo).hexdigest())
        bien = CONEXION and SECRETO and hmac.compare_digest(h.get("X-Pupitre-Conexion", ""), CONEXION) and hmac.compare_digest(h.get("X-Pupitre-Firma", ""), buena)
        if not bien or not re.fullmatch(r"\d{1,12}", fecha) or abs(ahora - int(fecha)) > MARGEN or not re.fullmatch(r"[0-9a-f]{32}", unica):
            raise No("Petición no válida.", 401)
        with self.cerrojo:
            self.vistas = {k: v for k, v in self.vistas.items() if v > ahora}
            if unica in self.vistas:
                raise No("Petición no válida.", 401)
            self.vistas[unica] = ahora + 2 * MARGEN + 1
        return unica

    @staticmethod
    def persona(d, *roles):
        p = d.get("persona")
        if not isinstance(p, dict) or not re.fullmatch(r"[0-9]{1,18}", str(p.get("id", ""))) or p.get("rol") not in roles:
            raise No("Esta conexión no puede hacer eso.", 403)
        return p["id"]

    def suyo(self, quien, i):
        e = self.x["escritorios"].get(i)
        if not e or e["dueno"] != quien:
            raise No("Ese escritorio no existe.", 404)
        return e

    def recibo(self, x):
        if x["estado"] == "guardando" and time.time() >= x["lista"]:
            x["estado"] = "fallo" if "FALLA" in x["nota"] else "guardada"
            if x["estado"] == "guardada":       # como en «Entregas»: la nueva quita a la anterior, y solo cuando ya está guardada
                sitio = lambda y: [y.get(k) for k in ("de", "tarea", "intento")]
                for i in [i for i, y in self.x["entregas"].items() if y is not x and y["estado"] == "guardada" and sitio(y) == sitio(x)]:
                    del self.x["entregas"][i]
            self.guardar()
        res = {"estado": x["estado"]}
        if x["estado"] == "guardada":
            res |= {"congelada": x["congelada"], "bytes": 1_234_567_890, "huella": hashlib.sha256(x["nota"].encode()).hexdigest(), "se_borra": x["congelada"] + 90 * 86400}
        elif x["estado"] == "fallo":
            res["motivo"] = "No queda sitio en el servidor para copiar la máquina. Avisa a quien lo administra."
        return res

    # Operaciones de la conexión
    def estado(self, d):
        return {"nombre": "Doble de Pupitre", "categoria": "pruebas", "version": "0"}

    def plantillas(self, d):
        return {"plantillas": [{"id": k, "nombre": v} for k, v in PLANTILLAS.items()]}

    def nuevo(self, quien, plantilla):
        i = uuid.uuid4().hex[:12]
        self.x["escritorios"][i] = {"dueno": quien, "nombre": PLANTILLAS.get(plantilla, "Escritorio de clase"), "plantilla": plantilla, "nota": "Todavía no he hecho nada."}
        self.guardar()

    def escritorios(self, d):
        quien, plantilla = self.persona(d, "alumno"), d.get("plantilla", "")
        if not plantilla and not any(e["dueno"] == quien for e in self.x["escritorios"].values()):
            self.nuevo(quien, "")
        return {"escritorios": [{"id": i, "nombre": e["nombre"], "encendido": True, "bytes": 1_234_567_890, "pega": "", "aviso": ""}
                                for i, e in self.x["escritorios"].items() if e["dueno"] == quien and plantilla in ("", e["plantilla"])]}

    def preparar(self, d):
        quien, plantilla = self.persona(d, "alumno"), d.get("plantilla")
        if plantilla not in PLANTILLAS:
            raise No("Esa plantilla ya no existe. Avisa a tu docente.", 404)
        if not any(e["dueno"] == quien and e["plantilla"] == plantilla for e in self.x["escritorios"].values()):
            self.nuevo(quien, plantilla)
        return {}

    def entrada(self, d):
        if "peticion" in d:
            quien, x = self.persona(d, "docente"), self.x["entregas"].get(d["peticion"])
            if not x or self.recibo(x)["estado"] != "guardada":
                raise No("Esa entrega no existe.", 404)
            i = uuid.uuid4().hex[:12]
            self.x["copias"][i] = {"dueno": quien, "nombre": "Entrega de " + str(d.get("rotulo", ""))[:80], "nota": x["nota"]}
            self.guardar()
            destino = f"/copia/{i}"
        else:
            quien = self.persona(d, "alumno")
            self.suyo(quien, d.get("escritorio"))
            destino = f"/escritorio/{d['escritorio']}"
        pase = secrets.token_urlsafe(32)
        self.pases[hashlib.sha256(pase.encode()).hexdigest()] = (quien, destino, time.time() + PASE)
        return {"pase": pase}

    def entregar(self, d):
        quien, i = self.persona(d, "alumno"), str(d.get("peticion", ""))
        if not re.fullmatch(r"[0-9a-f-]{36}", i):
            raise No("Petición no válida.", 400)
        if i not in self.x["entregas"]:         # repetir la petición no guarda otra
            e, ahora = self.suyo(quien, d.get("escritorio")), time.time()
            self.x["entregas"][i] = {"estado": "guardando", "de": quien, "tarea": d.get("tarea"), "intento": d.get("intento"), "nota": e["nota"], "solicitada": d.get("solicitada"), "congelada": int(ahora), "lista": ahora + TARDA}
            self.guardar()
        return self.recibo(self.x["entregas"][i])

    def entrega(self, d):
        if d.get("peticion") not in self.x["entregas"]:
            raise No("Esa entrega no existe.", 404)
        return self.recibo(self.x["entregas"][d["peticion"]])

    def soltar(self, d):
        for i in d.get("peticiones", []):
            self.x["entregas"].pop(i, None)
        self.guardar()
        return {}


D = Doble()
OPERACIONES = ("estado", "plantillas", "escritorios", "preparar", "entrada", "entregar", "entrega", "soltar")
PAGINA = """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{t}</title>
<style>body{{font:18px/1.5 system-ui;margin:0;background:#10272d;color:#fbf8ec}}main{{max-width:640px;margin:auto;padding:24px}}p.a{{background:#ec7144;color:#1a1a1a;padding:8px 14px;border-radius:8px}}
textarea{{width:100%;box-sizing:border-box;height:180px;font:inherit;border-radius:8px;padding:12px}}button{{font:inherit;padding:10px 20px;border-radius:8px;border:0;background:#61bdb2}}</style>
<main><p class="a">Doble de Pupitre, solo para pruebas. Aquí se abriría el escritorio de verdad.</p><h1>{t}</h1>{c}</main></html>"""


class Peticion(http.server.BaseHTTPRequestHandler):
    protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "doble", "", 20

    def log_message(self, f, *a):
        print(self.command, self.path.partition("?")[0], *a[1:2])       # sin pases en el registro

    def manda(self, codigo, cuerpo, tipo, **h):
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo, "Content-Length": len(cuerpo), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", **{k.replace("_", "-"): v for k, v in h.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def pagina(self, titulo, contenido, codigo=200, **h):
        self.manda(codigo, PAGINA.format(t=html.escape(titulo), c=contenido).encode(), "text/html; charset=utf-8", **h)

    def cosa(self):
        """El escritorio o la copia de la dirección, si es de quien ha entrado."""
        m = re.search(r"\bdoble=([\w-]+)", self.headers.get("Cookie", ""))
        quien, (_, clase, i) = D.sesiones.get(m and m[1]), (self.path.partition("?")[0].split("/") + ["", ""])[:3]
        e = D.x[{"escritorio": "escritorios", "copia": "copias"}.get(clase, "copias")].get(i)
        return e if e and quien and e["dueno"] == quien else None

    def do_GET(self):
        ruta, _, q = self.path.partition("?")
        with D.cerrojo:
            if ruta == "/moodle/entrar":
                pase = urllib.parse.parse_qs(q).get("pase", [""])[0]
                quien, destino, hasta = D.pases.pop(hashlib.sha256(pase.encode()).hexdigest(), (None, "", 0))
                if time.time() > hasta:
                    return self.pagina("Este enlace ya no vale", f'<p>Vuelve a la tarea y pulsa «Abrir» otra vez.</p><p><a style="color:inherit" href="{html.escape(MOODLE)}">Volver al aula</a></p>', 403)
                s = secrets.token_urlsafe(24)
                D.sesiones[s] = quien
                return self.manda(303, b"", "text/plain", Location=destino, Set_Cookie=f"doble={s}; HttpOnly; SameSite=Lax; Path=/")
            if e := self.cosa():
                return self.pagina(e["nombre"], f'<form method="post"><label for="n">Lo que hay dentro</label><textarea id="n" name="nota">{html.escape(e["nota"])}</textarea><p><button>Guardar en el disco</button></p></form>')
        self.pagina("Aquí no hay nada", "", 404)

    def do_POST(self):
        largo = int(self.headers.get("Content-Length") or 0)
        if not 0 <= largo <= 65536:
            return self.manda(413, b"", "text/plain", Connection="close")
        cuerpo = self.rfile.read(largo)
        if not self.path.startswith(BASE):
            with D.cerrojo:
                if e := self.cosa():
                    e["nota"] = urllib.parse.parse_qs(cuerpo.decode()).get("nota", [""])[0][:2000]
                    D.guardar()
                    return self.manda(303, b"", "text/plain", Location=self.path)
            return self.pagina("Aquí no hay nada", "", 404)
        unica = ""
        try:
            unica = D.comprobar(self.headers, self.path, cuerpo)
            nombre, d = self.path[len(BASE):], json.loads(cuerpo)
            if nombre not in OPERACIONES or not isinstance(d, dict):
                raise No("Eso no existe.", 404)
            with D.cerrojo:
                codigo, res = 200, getattr(D, nombre)(d)
        except No as e:
            codigo, res = e.codigo, {"error": str(e)}
        except ValueError:
            codigo, res = 400, {"error": "Petición no válida."}
        res = json.dumps(res, ensure_ascii=False).encode()
        # Lo que no trae una firma buena se contesta sin firmar: no se firma nada para desconocidos.
        extra = {"X_Pupitre_Firma": firma(SECRETO, "respuesta", CONEXION, unica, codigo, hashlib.sha256(res).hexdigest())} if unica else {}
        self.manda(codigo, res, "application/json", **extra)


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", 8147), Peticion).serve_forever()
