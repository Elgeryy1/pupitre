import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, dialogo, ganchos, h, intentar, menuDe, pintar, redondo, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { ambitos, elegirAmbito } from "./aula.js";
import { corta, cuantos, tareaAlumno, vencida } from "./tarea.js";

const MAXIMO = 500 * 2 ** 20;       // el mismo que en vdi/archivos.py
const mb = (n) => n >= 2 ** 20 ? (n / 2 ** 20).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
const aLocal = (t) => { const d = new Date(t * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };

// Subida con progreso: fetch no lo da
const subir = (id, nombre, archivo, abrir, avance) => new Promise((bien, mal) => {
  const x = new XMLHttpRequest();
  x.open("PUT", `/api/tareas/${id}/archivos?nombre=${encodeURIComponent(nombre)}${abrir ? "&abrir=1" : ""}`);
  x.upload.onprogress = (ev) => avance(ev.loaded);
  x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch { /* sin detalle */ } x.status < 300 ? bien(d) : mal(new Error(d.error || `No se ha podido subir «${nombre}».`)); };
  x.onerror = () => mal(new Error(`No se ha podido subir «${nombre}». Comprueba la conexión.`));
  x.setRequestHeader("Content-Type", "application/octet-stream"); x.send(archivo);
});
// Un escritorio por persona: si tiene varios, el primero de ese ámbito. Se puede cambiar en la lista.
function candidatos(a) {
  const i = a.indexOf(":"), tipo = a.slice(0, i), valor = a.slice(i + 1), por = new Map();
  for (const e of datos.escritorios) if (e.dueno !== yo.id && (tipo === "grupo" ? e.categoria + "/" + e.grupo === valor : e.despliegue === valor)) por.set(e.dueno, [...(por.get(e.dueno) || []), e]);
  return [...por.values()];
}
function personas(quitar = () => false) {
  let marcas = [];
  const nodo = h("div", { class: "comparte" }), todas = h("input", { type: "checkbox", checked: true, onchange: () => marcas.forEach(([i]) => { i.checked = todas.checked; }) });
  const poner = (a) => {
    marcas = []; todas.checked = true;
    const l = a ? candidatos(a).map((es) => es.filter((e) => !quitar(e))).filter((es) => es.length) : [];
    nodo.replaceChildren(...(l.length ? [h("label", { class: "casilla" }, todas, h("strong", {}, "Todas las personas")), ...l.map((es) => {
      const i = h("input", { type: "checkbox", checked: true, onchange: () => { todas.checked = marcas.every(([x]) => x.checked); } }), s = es.length > 1 && h("select", { "aria-label": "Escritorio de " + es[0].dueno_nombre }, es.map((e) => h("option", { value: e.id }, e.nombre)));
      marcas.push([i, () => s ? s.value : es[0].id]); return h("div", { class: "fila" }, h("label", { class: "casilla" }, i, es[0].dueno_nombre), s);
    })] : [h("p", { class: "nota" }, "Ahí no hay ningún escritorio al que enviar.")]));
  };
  return { nodo, poner, leer: () => marcas.filter(([i]) => i.checked).map(([, f]) => f()) };
}

export function nuevaTarea(ambito) {
  const l = ambitos(); let a = l.some(([v]) => v === ambito) ? ambito : l[0]?.[0], archivos = [];
  if (!a) return avisar("Prepara antes una clase o un despliegue.", true);
  const gente = personas(), lista = h("ul", { class: "archivos" }), error = h("p", { class: "nota mal", role: "alert", hidden: true }), barra = h("progress", { max: 1, value: 0, hidden: true, "aria-label": "Subiendo archivos" }), dice = h("p", { class: "tenue", role: "status" });
  gente.poner(a);
  const listar = () => { lista.replaceChildren(...archivos.slice(0, 30).map((f) => h("li", {}, icono("tareas"), h("span", { class: "hueco" }, f.ruta), h("span", { class: "tenue" }, mb(f.archivo.size)), h("button", { type: "button", class: "limpio", "aria-label": "Quitar " + f.ruta, title: "Quitar", onclick: () => { archivos = archivos.filter((x) => x !== f); listar(); } }, icono("cierra")))), ...(archivos.length > 30 ? [h("li", { class: "tenue" }, `Y ${archivos.length - 30} más.`)] : []));
    zip.hidden = !archivos.some((f) => /\.zip$/i.test(f.ruta)); };
  const elegir = (mas) => h("input", { type: "file", multiple: true, hidden: true, onchange: (ev) => { archivos.push(...[...ev.target.files].map((f) => ({ ruta: f.webkitRelativePath || f.name, archivo: f }))); ev.target.value = ""; listar(); }, ...mas });
  const sueltos = elegir({ "data-que": "archivos" }), carpeta = elegir({ webkitdirectory: true, "data-que": "carpeta" }), zip = h("div", { hidden: true }, campo(["abrir", "Descomprimir los zip al enviarlos", { type: "checkbox", checked: true }]));
  const plazo = h("div", { hidden: true }, campo(["limite", "Fecha límite (opcional)", { type: "datetime-local", required: false, ayuda: "Al llegar la hora se recoge lo de quien no haya entregado. Si su escritorio está parado, se recoge cuando lo inicie y queda señalado." }]));
  const recoge = campo(["recoge", "Recoger lo que haga cada persona", { type: "checkbox" }]); recoge.querySelector("input").addEventListener("change", (ev) => { plazo.hidden = !ev.target.checked; });
  const b = h("button", { type: "submit" }, "Repartir"), f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true; let id;
    try {
      const d = Object.fromEntries(new FormData(f)), pide = f.recoge.checked, total = archivos.reduce((s, x) => s + x.archivo.size, 0);
      if (!archivos.length && !pide) throw new Error("Añade algún archivo o marca que se recoja el trabajo.");
      if (total > MAXIMO) throw new Error(`Los archivos suman ${mb(total)} y el máximo es ${mb(MAXIMO)}.`);
      id = (await api("tareas", "POST", { titulo: d.titulo, detalle: d.detalle, recoge: pide, limite: pide && d.limite ? new Date(d.limite).getTime() / 1000 : null, escritorios: gente.leer(), despliegue: a.startsWith("despliegue:") ? a.slice(11) : null })).id;
      let hechos = 0; barra.hidden = !total;
      for (const [i, x] of archivos.entries()) { dice.textContent = `Subiendo ${i + 1} de ${archivos.length}…`; await subir(id, x.ruta, x.archivo, f.abrir.checked, (n) => { barra.value = (hechos + n) / total; }); hechos += x.archivo.size; }
      await api(`tareas/${id}/repartir`, "POST"); caja.close(); avisar("Repartiendo. Quien tenga el escritorio parado lo recibirá al iniciarlo."); location.hash = "tareas/" + id;
    } catch (e) { error.textContent = e.message; error.hidden = false; barra.hidden = true; dice.textContent = ""; if (id) api("tareas/" + id, "DELETE").catch(() => {}); }
    b.disabled = false;
  } }, campo(["titulo", "Título", { maxlength: 60, placeholder: "Por ejemplo, Práctica 3", ayuda: "Será el nombre de la carpeta en su escritorio." }]), campo(["detalle", "Instrucciones", { maxlength: 500, required: false }]),
  h("label", {}, "Para"), elegirAmbito(a, (v) => { a = v; gente.poner(v); }), h("details", { class: "mas" }, h("summary", {}, "Elegir personas"), gente.nodo),
  h("label", {}, "Archivos"), h("div", { class: "fila" }, h("button", { type: "button", class: "suave", onclick: () => sueltos.click() }, icono("mas"), "Añadir archivos"), h("button", { type: "button", class: "suave", onclick: () => carpeta.click() }, icono("mas"), "Añadir una carpeta"), sueltos, carpeta), lista, zip, h("p", { class: "tenue" }, `Hasta ${mb(MAXIMO)} en total.`),
  recoge, plazo, error, barra, dice, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => caja.close() }, "Cancelar"), b));
  const caja = dialogo("Repartir archivos o una tarea", f); caja.classList.add("ancho");
}

// Docente
let detalle = null;
const idActual = () => { const [v, id] = location.hash.slice(1).split("/"); return v === "tareas" ? id : null; };
async function cargar() {
  const id = idActual();
  if (!id || !alMenos("docente")) { detalle = null; return; }
  try { const d = await api("tareas/" + id); if (idActual() !== id) return; if (JSON.stringify(d) !== JSON.stringify(detalle)) { detalle = d; pintar(true); } } catch (e) { if (detalle?.id === id || detalle === null) { detalle = { id, error: e.message }; pintar(true); } }
}
ganchos.datos.push(() => { if (idActual()) cargar(); });
addEventListener("hashchange", () => { detalle = null; cargar(); });

const REPARTO = { pendiente: ["En espera", ""], copiando: ["Enviando", "paso"], hecho: ["Recibido", "listo"], error: ["Error", "error"], sin: ["Sin escritorio", "error"] };
function estadoEntrega(x, t) {
  if (["pendiente", "copiando"].includes(x.entrega)) return [x.entrega === "copiando" ? "Recogiendo" : "Se recogerá al iniciar", "paso"];
  if (x.entrega === "hecho") return { al_acabar: ["Recogido al acabar el plazo", "listo"], tras_plazo: ["Recogido después del plazo", "paso"], tarde: ["Fuera de plazo", "paso"] }[x.como] || ["Entregado", "listo"];
  return { vacia: ["Carpeta vacía", ""], error: ["Error", "error"] }[x.entrega] || ["Sin entregar", ""];
}
const POR = { alumno: "Lo entregó", docente: "Lo recogiste", limite: "Lo recogió Pupitre" };
function verTarea() {
  const t = detalle, vuelve = h("a", { class: "boton suave", href: "#tareas" }, "Todas las tareas");
  if (!t) return [cinta("Tarea", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (t.error) return [cinta("Tarea", ""), h("div", { class: "caja vacio" }, h("h2", {}, t.error), vuelve)];
  const hechas = t.personas.filter((x) => x.entrega_cuando).length, fallos = t.personas.filter((x) => x.reparto === "error").length, orden = (que, d) => api(`tareas/${t.id}/${que}`, "POST", d);
  const cambiar = () => { const f = [["detalle", "Instrucciones", { maxlength: 500, required: false, value: t.detalle }], ...(t.recoge ? [["limite", "Fecha límite", { type: "datetime-local", required: false, value: t.limite ? aLocal(t.limite) : "" }]] : [])];
    const c = h("form", { onsubmit: async (ev) => { ev.preventDefault(); const d = Object.fromEntries(new FormData(c)); const igual = d.limite === (t.limite ? aLocal(t.limite) : ""); try { await orden("editar", { detalle: d.detalle, limite: igual ? t.limite : d.limite ? new Date(d.limite).getTime() / 1000 : null }); x.close(); cargar(); } catch (e) { avisar(e.message, true); } } }, f.map(campo), h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => x.close() }, "Cancelar"), h("button", { type: "submit" }, "Guardar"))), x = dialogo("Cambiar la tarea", c); };
  const mas = () => { const g = personas((e) => t.personas.some((x) => x.persona === e.dueno)); let a = ambitos()[0]?.[0]; g.poner(a);
    const x = dialogo("Enviar a más personas", elegirAmbito(a, (v) => { a = v; g.poner(v); }), g.nodo, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => x.close() }, "Cancelar"), h("button", { onclick: async () => { x.close(); await intentar(() => orden("anadir", { escritorios: g.leer() }), "Repartiendo."); } }, "Enviar"))); };
  return [cinta(t.titulo, t.detalle || (t.recoge ? "Tarea con entrega" : "Archivos repartidos")), h("div", { class: "util" }, vuelve, t.limite && h("span", { class: "chapa " + (vencida(t) ? "error" : "paso") }, (vencida(t) ? "Terminó: " : "Hasta: ") + corta(t.limite)), t.recoge && h("span", { class: "tenue" }, `${hechas} de ${t.personas.length} con entrega`), h("span", { class: "hueco" }),
    fallos > 0 && h("button", { class: "suave", onclick: () => intentar(() => orden("reintentar")) }, "Reintentar los fallidos"),
    t.recoge && boton("tareas", "Recoger ahora", "suave", () => confirmar("Recoger las entregas", "Se copia la carpeta «Entregar» de quien aún no ha entregado. Los escritorios parados se recogerán al iniciarse. El alumnado recibe un aviso.", "Recoger", () => intentar(() => orden("recoger")))),
    t.recoge && (hechas ? h("a", { class: "boton", href: `/api/tareas/${t.id}/entregas.zip`, download: "" }, icono("bajar"), "Descargar entregas") : h("button", { disabled: true, title: "Aún no hay entregas" }, icono("bajar"), "Descargar entregas")),
    menuDe("t" + t.id, [["Cambiar instrucciones o plazo", cambiar], ["Enviar a más personas", mas], ["Eliminar la tarea", () => confirmar(`Eliminar «${t.titulo}»`, "Se borran de Pupitre los archivos y todas las entregas recogidas. Lo que haya en los escritorios se queda.", "Eliminar", async () => { if (await intentar(() => api("tareas/" + t.id, "DELETE"), "Tarea eliminada.")) location.hash = "tareas"; }), 1]])),
  t.archivos.length > 0 && h("details", { class: "caja mas" }, h("summary", {}, `Carpeta «${t.carpeta}»: ${cuantos(t.archivos.length, "archivo", "archivos")}, ${mb(t.archivos.reduce((s, f) => s + f.tamano, 0))}`), h("ul", { class: "archivos" }, t.archivos.slice(0, 200).map((f) => h("li", {}, h("span", { class: "hueco" }, f.ruta), h("span", { class: "tenue" }, mb(f.tamano)))))),
  cuadro(["Persona", "Archivos", ...(t.recoge ? ["Entrega", "Cuándo", "Contenido", ""] : [])], t.personas.map((x) => {
    const [r, rc] = REPARTO[x.reparto], [e, ec] = estadoEntrega(x, t), parado = x.reparto === "pendiente" && x.estado !== "listo";
    return [h("div", {}, h("strong", {}, x.nombre), h("div", { class: "tenue" }, x.grupo)), h("div", {}, h("span", { class: "chapa " + rc }, r), h("div", { class: "tenue" }, x.reparto_aviso || (parado ? "Llegará al iniciar su escritorio" : ""))),
      ...(t.recoge ? [h("div", {}, h("span", { class: "chapa " + ec }, e), h("div", { class: "tenue" }, x.entrega_aviso || (x.como === "tras_plazo" && x.entrega_por === "limite" ? "Su escritorio estaba parado al acabar el plazo. Pudo cambiar algo antes de recogerlo." : ""))), h("div", { class: "tenue" }, x.entrega_cuando ? [cuando(x.entrega_cuando), h("div", {}, POR[x.entrega_por])] : "–"), x.n ? `${cuantos(x.n, "archivo", "archivos")}, ${mb(x.bytes)}` : "–",
        h("td", { class: "fin" }, h("div", { class: "fila" }, x.entrega_cuando && h("a", { class: "redondo", href: `/api/tareas/${t.id}/entregas.zip?escritorio=${x.escritorio}`, download: "", "aria-label": "Descargar la de " + x.nombre, title: "Descargar la suya" }, icono("bajar")), x.reparto === "hecho" && x.estado && redondo("repite", "Volver a recoger la de " + x.nombre, () => x.entrega_cuando && (x.entrega_por !== "docente" || vencida(t))
          ? confirmar("Sustituir la entrega de " + x.nombre, `${x.entrega_por === "alumno" ? "La entregó" : "Se recogió"} el ${cuando(x.entrega_cuando)}. Si la vuelves a recoger, esa se borra y queda la de ahora${vencida(t) ? ", señalada como recogida después del plazo" : ""}.`, "Sustituir", () => intentar(() => orden("recoger", { escritorio: x.escritorio, sustituir: true })))
          : intentar(() => orden("recoger", { escritorio: x.escritorio })))))] : [])];
  }))];
}
function verTareas() {
  if (idActual()) return verTarea();
  const l = datos.tareas, cabeza = cinta("Tareas", "Reparte archivos y recoge el trabajo de toda la clase"), crear = boton("mas", "Repartir archivos o una tarea", null, () => nuevaTarea());
  if (!l.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Reparte archivos sin salir de aquí"), h("p", { class: "tenue" }, "Aparecen en una carpeta del escritorio de cada persona. Si quieres, Pupitre recoge su trabajo y te lo da en un zip con una carpeta por persona."), crear)];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "tenue" }, cuantos(l.length, "tarea", "tareas")), h("span", { class: "hueco" }), crear),
    cuadro(["Tarea", "Recibida", "Entregas", "Plazo", "Creada", ""], l.map((t) => [h("div", {}, h("a", { href: "#tareas/" + t.id }, h("strong", {}, t.titulo)), h("div", { class: "tenue" }, [t.archivos ? cuantos(t.archivos, "archivo", "archivos") : "Sin archivos", t.autor !== yo.nombre && t.autor].filter(Boolean).join(" · "))),
      h("div", { class: "fila" }, `${t.repartidas} de ${t.personas}`, t.fallos > 0 && h("span", { class: "chapa error" }, cuantos(t.fallos, "fallo", "fallos"))), t.recoge ? h("div", { class: "avance" }, h("progress", { max: t.personas, value: t.entregadas, "aria-label": "Entregas" }), `${t.entregadas} de ${t.personas}`) : h("span", { class: "tenue" }, "No se recoge"),
      t.limite ? h("span", { class: vencida(t) ? "tenue" : "" }, (vencida(t) ? "Terminó " : "") + corta(t.limite)) : h("span", { class: "tenue" }, "–"), h("span", { class: "tenue" }, cuando(t.creado)), h("td", { class: "fin" }, h("a", { class: "boton suave", href: "#tareas/" + t.id }, "Ver"))]))];
}

// Alumnado
function verMias() {
  const l = datos.tareas, entregar = (t) => intentar(() => api(`tareas/${t.id}/entregar`, "POST", { escritorio: t.escritorio }), "Entregando tu carpeta.");
  return [cinta("Tareas", "Lo que te ha enviado tu docente"), l.length ? h("div", { class: "rejilla" }, l.map((t) => tareaAlumno(t, entregar))) : h("div", { class: "caja vacio" }, h("h2", {}, "No tienes tareas"), h("p", { class: "tenue" }, "Cuando tu docente envíe archivos o una tarea, aparecerán aquí y en tu escritorio."))];
}
ganchos.vistas.push({ id: "tareas", titulo: "Tareas", ver: () => alMenos("docente") ? verTareas() : verMias(), icono: "tareas", rol: "alumno", seccion: "", orden: 5 });
