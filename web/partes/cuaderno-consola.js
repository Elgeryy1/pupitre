// «Guardar prueba» en la barra del escritorio propio. Solo captura al pulsarlo.
import { icono } from "../dibujos.js";
import { api, dialogo, h } from "../nucleo.js";

const id = new URLSearchParams(location.search).get("id") || "", barra = document.getElementById("extras");
const suyo = `cuaderno/${encodeURIComponent(id)}`;
const volver = (d) => d.addEventListener("close", () => document.querySelector("#pantalla canvas")?.focus());
const boton = h("button", { class: "suave", hidden: true, title: "Guardar prueba", "aria-label": "Guardar prueba", onclick: guardar }, icono("portapapeles"), h("span", {}, "Guardar prueba"));

async function guardar() {
  boton.disabled = true;
  try {
    const { id: prueba, cuando } = await api(suyo, "POST");
    const nota = h("textarea", { class: "nota-prueba", rows: 3, maxlength: 2000, "aria-label": "Nota", placeholder: "Nota (opcional): qué se ve y qué has hecho" }), error = h("p", { class: "nota mal", role: "alert", hidden: true });
    const d = dialogo("Prueba guardada", h("p", { class: "tenue" }, `A las ${new Date(cuando * 1000).toLocaleTimeString("es-ES")}. Está en tu cuaderno.`),
      h("img", { class: "vista-prueba", src: `/api/${suyo}/${prueba}/imagen`, alt: "La captura que se ha guardado" }), nota, error,
      h("div", { class: "fila pie" }, h("a", { class: "boton suave", href: "/#cuaderno/" + encodeURIComponent(id), target: "_blank" }, "Ver el cuaderno"),
        h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"),
        h("button", { onclick: async () => { try { await api(`${suyo}/${prueba}`, "POST", { nota: nota.value }); d.close(); } catch (e) { error.textContent = e.message; error.hidden = false; } } }, "Guardar nota")));
    volver(d); nota.focus();
  } catch (e) {
    const d = dialogo("No se ha guardado la prueba", h("p", {}, e.message), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
    volver(d);
  }
  boton.disabled = false;
}
// Se enseña solo en un escritorio propio y fuera de un examen. Quien decide es el servidor.
async function mirar() {
  try { const r = await fetch("/api/" + suyo); boton.hidden = !(r.ok && (await r.json()).propio); } catch { /* la siguiente vuelta lo reintenta */ }
  setTimeout(mirar, 20000);
}
if (id && barra) { barra.append(boton); mirar(); }
