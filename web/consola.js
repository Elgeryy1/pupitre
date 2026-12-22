import RFB from "./novnc/core/rfb.js";
import "./partes/recursos-consola.js";
import { preparar } from "./partes/consola.js";
import "./partes/equipos-consola.js";
const $ = (i) => document.getElementById(i), id = new URLSearchParams(location.search).get("id") || "";
let rfb, intento = 0, info = null, espera;
// Enganche para otras partes: ver partes/consola.js
const oyentes = {}, avisa = (suceso) => (oyentes[suceso] || []).forEach((f) => { try { f(); } catch (e) { console.error(e); } });
const paraPartes = { id, barra: $("extras"), pantalla: $("pantalla"), get rfb() { return rfb || null; }, get info() { return info; },
  api: (ruta, metodo = "GET", cuerpo) => pedir("/api/" + ruta, metodo === "GET" ? {} : { method: metodo, headers: { "Content-Type": "application/json" }, body: metodo === "POST" ? JSON.stringify(cuerpo || {}) : undefined }),
  decir: (texto) => { $("estado").textContent = texto; }, al: (suceso, f) => { (oyentes[suceso] ||= []).push(f); } };

async function pedir(ruta, opciones) {
  const r = await fetch(ruta, opciones);
  if (r.status === 401) { location.href = "/"; throw new Error("sesión"); }
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || "No se ha podido completar.");
  return d;
}
const accion = (que) => pedir(`/api/escritorios/${encodeURIComponent(id)}/${que}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });

async function consultar() {
  const d = await pedir("/api/estado");
  info = d.escritorios.find((e) => e.id === id) || null;
  if (info) {
    $("titulo").textContent = info.nombre; document.title = info.nombre;
    $("mirando").hidden = info.mirando < 2; $("mirando").textContent = `${info.mirando} conexiones a la vez`;
  }
  avisa("datos");
  return info;
}
function corte(titulo, texto, boton, hacer) {
  $("corte").hidden = false; $("corte-titulo").textContent = titulo; $("corte-texto").textContent = texto;
  $("corte-boton").hidden = !boton; $("corte-boton").textContent = boton || ""; $("corte-boton").onclick = hacer;
}
async function conectar() {
  clearTimeout(espera);
  try { await consultar(); } catch (e) { espera = setTimeout(conectar, 3000); $("estado").textContent = "Sin conexión con el portal. Reintentando…"; return; }
  if (!info) return corte("Este escritorio no está disponible", "Puede que se haya eliminado o que no sea tuyo.");
  if (info.estado === "apagado" || info.estado === "error") {
    $("estado").textContent = "Parado";
    return corte("El escritorio está parado", info.aviso || "Tus archivos siguen guardados.", "Iniciar", async () => {
      $("corte-boton").disabled = true;
      try { await accion("encender"); conectar(); } catch (e) { $("corte-texto").textContent = e.message; }
      $("corte-boton").disabled = false;
    });
  }
  if (!["listo", "arrancando"].includes(info.estado)) {
    const que = { creando: "Preparando el escritorio…", restaurando: "Restaurando…", apagando: "Apagando…", guardando: "Guardando la plantilla…", borrando: "Eliminando…" }[info.estado];
    corte(que, "Un momento."); espera = setTimeout(conectar, 1000); return;
  }
  $("corte").hidden = true; $("estado").textContent = info.estado === "arrancando" ? "Arrancando…" : "Conectando…"; $("pantalla").replaceChildren();
  rfb = new RFB($("pantalla"), `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/escritorios/${encodeURIComponent(id)}/pantalla`);
  rfb.scaleViewport = true; rfb.resizeSession = true; rfb.qualityLevel = 7; rfb.compressionLevel = 1; rfb.background = "#10272d";
  rfb.addEventListener("connect", () => { intento = 0; $("estado").textContent = "Conectado"; rfb.focus(); avisa("conectado"); });
  rfb.addEventListener("clipboard", (e) => { $("texto").value = e.detail.text; });
  rfb.addEventListener("disconnect", () => {
    $("estado").textContent = "Conexión cortada. Volviendo a conectar…"; rfb = null; avisa("cortado");
    espera = setTimeout(conectar, Math.min(5000, 500 * 2 ** intento++));
  });
}
$("portapapeles").onclick = () => {
  const abre = $("panel").hidden; $("panel").hidden = !abre; $("portapapeles").setAttribute("aria-expanded", abre);
  if (abre) $("texto").focus(); else rfb?.focus();
};
$("enviar").onclick = () => { rfb?.clipboardPasteFrom($("texto").value); $("panel").hidden = true; $("portapapeles").setAttribute("aria-expanded", false); rfb?.focus(); $("estado").textContent = "Texto enviado. Pégalo con Ctrl+V."; };
$("teclas").onclick = () => { rfb?.sendCtrlAltDel(); rfb?.focus(); };
$("completa").onclick = async () => {
  if (document.fullscreenElement) return document.exitFullscreen();
  await document.documentElement.requestFullscreen(); navigator.keyboard?.lock?.().catch(() => {}); rfb?.focus();
};
document.addEventListener("fullscreenchange", () => { document.body.classList.toggle("completa", !!document.fullscreenElement); });
setInterval(() => { if (rfb) consultar().then((e) => { if (e?.estado === "listo" && $("estado").textContent === "Arrancando…") $("estado").textContent = "Conectado"; }).catch(() => {}); }, 5000);
try { preparar(paraPartes); } catch (e) { console.error(e); }
conectar();
