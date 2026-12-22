// La sesión se cierra sola si nadie toca nada. Aquí se cuenta al servidor que hay alguien delante, se avisa antes del cierre y se recuerda dónde estabas.
import { dialogo, formulario, h } from "../nucleo.js";

const SITIO = /^\/(consola\?id=[\w-]{1,40}|(#[\w/%.-]{0,200})?)$/;      // solo páginas de este portal
let s = null, hasta = 0, fin = 0, quien = null, tocado = false, dicho = 0, aviso = null, avisado = false, cerrar = null, reloj = 0, segundero = 0, preguntando = false;

const motivo = () => !s ? "" : Date.now() >= fin - 5000 ? "fin" : Date.now() >= hasta - 5000 ? "inactiva" : "";
// Se guarda en esta pestaña quién era y en qué página, para volver si entra la misma persona.
export function apuntar(id) {
  try { if (id) sessionStorage.setItem("volver", JSON.stringify({ quien: id, a: location.pathname + location.search + location.hash, por: motivo() })); } catch { /* sin almacenamiento, se vuelve al principio */ }
}
export function apuntado() { try { return JSON.parse(sessionStorage.getItem("volver")); } catch { return null; } }
export function olvidar() { try { sessionStorage.removeItem("volver"); } catch { /* no había nada */ } }
export function destino(id) { const x = apuntado(); olvidar(); return x && x.quien === id && typeof x.a === "string" && SITIO.test(x.a) ? x.a : null; }

async function pedir(ruta = "", cuerpo = null) {
  const r = await fetch("/api/acceso/sesion" + ruta, cuerpo ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) } : {}), d = await r.json().catch(() => ({}));
  if (r.status === 401) { const f = cerrar; f?.(); return null; }
  if (!r.ok) throw new Error(d.error || "No se ha podido completar.");
  s = d; hasta = Date.now() + d.quedan * 1000; fin = Date.now() + d.fin * 1000; return d;
}
const quedan = (t) => Math.max(0, Math.round((t - Date.now()) / 1000));
const enTexto = (n) => n >= 120 ? `${Math.round(n / 60)} minutos` : n === 1 ? "1 segundo" : `${n} segundos`;
const margen = () => Math.min(120, s.inactiva / 4), margenFin = () => Math.min(600, Math.max(60, s.fin / 6));
function quitar() { const d = aviso; aviso = null; d?.close(); }

function avisarInactiva() {
  const cuenta = h("strong", {}, enTexto(quedan(hasta)));
  const seguir = async () => { try { await pedir("", {}); quitar(); } catch (e) { cuenta.textContent = e.message; } };
  const d = aviso = dialogo("¿Sigues ahí?", h("p", {}, "Hace rato que no tocas nada. La sesión se cierra en ", cuenta, "."), h("p", { class: "tenue" }, "Tus escritorios siguen en marcha. Al entrar otra vez volverás a esta página."), h("div", { class: "fila pie" }, h("button", { onclick: seguir }, "Seguir aquí")));
  d.dataset.sesion = "inactiva"; d.cuenta = () => { cuenta.textContent = enTexto(quedan(hasta)); };
  d.addEventListener("close", () => { if (aviso === d) { aviso = null; pedir("", {}).catch(() => {}); } });       // cerrarlo con Escape también es estar delante
}
function avisarFin() {
  avisado = true;
  const cuenta = h("strong", {}, enTexto(quedan(fin))), luego = () => d.close();
  const d = aviso = dialogo("Tu sesión está a punto de acabar", h("p", {}, "Se cierra en ", cuenta, "."), s.renovable
    ? h("div", {}, h("p", { class: "tenue" }, "Escribe tu contraseña para seguir sin perder lo que tengas a medias."), formulario([["clave", "Tu contraseña", { type: "password", autocomplete: "current-password" }]], "Seguir", async (v) => { await pedir("/seguir", v); avisado = false; quitar(); }, h("button", { type: "button", class: "suave", onclick: luego }, "Ahora no")))
    : h("div", {}, h("p", { class: "tenue" }, "Guarda lo que tengas a medias. Tus escritorios siguen en marcha y, al entrar otra vez, volverás a esta página."), h("div", { class: "fila pie" }, h("button", { onclick: luego }, "Entendido"))));
  d.dataset.sesion = "fin"; d.cuenta = () => { cuenta.textContent = enTexto(quedan(fin)); };
  d.addEventListener("close", () => { if (aviso === d) aviso = null; });
}
async function vuelta() {
  if (!cerrar || !s || preguntando) return;
  preguntando = true;
  try {
    const cada = Math.min(60, s.inactiva / 10) * 1000;
    if (tocado && s.inactiva && !aviso && Date.now() - dicho > cada) { tocado = false; dicho = Date.now(); await pedir("", {}); }
    if (!s || !cerrar) return;
    const inactiva = () => s.inactiva && hasta < fin && quedan(hasta) <= margen(), acaba = () => quedan(fin) <= margenFin();
    if (aviso || inactiva() || acaba() && !avisado || quedan(Math.min(hasta, fin)) <= 0) {      // puede que en otra pestaña sí haya alguien: manda lo que diga el servidor
      if (!await pedir()) return;
      if (aviso?.dataset.sesion === "inactiva" && !inactiva()) quitar();
      if (!aviso && inactiva()) avisarInactiva(); else if (!aviso && !avisado && acaba()) avisarFin();
    }
  } catch { /* sin conexión: se mira en la siguiente vuelta */ } finally { preguntando = false; }
}
for (const t of ["pointerdown", "pointermove", "keydown", "wheel"]) addEventListener(t, () => { tocado = true; }, { capture: true, passive: true });

// quien: número de la cuenta. alCerrar: qué hacer cuando el servidor dice que ya no hay sesión.
export async function vigilar(id, alCerrar) {
  if (quien === id && cerrar) return;
  parar(); s = null; quien = id; cerrar = () => { parar(); alCerrar(); }; avisado = false; dicho = Date.now();
  try { await pedir(); } catch { /* lo mira la primera vuelta */ }
  reloj = setInterval(() => { if (!s) pedir().catch(() => {}); else vuelta(); }, 5000);
  segundero = setInterval(() => aviso?.cuenta(), 1000);
}
export function parar() { clearInterval(reloj); clearInterval(segundero); quitar(); quien = cerrar = null; }
document.addEventListener("visibilitychange", () => { if (!document.hidden) vuelta(); });
