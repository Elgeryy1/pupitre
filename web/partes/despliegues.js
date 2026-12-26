import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, descargar, dialogo, enviado, formulario, ganchos, gb, guarda, h, intentar, junta, menuDe, nombreGrupo, pedir, plazo, redondo, sueltosDe, yo, equipo, consultar } from "../nucleo.js";
import { QUIETO, VIVO, chapa, hacer, opciones } from "../app.js";
import { colorDe, icono, portada } from "../dibujos.js";
import { csv, escribir, fijarAmbito, mirar } from "./aula.js";
import { nuevaTarea } from "./tareas.js";
import { confirmarBorrado } from "./efecto.js";
import { marca, permiso } from "./copiloto.js";

const orden = (d, accion, cuerpo = {}) => api(`despliegues/${d.id}/${accion}`, "POST", cuerpo);
const cuantos = (n, uno = "escritorio", varios = "escritorios") => `${n} ${n === 1 ? uno : varios}`;
// Las órdenes en bloque pueden cumplirse a medias: se dice qué ha faltado.
export async function bloque(f, bien) {
  const r = await intentar(f);
  if (!r) return;
  if (r.hechos != null) avisar(r.hechos ? bien(r.hechos) : "No había nada que hacer.");
  if (r.distinto) avisar(`Ha cambiado algo desde que lo miraste: el resultado no es el que se enseñó. ${r.hechos === 1 ? "Se ha creado 1 escritorio." : `Se han creado ${r.hechos} escritorios.`}`, true);
  if (r.fallos?.length) avisar("No se ha podido con: " + r.fallos.slice(0, 6).join(" ") + (r.fallos.length > 6 ? ` Y ${r.fallos.length - 6} más.` : ""), true);
  return r;
}
// Qué pasa con lo que se quita: depende de lo que guarde la categoría de cada cual.
const destino = (es) => es.some((e) => !guarda(e.categoria)) ? "Se borra para siempre, con los archivos del alumnado." : `Queda en la papelera, con los archivos del alumnado, durante ${plazo(Math.min(...es.map((e) => guarda(e.categoria))))}.`;
const de = (d) => datos.escritorios.filter((e) => e.despliegue === d.id);
const faltan = (d) => { const hay = new Set(de(d).map((e) => e.dueno + "/" + e.pieza)); return d.gente.flatMap((q) => d.piezas.filter((z) => !hay.has(q.id + "/" + z.id))).length; };
const plantillas = () => datos.plantillas.filter((p) => p.estado === "lista" && p.activa).map((p) => [p.id, p.nombre]);
export { equipo };
export const leer = (nodo) => { const d = {}; for (const c of nodo.querySelectorAll("[name]")) if (c.type !== "radio" || c.checked) d[c.name] = c.type === "checkbox" ? c.checked : c.value; return { ...d, ram: +d.ram, cpu: +d.cpu }; };
// Los mismos campos se repiten por cada escritorio: sus identificadores no pueden coincidir.
export function campos(l, n) {
  const d = h("div", {}, l.map((c) => Array.isArray(c[0]) ? h("div", { class: "dos" }, c.map(campo)) : campo(c)));
  for (const x of d.querySelectorAll("[id]")) x.id += "-" + n;
  for (const x of d.querySelectorAll("[for]")) x.htmlFor += "-" + n;
  for (const x of d.querySelectorAll("[aria-describedby]")) x.setAttribute("aria-describedby", x.getAttribute("aria-describedby") + "-" + n);
  return d;
}
export function destinatarios(quitar = () => false) {
  const alumnos = datos.personas.filter((p) => p.rol === "alumno" && !quitar(p)), grupos = datos.grupos, marcas = [];
  const casilla = (con, valor, t, cuenta) => { const i = h("input", { type: "checkbox" }); marcas.push([i, con, String(valor)]); return h("label", { class: "casilla" }, i, t, cuenta && h("span", { class: "tenue" }, cuenta)); };
  return { nodo: h("div", {}, grupos.length > 0 && h("fieldset", {}, h("legend", {}, "Grupos"), grupos.map((g) => casilla("grupo", g.clave, nombreGrupo(g), cuantos(g.alumnado.filter((id) => !quitar({ id })).length, "persona", "personas")))),
    alumnos.length > 0 && h("details", { class: "mas" }, h("summary", {}, "Personas concretas"), h("div", { class: "comparte" }, alumnos.map((p) => casilla("persona", p.id, p.nombre, p.grupo)))), !grupos.length && !alumnos.length && h("p", { class: "nota" }, "Aún no hay alumnado. Prepara antes una clase.")),
  leer: () => marcas.filter(([i]) => i.checked).map(([, con, valor]) => ({ con, valor })) };
}
// Diálogo con contenido propio y un botón que envía
export function envio(titulo, contenido, texto, hacer, clase) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, texto);
  const f = h("form", { onsubmit: async (ev) => { ev.preventDefault(); b.disabled = true; error.hidden = true; try { await hacer(); enviado(f); d.close(); } catch (e) { error.textContent = e.message; error.hidden = false; error.scrollIntoView({ block: "nearest" }); } b.disabled = false; } }, contenido, error,
    h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), b));
  const d = dialogo(titulo, f); if (clase) d.classList.add(clase); return d;
}

// ---- Antes de repartir: lo que va a pasar, sin crear nada todavía.
const porMotivo = (l) => [...l.reduce((m, x) => m.set(x.motivo, (m.get(x.motivo) || new Set()).add(x.nombre)), new Map())]
  .map(([motivo, quienes]) => h("li", {}, h("strong", {}, motivo), " ", [...quienes].join(", ")));
function vista(p) {
  const n = p.escritorios, sin = p.fuera.filter((x) => !x.tiene), ya = p.fuera.filter((x) => x.tiene), fuera = new Set(sin.map((x) => x.nombre + "/" + x.grupo)).size, no = p.encender.no;
  return h("div", { class: "previa", tabindex: -1 },
    h("p", { role: "status" }, h("strong", {}, n ? `Se ${n === 1 ? "creará 1 escritorio" : `crearán ${n} escritorios`} para ${cuantos(p.personas, "persona", "personas")}.` : "No se creará ningún escritorio."),
      fuera > 0 && ` ${fuera === 1 ? "1 persona se queda sin alguno" : `${fuera} personas se quedan sin alguno`}.`),
    fuera > 0 && [h("h3", {}, "A quién no se le crea"), h("ul", {}, porMotivo(sin))],
    ya.length > 0 && h("details", { class: "mas" }, h("summary", {}, ya.length === 1 ? "1 persona ya tiene el suyo" : `${ya.length} personas ya tienen el suyo`), h("p", {}, ya.map((x) => x.nombre).join(", "))),
    n > 0 && (no.length ? [h("h3", {}, "Iniciarlos todos a la vez"), h("p", { class: "nota" }, `Se crean igual, pero ahora solo se podrían tener en marcha ${p.encender.pueden} de ${n} a la vez.`), h("ul", {}, porMotivo(no))]
      : h("p", { class: "tenue" }, `Ahora se podrían tener todos en marcha a la vez (${gb(p.ram)} de memoria).`)),
    p.reciben.length > 0 && h("details", { class: "mas", open: p.reciben.length <= 6 }, h("summary", {}, `Quién los recibe (${p.reciben.length})`),
      h("ul", {}, p.reciben.map((q) => h("li", {}, h("strong", {}, q.nombre), q.grupo && ` · ${q.grupo}`, p.reciben.some((x) => x.escritorios.length > 1) && `: ${q.escritorios.join(", ")}`)))));
}
const crearN = (n) => n ? `Crear ${cuantos(n)}` : "Seguir sin crear escritorios";
const previa = (accion, id, cuerpo) => api("reparto/previa", "POST", { accion, id, datos: cuerpo });
// Como «envio», en dos pasos: primero se mira y después se confirma. `pedir` da lo que se va a mandar, y si no crea nada, `accion` va vacía.
export function repartoEnDosPasos(titulo, contenido, texto, pedir, enviar, clase, fallar) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, "Ver qué se creará"), paso = h("div", {}), datosDe = h("div", {}, contenido);
  let visto = null;
  const volver = h("button", { type: "button", class: "suave", hidden: true, onclick: () => { visto = null; paso.replaceChildren(); datosDe.hidden = false; volver.hidden = true; error.hidden = true; b.textContent = "Ver qué se creará"; b.focus(); } }, "Volver");
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true;
    try {
      const x = visto || pedir();
      if (visto || !x.accion) { await enviar(visto ? { ...x.datos, sello: visto.sello } : x.datos); d.close(); }
      else {
        const p = await previa(x.accion, x.id, x.datos), v = vista(p);
        visto = { ...x, sello: p.sello }; datosDe.hidden = true; volver.hidden = false; paso.replaceChildren(v); b.textContent = crearN(p.escritorios); v.focus();
      }
    } catch (e) { error.textContent = e.message; error.hidden = false; error.scrollIntoView({ block: "nearest" }); fallar?.(e); }
    b.disabled = false;
  } }, datosDe, paso, error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), volver, b));
  // Si no hay nada que mirar, el botón dice lo que hace.
  f.addEventListener("change", () => { if (!visto) b.textContent = pedir().accion ? "Ver qué se creará" : texto; });
  const d = dialogo(titulo, f); if (clase) d.classList.add(clase); return d;
}

export function nuevo() {
  const para = destinatarios(), piezas = [], lista = h("div", { class: "piezas" }); let n = 0;
  const datosDe = campos([["nombre", "Nombre", { maxlength: 50, placeholder: "Por ejemplo, Práctica de redes" }], ["detalle", "Descripción", { maxlength: 200, required: false }]], "d");
  const otra = () => {
    const c = campos([["nombre", "Nombre del escritorio", { maxlength: 40, value: piezas.length ? "Escritorio " + (piezas.length + 1) : "Escritorio" }], ["plantilla", "Plantilla", { opciones: plantillas() }], ...equipo(), ...junta("campos", "clase")], ++n);
    const caja = h("div", { class: "caja pieza" }, piezas.length > 0 && h("button", { type: "button", class: "limpio quita", "data-quita": true, "aria-label": "Quitar este escritorio", title: "Quitar", onclick: () => { piezas.splice(piezas.indexOf(c), 1); caja.remove(); mas.hidden = false; } }, icono("cierra")), c);
    piezas.push(c); lista.append(caja); mas.hidden = piezas.length >= 6;
  };
  const mas = h("button", { type: "button", class: "suave", "data-mas": ".caja.pieza", onclick: otra }, icono("mas"), "Añadir otro escritorio por persona");
  const extra = campos([["visible", "Visible para el alumnado desde ahora", { type: "checkbox", checked: true }], ...permisos(), ["encender", "Iniciar los escritorios al terminar", { type: "checkbox" }]], "x");
  otra();
  repartoEnDosPasos("Nuevo despliegue", [h("p", { class: "tenue" }, "Los mismos escritorios para cada persona, manejados todos a la vez."), datosDe, h("h3", {}, "¿Para quién?"), para.nodo, h("h3", {}, "¿Qué tendrá cada persona?"), lista, mas, extra], "Crear despliegue", () => ({ accion: "crear", datos: { ...leer(datosDe), ...leer(extra), para: para.leer(), piezas: piezas.map(leer) } }), async (cuerpo) => {
    const r = await api("despliegues", "POST", cuerpo);
    location.hash = "despliegues/" + r.id; await bloque(async () => r, (x) => `Preparando ${cuantos(x)}.`);
  }, "ancho");
}

const visibilidad = (d) => d.borrando ? h("span", { class: "chapa " + (d.pendiente ? "error" : "paso") }, d.pendiente ? "No se puede eliminar" : "Eliminando") : d.visible ? h("span", { class: "chapa listo" }, "Visible") : h("span", { class: "chapa" }, "Oculto");
function tarjeta(d) {
  const es = de(d), f = faltan(d), vivos = es.filter((e) => VIVO.includes(e.estado)).length;
  return h("article", { class: "tarjeta franja c" + colorDe(d.id), "data-id": d.id }, h("div", { class: "visor bajo" }, portada(d.id, colorDe(d.id)), h("div", { class: "velo" }), h("a", { class: "toca", href: "#despliegues/" + d.id, "aria-label": "Abrir " + d.nombre }), h("span", { class: "pestana" }, icono("despliegues")),
    h("div", { class: "rotulo" }, h("h3", {}, d.nombre), h("span", {}, `${cuantos(d.gente.length, "persona", "personas")} · ${d.piezas.map((z) => z.nombre).join(", ")}`))),
  h("div", { class: "esquina" }, f > 0 && h("span", { class: "chapa paso" }, f === 1 ? "Falta 1" : `Faltan ${f}`), sinDocente(d), visibilidad(d)),
  d.pendiente && h("p", { class: "nota mal" }, d.pendiente), h("div", { class: "mando" }, h("span", { class: "tenue" }, `${vivos} de ${es.length} en marcha${d.dueno === yo.id ? "" : ` · de ${d.dueno_nombre || "nadie"}`}`), h("a", { class: "boton suave", href: "#despliegues/" + d.id }, "Gestionar")));
}

function ocultar(d, persona) {
  const vivos = de(d).filter((e) => VIVO.includes(e.estado) && (!persona || e.dueno === persona.id)).length;
  const f = async (parar) => { x.close(); await bloque(() => orden(d, "ver", { visible: false, parar, ...(persona ? { persona: persona.id } : {}) }).then((r) => parar ? r : {}), (n) => `Oculto. Se paran ${cuantos(n)}.`); };
  if (!vivos) return intentar(() => orden(d, "ver", { visible: false, ...(persona ? { persona: persona.id } : {}) }), "Oculto: ya no lo ven ni pueden abrirlo.");
  const x = dialogo(persona ? "Ocultar a " + persona.nombre : `Ocultar «${d.nombre}»`, h("p", {}, "Desaparece de su página y, si lo tienen abierto, se cierra. No se borra nada."), h("p", {}, `Hay ${cuantos(vivos)} en marcha. Si los paras, perderán lo que no hayan guardado.`),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => x.close() }, "Cancelar"), h("button", { class: "suave", onclick: () => f(true) }, "Ocultar y parar"), h("button", { onclick: () => f(false) }, "Solo ocultar")));
}
const mostrar = (d, persona) => intentar(() => orden(d, "ver", { visible: true, ...(persona ? { persona: persona.id } : {}) }), "Visible.");

function anadir(d) {
  const para = destinatarios((p) => d.gente.some((q) => q.id === p.id)), extra = campos([["encender", "Iniciar los escritorios nuevos", { type: "checkbox" }]], "x");
  repartoEnDosPasos("Añadir personas", [para.nodo, extra], "Añadir", () => ({ accion: "anadir", id: d.id, datos: { para: para.leer(), ...leer(extra) } }), async (cuerpo) => { const r = await orden(d, "anadir", cuerpo); await bloque(async () => r, (n) => `Preparando ${cuantos(n)}.`); });
}
async function codocentes(d, propietario) {
  const l = await consultar(() => api("docentes")), marcas = [];
  if (!l) return;
  if (!l.length) return avisar("No hay más docentes en tu categoría.", true);
  envio(propietario ? "Cambiar de responsable" : "Codocentes", [h("p", { class: "tenue" }, propietario ? d.dueno === yo.id ? "Dejarás de ser responsable de este despliegue." : "Elige a quien lleve ahora el grupo. Los escritorios no cambian." : "Pueden ver las pantallas y manejar estos escritorios, aunque no lleven el grupo. No pueden eliminar el despliegue ni elegir codocentes."),
    h("div", { class: "comparte" }, l.map((p) => { const i = h("input", { type: propietario ? "radio" : "checkbox", name: "quien", checked: !propietario && d.codocentes.some((c) => c.id === p.id) }); marcas.push([i, p.id]); return h("label", { class: "casilla" }, i, p.nombre); }))], "Guardar", async () => {
    const ids = marcas.filter(([i]) => i.checked).map(([, id]) => id);
    if (propietario && !ids.length) throw new Error("Elige a quién.");
    await intentar(() => orden(d, propietario ? "dueno" : "codocentes", propietario ? { persona: ids[0] } : { personas: ids }), "Guardado.");
  });
}
// Qué puede hacer el alumnado con lo suyo. No da más de lo que permita el portal.
function permisos(d = { restaurable: true }) {
  const casilla = (nombre, texto, puesto, mas) => [nombre, texto, { type: "checkbox", checked: puesto, ...mas }];
  return [casilla("restaurable", "El alumnado puede restaurar su escritorio", !!d.restaurable),
    casilla("puntos", "El alumnado puede guardar puntos de recuperación", !d.sin_puntos),
    casilla("enlaces", "El alumnado puede crear enlaces directos a su escritorio", !!d.con_enlaces && !!datos.enlaces,
      datos.enlaces ? null : { disabled: true, ayuda: "Administración tiene desactivados los enlaces directos en este portal." })];
}
function editar(d) {
  pedir("Editar despliegue", null, [["nombre", "Nombre", { maxlength: 50, value: d.nombre }], ["detalle", "Descripción", { maxlength: 200, required: false, value: d.detalle }], ...permisos(d)], "Guardar", (x) => {
    if (!datos.enlaces) delete x.enlaces;
    const n = d.enlaces_alumnado;
    if (x.enlaces !== false || !n) return orden(d, "editar", x);
    // Antes de guardar, qué pasa con los que ya existen.
    setTimeout(() => confirmar("Quitar los enlaces del alumnado", `${n === 1 ? "Se anula 1 enlace que ha creado" : `Se anulan ${n} enlaces que ha creado`} el alumnado: quien ${n === 1 ? "lo" : "los"} tenga deja de poder entrar y se corta su pantalla si la tiene abierta. Los que has creado tú siguen valiendo.`, n === 1 ? "Anular el enlace" : "Anular los enlaces", () => intentar(() => orden(d, "editar", x), "Guardado.")));
  });
}
function pieza(d, z) {
  const c = campos([["nombre", "Nombre del escritorio", { maxlength: 40, value: z ? z.nombre : "Escritorio " + (d.piezas.length + 1) }], ...(z ? [] : [["plantilla", "Plantilla", { opciones: plantillas() }]]), ...equipo(z), ...(z ? [] : [...junta("campos", "clase"), ["encender", "Iniciarlos al terminar", { type: "checkbox" }]])], "p");
  const enviar = async (cuerpo) => { const r = await orden(d, "pieza", cuerpo); await bloque(async () => r, (n) => `Preparando ${cuantos(n)}.`); };
  if (z) envio("Cambiar el equipo", [h("p", { class: "tenue" }, "Cambia a la vez en todas las personas. Tienen que estar parados."), c], "Guardar", () => enviar({ ...leer(c), id: z.id }));
  else repartoEnDosPasos("Otro escritorio por persona", c, "Añadir", () => ({ accion: "pieza", id: d.id, datos: leer(c) }), enviar);
}
const enlaces = (d) => {
  const f = formulario([["dias", "Valen durante", { opciones: [["1", "1 día"], ["7", "7 días"], ["30", "30 días"], ["", "Hasta que los quite"]], value: "7" }], ["nuevos", "Solo a quien no tiene enlace", { type: "checkbox" }]], "Crear y descargar CSV", async (v) => {
    const r = await orden(d, "enlaces", { dias: v.dias ? +v.dias : null, nuevos: v.nuevos }); if (!r.filas.length) throw new Error(v.nuevos ? "Todos tienen ya su enlace." : "Aún no hay ningún escritorio."); x.close();
    descargar(`Enlaces ${d.nombre}.csv`.replace(/[\\/:*?"<>|]/g, "-"), csv([["Nombre", "Usuario", "Escritorio", "Enlace"], ...r.filas.map((f) => [f.nombre, f.usuario, f.escritorio, new URL(f.enlace, location.origin).href])]));
  }, h("button", { type: "button", class: "suave", onclick: () => x.close() }, "Cancelar"));
  const x = dialogo("Enlaces directos", h("p", {}, "Una dirección por escritorio para abrirlo sin cuenta. Quien tenga el enlace puede usarlo: da a cada persona solo el suyo."), h("p", { class: "tenue" }, "Si ya tenían enlace, el anterior deja de valer, salvo que marques «Solo a quien no tiene enlace»."), f);
};
// Lo que se podrá recuperar de verdad, según lo que guarde cada categoría.
const vuelta = (d) => {
  const horas = de(d).map((e) => guarda(e.categoria)), max = Math.max(guarda(d.categoria), ...horas), ya = horas.filter((x) => !x).length;
  if (!max) return `${horas.length ? "Se borra para siempre, con los archivos del alumnado. " : ""}No se podrá recuperar.`;
  const antes = Math.min(max, ...horas.filter(Boolean));
  return `Se podrá recuperar entero desde la Papelera durante ${plazo(max)}: escritorios con sus archivos, sus redes de prácticas, a quién va dirigido, codocentes y horarios. Las reservas de sus escritorios se anulan y no vuelven.`
    + (ya ? ` ${ya === 1 ? "1 escritorio se borra" : `${ya} escritorios se borran`} para siempre ahora mismo, sin papelera en su categoría.` : "") + (antes < max ? ` Algunos escritorios solo se guardan ${plazo(antes)}.` : "");
};
const eliminar = (d) => { const n = de(d).length, queda = `${vuelta(d)} Las tareas y entregas guardadas en Pupitre se conservan.`; confirmarBorrado(`Eliminar «${d.nombre}»`, "despliegues/" + d.id, {}, [`${n ? `También se ${n === 1 ? "elimina su escritorio" : `eliminan sus ${n} escritorios`}. ` : ""}${queda}`, queda], "Eliminar todo", async (r) => { await api(r, "DELETE"); avisar("Eliminando el despliegue."); location.hash = "despliegues"; }); };

function celda(e) {
  if (!e) return h("span", { class: "tenue" }, "Falta");
  return h("div", { class: "fila" }, chapa(e), e.oculto && h("span", { class: "chapa", title: "No lo ve su persona" }, icono("oculto"), "Oculto"), marca(e), VIVO.includes(e.estado) && redondo("ojo", "Mirar su pantalla", () => mirar(e)),
    QUIETO.includes(e.estado) ? redondo("iniciar", "Iniciar", () => hacer(e, "encender")) : VIVO.includes(e.estado) && redondo("parar", "Parar", () => hacer(e, "apagar")), opciones(e));
}
// Antes de crear los que faltan, cuáles son: puede haber alguno que se borró a propósito.
const pendientes = new Set();
async function consultarUna(clave, f) {
  if (pendientes.has(clave)) return;
  pendientes.add(clave);
  try { return await consultar(f); } finally { pendientes.delete(clave); }
}
async function crearFaltan(d, encender) {
  const p = await consultarUna(`faltan/${d.id}`, () => previa("faltan", d.id, {}));
  if (!p) return;
  if (!p.escritorios && p.fuera.every((x) => x.tiene)) return avisar("No falta ninguno.");
  const x = dialogo(p.escritorios === 1 ? "Crear el que falta" : "Crear los que faltan", h("p", {}, "También se vuelven a crear los que se hayan eliminado a mano, vacíos."), vista(p),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => x.close() }, "Cancelar"), p.escritorios > 0 && h("button", { onclick: () => { x.close(); bloque(() => orden(d, "faltan", { encender, sello: p.sello }), (n) => `Preparando ${cuantos(n)}.`); } }, crearN(p.escritorios))));
}
// Los que van con una versión vieja de su plantilla. La lista que vale la da el servidor.
const viejo = (e) => { const p = datos.plantillas.find((x) => x.id === e.plantilla); return !!p && p.version > e.version && !e.edita; };
const pierde = (a) => !a.tocado ? "No se pierde nada: no se ha usado desde que se preparó." : !a.horas ? "Se borran para siempre sus archivos, programas y ajustes." : `Sus archivos, programas y ajustes salen del escritorio y quedan ${plazo(a.horas)} como punto de recuperación.${a.suelta ? " Se borra el más antiguo de los que ya se guardaron antes de restaurar." : ""}`;
async function ponerAlDia(d) {
  const r = await consultarUna(`atrasados/${d.id}`, () => orden(d, "atrasados", { ver: true }));
  if (!r) return;
  if (!r.atrasados.length) return avisar("Todos van con la versión actual.");
  const van = r.atrasados.filter((a) => !a.salta), quedan = r.atrasados.filter((a) => a.salta), personas = new Set(van.map((a) => a.persona)).size;
  const quien = (a) => [h("strong", {}, a.nombre), d.piezas.length > 1 && ` (${a.escritorio})`];
  const x = dialogo("Pasar a la versión nueva", h("p", {}, van.length ? `${cuantos(van.length)} de ${cuantos(personas, "persona", "personas")} ${van.length === 1 ? "vuelve" : "vuelven"} a la plantilla de ahora.` : "Ahora no se puede pasar ninguno."),
    van.length > 0 && h("div", { class: "previa" }, h("ul", {}, van.map((a) => h("li", {}, quien(a), `, versión ${a.version} a ${a.nueva}. ${pierde(a)}`)))),
    quedan.length > 0 && [h("h3", {}, quedan.length === 1 ? "Uno se queda como está" : `${quedan.length} se quedan como están`), h("div", { class: "previa" }, h("ul", {}, quedan.map((a) => h("li", {}, quien(a), `: ${a.salta}`))))],
    van.length > 0 && h("p", { class: "tenue" }, "Los puntos guardados a mano, los diarios o semanales y el disco de datos adicional no cambian."),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => x.close() }, van.length ? "Cancelar" : "Cerrar"), van.length > 0 && h("button", { onclick: () => { x.close(); bloque(() => orden(d, "atrasados", { escritorios: van.map((a) => ({ id: a.id, tocado: a.tocado })) }), (n) => `Pasando ${cuantos(n)} a la versión nueva.`); } }, van.some((a) => a.tocado && !a.horas) ? `Borrar y pasar ${van.length}` : `Pasar ${van.length}`)));
}
const lista = (d) => {
  const cosas = [["restaurar", d.restaurable], ["guardar puntos", !d.sin_puntos], ["crear enlaces", d.con_enlaces && datos.enlaces]];
  const di = (si, t) => { const l = cosas.filter((c) => !c[1] === !si).map((c) => c[0]); return l.length ? `${t} ${l.length > 1 ? l.slice(0, -1).join(", ") + (si ? " y " : " ni ") + l.at(-1) : l[0]}. ` : ""; };
  return di(true, "El alumnado puede") + di(false, "No puede");
};
const sinDocente = (d) => d.sin_docente.length > 0 && h("span", { class: "chapa paso", title: `${d.dueno_nombre || "Su responsable"} ya no lleva ${d.sin_docente.join(", ")}` }, "Sin docente");
function detalle(d) {
  const es = de(d), f = faltan(d), atras = es.filter(viejo).length, vivos = es.filter((e) => VIVO.includes(e.estado)).length, quietos = es.filter((e) => QUIETO.includes(e.estado)).length;
  // Quien ya no está en el grupo pero conserva escritorio también sale.
  const gente = [...d.gente, ...[...new Map(es.filter((e) => !d.gente.some((q) => q.id === e.dueno)).map((e) => [e.dueno, { id: e.dueno, nombre: e.dueno_nombre, grupo: e.grupo, fuera: true }])).values()]];
  return [cinta(d.nombre, d.detalle || "Despliegue"), h("div", { class: "util" }, h("a", { class: "boton suave", href: "#despliegues" }, "Volver"), visibilidad(d), h("span", { class: "tenue" }, `${vivos} de ${es.length} en marcha`), h("span", { class: "hueco" }),
    quietos > 0 && boton("iniciar", "Iniciar todos", "suave", () => bloque(() => orden(d, "encender"), (n) => `Iniciando ${cuantos(n)}.`)),
    vivos > 0 && boton("parar", "Parar todos", "suave", () => confirmar("Parar todos los escritorios", `Se van a parar ${cuantos(vivos)}. Los archivos guardados se conservan.`, "Parar", () => bloque(() => orden(d, "apagar"), (n) => `Parando ${cuantos(n)}.`))),
    d.visible ? boton("oculto", "Ocultar", "suave", () => ocultar(d)) : boton("ojo", "Mostrar", "suave", () => mostrar(d)),
    boton("tareas", "Repartir archivos", "suave", () => nuevaTarea("despliegue:" + d.id)), boton("aula", "Ver en vivo", null, () => { fijarAmbito("despliegue:" + d.id); location.hash = "aula"; }),
    menuDe("d" + d.id, [["Editar", () => editar(d)], permiso(d), ["Añadir personas", () => anadir(d)], d.piezas.length < 6 && ["Añadir otro escritorio por persona", () => pieza(d)], d.mio && ["Codocentes", () => codocentes(d)], d.mio && ["Cambiar de responsable", () => codocentes(d, true)],
      datos.enlaces && ["Enlaces directos en CSV", () => enlaces(d)], vivos > 0 && ["Forzar la parada de todos", () => confirmar("Forzar la parada", "Se corta la corriente a todos los escritorios. Se puede perder lo que no esté guardado.", "Forzar", () => bloque(() => orden(d, "forzar"), (n) => `Parando ${cuantos(n)}.`))],
      ["Pasar a la versión nueva", () => ponerAlDia(d)],
      ["Restaurar todos", () => confirmar(`Restaurar «${d.nombre}»`, `${cuantos(es.length)} ${es.length === 1 ? "vuelve" : "vuelven"} al estado de la plantilla.${sueltosDe(es)} ${es.some((e) => e.disco2_gb) ? "Los segundos discos se quedan como están. " : ""}${es.some((e) => !guarda(e.categoria)) ? "Se borran para siempre los archivos del alumnado." : "Lo que hay ahora se guarda un tiempo como punto de recuperación."}`, es.some((e) => !guarda(e.categoria)) ? "Borrar y restaurar" : "Restaurar", () => bloque(() => orden(d, "restaurar"), (n) => `Restaurando ${cuantos(n)}.`)), 1], d.mio && ["Eliminar el despliegue", () => eliminar(d), 1]])),
  d.sin_docente.length > 0 && h("div", { class: "nota franjas" }, icono("info"), h("span", { class: "hueco" }, `${d.dueno === yo.id ? "Ya no llevas" : `${d.dueno_nombre || "Nadie"} ${d.dueno_nombre ? "ya no lleva" : "lleva"}`} ${d.sin_docente.join(", ")}: no se crean más escritorios para ese alumnado. ${alMenos("gestor") ? "Puedes pasar el despliegue a otro docente." : "Gestión puede pasarlo a otro docente."} Los que ya existen siguen igual.`),
    alMenos("gestor") && d.mio && h("button", { class: "suave", onclick: () => codocentes(d, true) }, "Cambiar de responsable")),
  f > 0 && h("div", { class: "nota franjas" }, icono("info"), h("span", { class: "hueco" }, f === 1 ? "Falta un escritorio por crear." : `Faltan ${f} escritorios por crear.`), h("button", { class: "suave", onclick: () => crearFaltan(d, vivos > 0) }, f === 1 ? "Crear el que falta" : "Crear los que faltan")),
  atras > 0 && h("div", { class: "nota franjas" }, icono("info"), h("span", { class: "hueco" }, atras === 1 ? "Un escritorio va con una versión vieja de la plantilla." : `${atras} escritorios van con una versión vieja de la plantilla.`), h("button", { class: "suave", onclick: () => ponerAlDia(d) }, "Pasar a la nueva")),
  h("div", { class: "resumen" }, h("div", {}, h("strong", {}, "Cada persona tiene"), d.piezas.map((z) => h("div", { class: "fila" }, h("span", {}, z.nombre === z.plantilla_nombre ? z.nombre : `${z.nombre}: ${z.plantilla_nombre || "plantilla eliminada"}`), h("span", { class: "ficha" }, icono("ram"), gb(z.ram)), h("span", { class: "ficha" }, icono("cpu"), `${z.cpu} CPU`), h("span", { class: "ficha" }, icono("red"), z.red === "internet" ? "Con internet" : "Sin red"),
    menuDe("z" + z.id, [["Cambiar el equipo", () => pieza(d, z)], d.piezas.length > 1 && ["Quitar a todas las personas", () => confirmar(`Quitar «${z.nombre}»`, "Se borra para siempre este escritorio de cada persona, con sus archivos.", "Quitar", () => intentar(() => orden(d, "quitar-pieza", { pieza: z.id }))), 1]])))),
    h("div", {}, h("strong", {}, "Responsable"), h("p", {}, d.dueno_nombre || "Sin responsable", d.codocentes.length > 0 && ` con ${d.codocentes.map((c) => c.nombre).join(", ")}`), h("p", { class: "tenue" }, `Creado el ${cuando(d.creado)}. ${lista(d)}`))),
  cuadro(["Persona", ...d.piezas.map((z) => z.nombre), ""], gente.map((q) => {
    const suyos = es.filter((e) => e.dueno === q.id), oculto = suyos.length > 0 && suyos.every((e) => e.oculto);
    return [h("div", {}, h("strong", {}, q.nombre), h("div", { class: "tenue" }, q.fuera ? "Ya no está en el grupo" : q.grupo)), ...d.piezas.map((z) => celda(suyos.find((e) => e.pieza === z.id))),
      h("td", { class: "fin" }, h("div", { class: "fila" }, suyos.length > 0 && redondo("mensaje", "Enviar un mensaje a " + q.nombre, () => escribir(q.nombre, { escritorio: suyos[0].id })), h("button", { class: "suave corta", "aria-label": (oculto ? "Mostrar a " : "Ocultar a ") + q.nombre, onclick: () => oculto ? mostrar(d, q) : ocultar(d, q) }, oculto ? "Mostrar" : "Ocultar"),
        menuDe("q" + d.id + q.id, [suyos.length > 1 && suyos.some((e) => QUIETO.includes(e.estado)) && ["Iniciar los suyos", () => bloque(() => orden(d, "encender", { persona: q.id }), (n) => `Iniciando ${cuantos(n)}.`)],
          suyos.length > 1 && suyos.some((e) => VIVO.includes(e.estado)) && ["Parar los suyos", () => bloque(() => orden(d, "apagar", { persona: q.id }), (n) => `Parando ${cuantos(n)}.`)],
          ["Quitar del despliegue", () => confirmar(`Quitar a ${q.nombre}`, `${suyos.length ? `Se ${suyos.length === 1 ? "elimina su escritorio" : `eliminan sus ${suyos.length} escritorios`} de este despliegue. ${destino(suyos)}` : "No tiene ningún escritorio de este despliegue."}`, "Quitar", () => intentar(() => orden(d, "quitar", { persona: q.id }))), 1]])))];
  }))];
}
function verDespliegues() {
  const d = datos.despliegues.find((x) => x.id === location.hash.split("/")[1]);
  if (d && !d.borrando) return detalle(d);
  const l = datos.despliegues, cabeza = cinta("Despliegues", "Los mismos escritorios para toda la clase, manejados a la vez"), crear = boton("mas", "Nuevo despliegue", null, nuevo);
  if (!l.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Reparte escritorios a tu clase"), h("p", { class: "tenue" }, "Elige las plantillas y el grupo: cada persona recibe los suyos, y tú los inicias, ocultas o restauras de una vez. Si el alumnado aún no tiene cuenta, usa «Preparar una clase» en Escritorios."), crear)];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "tenue" }, cuantos(l.length, "despliegue", "despliegues")), h("span", { class: "hueco" }), crear), h("div", { class: "rejilla" }, l.map(tarjeta))];
}
ganchos.vistas.push({ id: "despliegues", titulo: "Despliegues", ver: verDespliegues, icono: "despliegues", rol: "docente", seccion: "Docencia", orden: 14 });
// Lo que el docente no deja hacer se explica, no solo se esconde.
const vetos = (e) => [e.sin_restaurar && "Tu docente no permite restaurar este escritorio.", e.sin_puntos && "Tu docente no permite guardar puntos de recuperación.",
  yo.rol === "alumno" && e.despliegue && !e.con_enlaces && e.creador !== yo.id && datos.visores?.enlaces && "Los enlaces directos de este escritorio los crea tu docente."].filter(Boolean);
ganchos.informacion.push((e) => e.despliegue ? [h("p", { class: "tenue" }, `Del despliegue «${e.despliegue_nombre}».`), ...vetos(e).map((t) => h("p", { class: "tenue veto" }, t))] : []);
ganchos.chapas.push((e) => e.oculto ? [h("span", { class: "chapa", title: "No lo ve su persona" }, "Oculto")] : []);
