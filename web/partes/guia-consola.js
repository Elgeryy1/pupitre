// Grabar una guía desde la consola del navegador: una captura en cada clic, al pulsar Intro y con «Añadir paso».
// Nunca se guarda lo que se teclea: solo se recuerda que se ha escrito algo, para proponer «Escribe lo que toque».
import { api, dialogo, h } from "../nucleo.js";
import { editarGuia, subir } from "./guia-editor.js";
import { aviso } from "./guia-pasos.js";

const id = location.pathname === "/enlace" ? "" : new URLSearchParams(location.search).get("id") || "";
const barra = document.getElementById("extras"), pantalla = document.getElementById("pantalla");
const SEGUIDOS = 800, ANCHO = 1600;
let guia = null, pausa = false, pasos = [], tecleado = false, ultimo = null, ultimoClic = 0, cola = Promise.resolve(), esperando = 0;

const grupo = h("span", { class: "guia-grabando", role: "group", "aria-label": "Grabación de la guía" });
const rotulo = h("strong", { role: "status" });
const boton = (texto, f, mas = {}) => h("button", { type: "button", onpointerdown: (ev) => ev.preventDefault(), onclick: f, ...mas }, texto);
const bPausa = boton("Pausar", () => { pausa = !pausa; tecleado = false; ultimo = null; pintar(); });
const empezar = h("button", { type: "button", id: "grabar-guia", onclick: preguntar }, "Grabar guía");

function pintar() {
  empezar.hidden = !!guia; grupo.hidden = !guia; document.body.classList.toggle("grabando", !!guia && !pausa);
  bPausa.textContent = pausa ? "Seguir grabando" : "Pausar";
  rotulo.textContent = `${pausa ? "En pausa" : "Grabando"}: ${pasos.length === 1 ? "1 paso" : pasos.length + " pasos"}`;
  rotulo.classList.toggle("en-pausa", pausa);
}

// ---- La captura. Se copia el lienzo al momento y se comprime después, para no frenar la consola.
function huella(c) {
  const m = document.createElement("canvas"); m.width = 96; m.height = 54;
  const x = m.getContext("2d", { willReadFrequently: true }); x.drawImage(c, 0, 0, 96, 54);
  const d = x.getImageData(0, 0, 96, 54).data, r = new Uint8Array(96 * 54);
  for (let i = 0; i < r.length; i++) r[i] = (d[4 * i] * 3 + d[4 * i + 1] * 6 + d[4 * i + 2]) / 10;
  return r;
}
const casiIgual = (a, b) => { let n = 0; for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > 14 && ++n > 1) return false; return true; };
const cerca = (a, b) => (!a && !b) || (a && b && Math.hypot(a[0] - b[0], a[1] - b[1]) < .025);
function marcar(x, px, py, ancho) {
  const r = Math.max(14, ancho / 55);
  for (const [color, grueso] of [["#fff", 9], ["#d9480f", 5]]) { x.strokeStyle = color; x.lineWidth = grueso; x.beginPath(); x.arc(px, py, r, 0, 2 * Math.PI); x.stroke(); }
  x.fillStyle = "#d9480f"; x.beginPath(); x.arc(px, py, 4, 0, 2 * Math.PI); x.fill();
}
/** como: clic, intro o mano. marca: sitio del clic, de 0 a 1. */
function capturar(como, marca) {
  const c = pantalla.querySelector("canvas");
  if (!guia || pausa || !c?.width || !c.height) return como === "mano" && aviso("Ahora no hay pantalla que capturar.", true);
  const escala = Math.min(1, ANCHO / Math.max(c.width, c.height)), copia = document.createElement("canvas");
  copia.width = Math.max(1, Math.round(c.width * escala)); copia.height = Math.max(1, Math.round(c.height * escala));
  const x = copia.getContext("2d"); x.drawImage(c, 0, 0, copia.width, copia.height);
  const h_ = huella(copia);
  if (como !== "mano" && !tecleado && ultimo && cerca(marca, ultimo.marca) && casiIgual(h_, ultimo.huella)) return;
  if (esperando >= 8) return aviso("Las capturas van con retraso: espera un momento.", true);
  const tipo = como === "mano" ? "mano" : (tecleado ? "escrito" + (como === "intro" ? "-intro" : "") : como);
  ultimo = { huella: h_, marca }; tecleado = false;
  if (marca) marcar(x, marca[0] * copia.width, marca[1] * copia.height, copia.width);
  const foto = new Promise((si) => copia.toBlob(si, "image/jpeg", .82)), en = guia; esperando++;
  cola = cola.then(async () => {
    const d = await subir(`guias/${en}/pasos?escritorio=${encodeURIComponent(id)}&como=${tipo}`, await foto);
    pasos.push(d.id); pintar();
  }).catch((e) => { ultimo = null; if (guia === en) { pausa = true; pintar(); } aviso(e.message + " La grabación queda en pausa.", true); }).finally(() => { esperando--; });
}

const mirando = () => document.body.classList.contains("solo-mira");
function alPulsar(ev) {
  if (!guia || pausa || mirando() || !(ev.target instanceof HTMLCanvasElement) || (ev.pointerType === "mouse" && ev.button !== 0 && ev.button !== 2)) return;
  const ahora = performance.now(), seguido = ahora - ultimoClic < SEGUIDOS; ultimoClic = ahora;
  if (seguido) return;                              // un doble clic es un solo paso
  const q = ev.target.getBoundingClientRect(), x = (ev.clientX - q.left) / q.width, y = (ev.clientY - q.top) / q.height;
  if (x >= 0 && x <= 1 && y >= 0 && y <= 1) capturar("clic", [x, y]);
}
// Solo se mira si es Intro o si es una tecla que escribe. Cuál, no se guarda en ningún sitio.
function alTeclear(ev) {
  if (!guia || pausa || mirando() || !(pantalla.contains(ev.target) || ev.target.id === "tactil")) return;
  if (ev.key === "Enter") { if (!ev.repeat) capturar("intro"); }
  else if (ev.key.length === 1 && !ev.metaKey && !(ev.ctrlKey && !ev.altKey)) tecleado = true;
}

async function parar() {
  const en = guia; guia = null; pintar();
  await cola;
  editarGuia(en, () => pantalla.querySelector("canvas")?.focus());
}
function deshacer() {
  const en = guia;                                  // «Parar» puede llegar antes que su turno
  cola = cola.then(async () => {
    const p = pasos.at(-1);
    if (!p) return aviso("No hay ningún paso que deshacer.");
    await api(`guias/${en}/pasos/${p}`, "DELETE"); pasos.pop(); ultimo = null; pintar(); aviso("Último paso borrado.");
  }).catch((e) => aviso(e.message, true));
}

async function preguntar() {
  let mias = [], yo;
  try { yo = (await api("yo")).persona; mias = (await api("guias")).guias.filter((g) => g.autor === yo.id); } catch (e) { return aviso(e.message, true); }
  const cual = h("select", { id: "guia-cual" }, h("option", { value: "" }, "Una guía nueva"), mias.map((g) => h("option", { value: g.id }, `Seguir con «${g.titulo}» (${g.pasos === 1 ? "1 paso" : g.pasos + " pasos"})`)));
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), si = h("button", {}, "Empezar a grabar");
  const d = dialogo("Grabar una guía",
    h("p", {}, "Haz la práctica una vez. Se guarda una captura en cada clic, al pulsar Intro y con «Añadir paso»."),
    h("p", { class: "nota" }, "No se guarda nada de lo que teclees, pero las capturas enseñan lo que haya en la pantalla. Revísalas antes de publicar."),
    h("p", { class: "tenue" }, "Solo graba lo que haces en esta consola del navegador, no con otros programas de escritorio remoto."),
    h("label", { for: "guia-cual" }, "Dónde"), cual, error, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), mias.length > 0 && h("button", { class: "suave", onclick: () => { if (!cual.value) return cual.focus(); d.close(); editarGuia(cual.value); } }, "Solo revisarla"), si));
  si.onclick = async () => {
    si.disabled = true;
    try {
      const en = cual.value || (await api("guias", "POST", { escritorio: id })).id;
      pasos = cual.value ? (await api("guias/" + en)).pasos.map((p) => p.id) : [];
      guia = en; pausa = false; tecleado = false; ultimo = null; ultimoClic = 0; d.close(); pintar();
      pantalla.querySelector("canvas")?.focus();
    } catch (e) { si.disabled = false; error.textContent = e.message; error.hidden = false; }
  };
}

// Solo para quien da clase y en un escritorio suyo. El portal lo vuelve a comprobar en cada captura.
async function poner() {
  const yo = (await api("yo").catch(() => ({}))).persona;
  if (!yo || yo.rol === "alumno" || yo.suplente) return;
  const e = (await api("estado").catch(() => null))?.escritorios.find((x) => x.id === id);
  if (e?.dueno !== yo.id) return;
  grupo.append(rotulo, boton("Añadir paso", () => capturar("mano")), bPausa, boton("Deshacer paso", deshacer), boton("Parar", parar));
  barra.append(empezar, grupo); pintar();
  pantalla.addEventListener("pointerdown", alPulsar, true);
  addEventListener("keydown", alTeclear, true);
  document.getElementById("tactil")?.addEventListener("input", () => { if (guia && !pausa) tecleado = true; }, true);
  // En pantalla completa no hay barra, pero tiene que seguir viéndose que se graba.
  document.addEventListener("fullscreenchange", () => { const si = !!document.fullscreenElement; grupo.classList.toggle("flota", si); if (si) document.body.append(grupo); else barra.append(grupo); });
}
if (id && barra && pantalla) poner();
