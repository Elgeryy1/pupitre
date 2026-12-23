// Dentro de la pantalla del escritorio: cuánto queda, qué se limita y los avisos del final.
import { h } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { AVISO_VIDEO, avisoVideo, cuenta, desfase, reloj } from "./examen-reloj.js";
const id = new URLSearchParams(location.search).get("id") || "", $ = (i) => document.getElementById(i);
const boton = h("button", { class: "suave reloj-examen", "aria-expanded": "false", "aria-controls": "examen", title: "Examen: instrucciones y límites", hidden: true, onclick: () => abre(panel.hidden) }), tiempo = h("span", {});
const panel = h("section", { id: "examen", class: "panel-pp panel-examen", hidden: true }), franja = h("p", { class: "aviso-fin", role: "status", hidden: true }), dicho = h("span", {});
const graba = h("span", { class: "senal viva graba", hidden: true }, icono("grabar"), AVISO_VIDEO);
let x = {}, visto = 9, pintado = "";
function abre(si) { panel.hidden = !si; boton.setAttribute("aria-expanded", si); }
boton.append(icono("reloj"), tiempo); $("extras").before(boton, graba);
document.addEventListener("fullscreenchange", () => { const si = !!document.fullscreenElement; graba.classList.toggle("suelta", si); if (si) document.body.append(graba); else boton.after(graba); });      // a pantalla completa también se ve
 $("panel").before(panel); document.body.append(franja);
franja.append(dicho, h("button", { onclick: () => { visto = nivel(); franja.hidden = true; } }, "Entendido"));
const queda = () => x.fin - desfase.ahora(), nivel = () => { const s = queda(); return s <= 60 ? 1 : s <= 300 ? 2 : 9; };
function pintar() {
  const va = x.fase === "dentro", falta = va && x.grabar && !x.enterado;
  graba.hidden = !va || !x.grabar; panel.classList.toggle("antes", falta);
  boton.hidden = !va; document.body.classList.toggle("sin-copiar", va && !x.portapapeles); document.body.classList.toggle("sin-sonido", va && !x.sonido);
  if (va && !x.portapapeles) $("panel").hidden = true;
  if (!va) { abre(false); franja.hidden = true; visto = 9; pintado = ""; return; }
  const m = Math.max(1, Math.ceil(queda() / 60)), n = nivel();
  tiempo.textContent = cuenta(x.fin); boton.classList.toggle("ya", n < 9);
  if (n === 9) { visto = 9; franja.hidden = true; } else {
    dicho.textContent = n === 1 ? "Queda menos de un minuto. Guarda ya: el escritorio se cierra solo." : `Quedan ${m} minutos. Ve guardando tu trabajo.`;
    franja.classList.toggle("ya", n === 1); franja.hidden = falta || n >= visto;
  }
  const clave = JSON.stringify([x.id, x.detalle, x.limites, x.fin, falta]);
  if (clave === pintado) return;
  pintado = clave;
  if (falta) { panel.replaceChildren(h("h2", {}, AVISO_VIDEO), h("p", {}, avisoVideo(x.dias)), h("p", { class: "tenue" }, `«${x.titulo}», hasta las ${reloj(x.fin)}.`), h("button", { onclick: enterado }, "Enterado, entrar")); return abre(true); }
  panel.replaceChildren(h("strong", {}, x.titulo), x.grabar ? h("p", { class: "grabando" }, AVISO_VIDEO + ".") : "", x.detalle ? h("p", { class: "enunciado" }, x.detalle) : "", h("p", { class: "tenue" }, `Acaba a las ${reloj(x.fin)}. Entonces se cierra solo y se guarda lo que haya en el escritorio.`),
    x.limites.length ? h("ul", {}, x.limites.map((t) => h("li", {}, t))) : "", h("button", { onclick: () => abre(false) }, "Entendido"));
  const k = "examen-" + x.id;
  if (!sessionStorage.getItem(k)) { sessionStorage.setItem(k, "1"); abre(true); }        // la primera vez se enseña solo
}
async function enterado(ev) {
  ev.target.disabled = true;
  try { const r = await fetch(`/api/examenes/escritorio/${encodeURIComponent(id)}/enterado`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); if (r.ok) { x.enterado = true; sessionStorage.removeItem("examen-" + x.id); pintar(); return; } } catch { /* se vuelve a poder pulsar */ }
  ev.target.disabled = false;
}
async function mirar() {
  try {
    const r = await fetch("/api/examenes/escritorio/" + encodeURIComponent(id));
    if (r.ok) { x = await r.json(); desfase.fijar(x.ahora); }
  } catch { /* sin conexión, la cuenta sigue con lo último que se supo */ }
  setTimeout(mirar, 5000);
}
if (id) { mirar(); setInterval(pintar, 1000); }
