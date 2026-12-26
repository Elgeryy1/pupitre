// La página de un escritorio, para enlazarla: «#escritorio/ID». El enlace no da permisos: solo pinta lo que ya trae el estado de cada cual.
import { avisar, cinta, datos, dialogo, ganchos, h } from "../nucleo.js";
import { datosDe, tarjeta } from "../app.js";
import { panelDisco } from "./almacenaje.js";
import { panelHistoria } from "./historia.js";

const EN = "#escritorio/";
const abierta = () => location.hash.startsWith(EN) ? location.hash.slice(EN.length) : "";
async function copiar(id) {
  const url = location.origin + location.pathname + EN + id;
  try { await navigator.clipboard.writeText(url); avisar("Enlace copiado."); } catch {      // sin HTTPS no hay portapapeles: se enseña para copiarlo a mano
    const campo = h("input", { "aria-label": "Enlace", readonly: true, value: url, onfocus: (ev) => ev.target.select() });
    const d = dialogo("Copiar enlace", h("p", {}, "Cópialo a mano."), campo, h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
    campo.focus();
  }
}

// Puntos e historia piden lo suyo al servidor: se montan una vez y el refresco del panel no los rehace.
let paneles = null, visto = "";
function deAlLado(e) {
  if (paneles?.id !== e.id || !paneles.caja.isConnected) {
    const puesto = {}, historia = panelHistoria(e.id), apartado = (t, ...x) => h("section", { class: "caja" }, h("h2", {}, t), x);
    const caja = puesto.caja = h("div", { class: "al-lado", "data-id": "al-lado-" + e.id, "data-entero": e.id },
      apartado("Puntos de recuperación", panelDisco(e.id, () => caja.isConnected)),
      apartado("Historia", historia.nodos, h("div", { class: "fila" }, historia.mas)));
    paneles = Object.assign(puesto, { id: e.id, estado: e.estado, historia });
    return caja;
  }
  if (paneles.estado !== e.estado) { paneles.estado = e.estado; paneles.historia.alDia(); }
  return h("div", { "data-id": "al-lado-" + e.id, "data-entero": e.id });      // ocupa su sitio: se queda el que hay
}

function noEsta(id) {
  // Si ha desaparecido con la página abierta, el teclado no se queda en el aire.
  if (visto === id) setTimeout(() => { if (document.activeElement === document.body) document.querySelector("[data-k=no-esta]")?.focus(); });
  visto = ""; paneles = null;
  return [cinta("Escritorio"), h("div", { class: "caja vacio" }, h("h2", { role: "status", tabindex: "-1", "data-k": "no-esta" }, "Este escritorio no está disponible"),
    h("p", { class: "tenue" }, "Puede que se haya eliminado, que no exista o que no sea tuyo."),
    h("div", { class: "fila centro" }, h("a", { class: "boton", href: "#" }, "Ir a Escritorios"), datos.papelera?.n > 0 && h("a", { class: "boton suave", href: "#papelera" }, "Mirar en la papelera")))];
}
function ver() {
  const id = abierta(), e = datos.escritorios.find((x) => x.id === id);
  if (!e) return noEsta(id);
  visto = id;
  return [cinta(e.nombre, `De ${e.dueno_nombre} · ${e.plantilla_nombre}`),
    h("div", { class: "util" }, h("a", { class: "boton suave", href: "#" }, "Todos los escritorios"), h("span", { class: "hueco" }), h("button", { class: "suave", "data-k": "enlace", onclick: () => copiar(e.id) }, "Copiar enlace")),
    h("div", { class: "pagina-escritorio" }, h("div", {}, tarjeta(e), h("section", { class: "caja" }, h("h2", {}, "Datos"), datosDe(e))), deAlLado(e))];
}
ganchos.vistas.push({ id: "escritorio", titulo: "Escritorio", ayuda: "inicio", oculta: true, rol: "alumno", seccion: "", orden: 1, ver,
  al_entrar: () => { setTimeout(() => document.getElementById("contenido")?.focus({ preventScroll: true })); } });
ganchos.salir.push(() => { paneles = null; visto = ""; });
ganchos.opciones.push((e) => [abierta() !== e.id && ["Ver su página", () => { location.hash = EN + e.id; }], ["Copiar enlace", () => copiar(e.id)]].filter(Boolean));
