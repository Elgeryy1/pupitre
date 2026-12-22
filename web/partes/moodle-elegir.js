import { icono } from "../dibujos.js";
import { api, gb, h, llano } from "../nucleo.js";
// Se abre dentro del aula virtual, sin sesión de Pupitre: solo vale la ficha que trae la página.
const sitio = document.getElementById("hueco"), ficha = sitio.dataset.ficha, pedir = (que, d) => api("lti/hueco/" + que, "POST", { ficha, ...d });

const pinta = (...n) => sitio.replaceChildren(...n.flat().filter(Boolean));
const mal = (t) => h("p", { class: "nota mal", role: "alert" }, t);
// Vuelve al aula virtual con un formulario: es ella quien cierra la ventana.
function volver({ destino, jwt }) {
  const f = h("form", { method: "post", action: destino, hidden: true }, h("input", { type: "hidden", name: "JWT", value: jwt }));
  document.body.append(f); f.submit();
}
const boton = (texto, clase, hacer) => h("button", { type: "button", class: clase, onclick: async (ev) => {
  const b = ev.currentTarget; b.disabled = true; sitio.querySelector(".nota.mal")?.remove();
  try { await hacer(); } catch (e) { b.disabled = false; b.closest(".fila").before(mal(e.message)); }
} }, texto);
const cancelar = () => boton("Cancelar", "suave", async () => volver(await pedir("nada")));

function sinCuenta(d) {
  pinta(h("h1", {}, "Es tu primera vez en Pupitre"), h("p", {}, `Vienes de «${d.plataforma}»${d.nombre ? ` como ${d.nombre}` : ""}. Pupitre necesita una cuenta de docente para ti.`),
    h("p", { class: "tenue" }, "¿Ya tienes una? Pulsa «Cancelar», guarda la actividad sin elegir contenido y ábrela: allí podrás unir tu cuenta. Después vuelve aquí."),
    h("div", { class: "fila pie" }, cancelar(), boton("Crear mi cuenta", null, async () => lista(await pedir("cuenta")))));
}

function lista(d) {
  let elegido = null;
  const que = h("div", { class: "ofrece" }), busca = h("input", { type: "search", "aria-label": "Buscar", placeholder: "Buscar", oninput: () => filas() });
  const elige = (id, etiqueta, l, v) => h("div", {}, h("label", { for: id }, etiqueta), h("select", { id }, l.map(([x, t]) => h("option", { value: x, selected: x === v }, t))));
  const equipo = h("div", { hidden: true }, h("div", { class: "dos" }, elige("ram", "Memoria", d.rams.map((x) => [String(x), gb(x)]), "2048"), elige("cpu", "Procesadores", d.cpus.map((x) => [String(x), String(x)]), "2")),
    elige("red", "Red", [["internet", "Con internet, sin acceso a la red del centro"], ["aislada", "Sin red"]], "internet"));
  const titulo = h("input", { id: "titulo", maxlength: 100 }), nota = h("input", { type: "checkbox", checked: d.con_nota });
  const detalle = h("div", { hidden: true }, h("label", { for: "titulo" }, "Título en el curso"), titulo, equipo, d.con_nota && h("label", { class: "casilla" }, nota, "Con nota: crear su columna en el libro de calificaciones"));
  const fila = (x) => h("label", {}, h("input", { type: "radio", name: "que", checked: x === elegido, onchange: () => { elegido = x; detalle.hidden = false; equipo.hidden = !["plantilla", "practica"].includes(x.tipo); titulo.value = x.titulo; } }), h("span", {}, x.titulo, x.detalle && h("small", {}, x.detalle)));
  function filas() {
    const t = llano(busca.value.trim()), l = d.lista.filter((x) => llano(x.titulo + " " + (x.detalle || "")).includes(t));
    que.replaceChildren(...[...new Set(l.map((x) => x.clase))].map((c) => h("section", {}, h("h2", {}, c), h("div", { class: "filas" }, l.filter((x) => x.clase === c).map(fila)))), ...(l.length ? [] : [h("p", { class: "tenue" }, "Nada coincide.")]));
  }
  filas();
  const enviar = boton("Enlazar", null, async () => {
    if (!elegido) throw new Error("Elige algo de la lista.");
    const v = (id) => sitio.querySelector("#" + id).value;
    volver(await pedir("elegir", { tipo: elegido.tipo, id: elegido.id, titulo: titulo.value, con_nota: d.con_nota && nota.checked, ram: +v("ram"), cpu: +v("cpu"), red: v("red") }));
  });
  pinta(h("h1", {}, "Elige qué abrirá esta actividad"), h("p", { class: "tenue" }, `Curso ${d.curso}. Cada persona recibe su escritorio la primera vez que abre la actividad.`),
    d.lista.length ? [d.lista.length > 6 && h("div", { class: "busca" }, icono("buscar"), busca), que, detalle] : h("p", { class: "nota" }, "Todavía no hay plantillas ni despliegues que puedas enlazar. Prepáralos antes en Pupitre."),
    h("div", { class: "fila pie" }, cancelar(), d.lista.length > 0 && enviar));
}
pedir("ver").then((d) => d.falta ? sinCuenta(d) : lista(d)).catch((e) => pinta(h("h1", {}, "No se puede elegir contenido"), mal(e.message)));
