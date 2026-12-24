// El cuaderno: las capturas que ha guardado cada cual, en orden y con sus notas, y la memoria en un solo archivo.
import { icono } from "../dibujos.js";
import { api, avisar, boton, cinta, confirmar, cuando, datos, descargar, ganchos, gb, h, pintar, yo } from "../nucleo.js";

let hay = null, fallo = "", pidiendo = "";
const borradores = new Map(), fotos = new Map();     // lo que se está escribiendo y las imágenes ya traídas aguantan los repintados
const cual = () => location.hash.slice(1).split("/")[1] || "";
const ruta = (...x) => ["cuaderno", cual(), ...x].filter(Boolean).map(encodeURIComponent).join("/");
const mb = (n) => (n / 2 ** 20).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " MB";

async function cargar() {
  const id = cual(), quien = yo.id;
  if (pidiendo === "/" + id) return;
  pidiendo = "/" + id;
  try { const d = await api(ruta()); if (id === cual() && quien === yo?.id) { hay = { ...d, id, quien }; fallo = ""; } } catch (e) { if (id === cual()) { fallo = e.message; hay = null; } }
  pidiendo = "";
  if (yo) pintar(true);
}
const hacer = async (f, bien) => { try { await f(); if (bien) avisar(bien); } catch (e) { avisar(e.message, true); } await cargar(); };

async function exportar() {
  try {
    const r = await fetch(`/api/${ruta("memoria")}`);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se ha podido exportar.");
    descargar("memoria.html", await r.text(), "text/html;charset=utf-8");
  } catch (e) { avisar(e.message, true); }
}

function prueba(p, n, total) {
  const id = p.id, escrito = borradores.get(id) ?? p.nota;
  if (!fotos.has(id)) fotos.set(id, h("img", { src: `/api/${ruta(id, "imagen")}`, alt: `Captura del ${cuando(p.cuando)}`, loading: "lazy" }));
  const mover = (hacia) => hacer(() => api(ruta(id, "mover"), "POST", { hacia }));
  return h("li", { class: "caja prueba" }, h("div", { class: "entre" }, h("h3", {}, `Prueba ${n + 1}`), h("span", { class: "tenue" }, cuando(p.cuando))),
    fotos.get(id),
    h("label", { for: "cn" + id }, "Nota"),
    h("textarea", { id: "cn" + id, "data-k": "cn" + id, rows: 3, maxlength: hay.largo, placeholder: "Qué se ve y qué has hecho", oninput: (ev) => borradores.set(id, ev.target.value) }, escrito),
    h("div", { class: "fila" }, h("button", { "data-k": "cg" + id, onclick: () => hacer(async () => { const nota = borradores.get(id) ?? p.nota; await api(ruta(id), "POST", { nota }); borradores.delete(id); }, "Nota guardada.") }, "Guardar nota"),
      h("button", { class: "suave", "data-k": "ca" + id, disabled: n === 0, onclick: () => mover("antes") }, "Subir"),
      h("button", { class: "suave", "data-k": "cd" + id, disabled: n === total - 1, onclick: () => mover("despues") }, "Bajar"),
      h("span", { class: "hueco" }),
      h("button", { class: "peligro", "data-k": "cx" + id, onclick: () => confirmar("Borrar esta prueba", "Se borran para siempre su captura y su nota.", "Borrar", () => hacer(() => api(ruta(id), "DELETE"), "Prueba borrada.")) }, "Borrar")));
}

function uno() {
  const l = hay.pruebas, volver = h("a", { class: "boton suave", href: "#cuaderno" }, "Todos los cuadernos");
  const cabeza = cinta(hay.nombre || "Cuaderno", `${l.length} de ${hay.tope} pruebas. Solo lo ves tú.`);
  if (!l.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Aún no hay pruebas"), h("p", { class: "tenue" }, "Abre tu escritorio y pulsa «Guardar prueba» cuando quieras conservar lo que se ve."), h("div", { class: "fila centro" }, volver))];
  return [cabeza, h("div", { class: "util" }, volver, h("span", { class: "hueco" }), boton("descarga", "Descargar la memoria", null, exportar),
    h("button", { class: "peligro", onclick: () => confirmar("Borrar el cuaderno", `Se borran para siempre sus ${l.length} pruebas, con sus notas. Descarga antes la memoria si la necesitas.`, "Borrar", () => hacer(async () => { await api(ruta(), "DELETE"); }, "Cuaderno borrado.")) }, "Borrar el cuaderno")),
    h("p", { class: "tenue" }, "La memoria es un archivo HTML con las imágenes dentro. Ábrelo y usa «Imprimir» para guardarla en PDF."),
    h("ol", { class: "cuaderno" }, l.map((p, n) => prueba(p, n, l.length)))];
}

function todos() {
  const l = hay.cuadernos, cabeza = cinta("Cuaderno", "Las pruebas que has guardado de tus escritorios. Solo las ves tú.");
  if (!l.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Tu cuaderno está vacío"), h("p", { class: "tenue" }, "Abre tu escritorio y pulsa «Guardar prueba». Nunca se captura nada solo."))];
  return [cabeza, h("p", { class: "tenue" }, `Ocupan ${mb(hay.bytes)} de ${mb(hay.tope_bytes)}.`),
    h("div", { class: "rejilla" }, l.map((x) => h("article", { class: "tarjeta franja c0 cuaderno-uno" }, h("h3", {}, x.nombre), h("p", { class: "tenue" }, `${x.pruebas} ${x.pruebas === 1 ? "prueba" : "pruebas"} · última el ${cuando(x.ultima)}`), !x.existe && h("p", { class: "tenue" }, "El escritorio ya no existe."),
      h("a", { class: "boton", href: "#cuaderno/" + x.escritorio, "data-k": "cv" + x.escritorio }, "Ver las pruebas"))))];
}

function ver() {
  if (fallo) return [cinta("Cuaderno", "Las pruebas que has guardado de tus escritorios."), h("div", { class: "caja vacio" }, h("p", { role: "alert" }, fallo), h("div", { class: "fila centro" }, boton("repite", "Volver a probar", "suave", () => { fallo = ""; cargar(); })))];
  if (hay?.id !== cual() || hay.quien !== yo.id) { cargar(); return [cinta("Cuaderno", ""), h("p", { class: "cargando" }, "Cargando…")]; }
  return cual() ? uno() : todos();
}

ganchos.vistas.push({ id: "cuaderno", titulo: "Cuaderno", icono: "portapapeles", rol: "alumno", seccion: "", orden: 5, si: () => !yo.suplente, ver, al_entrar: () => { hay = null; fallo = ""; fotos.clear(); } });
ganchos.salir.push(() => { hay = null; fallo = ""; borradores.clear(); fotos.clear(); });
