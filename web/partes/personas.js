// Personas, grupos, categorías, cuotas, actividad y horas de uso.
import { ROL, ROLES, alMenos, api, avisar, boton, campo, cinta, confirmar, credenciales, csv, cuadro, cuando, datos, descargar, dialogo, formulario, ganchos, gb, h, iniciales, intentar, junta, llano, menuDe, pedir, pintar, refrescar, yo, oculto, consultar } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { cambiado, confirmarBorrado, loQuePasa, loQueSeBorra, visto } from "./efecto.js";
import { traerCentro } from "./mudanza-centro.js";
import * as Uso from "./uso.js";
import * as App from "../app.js";       // circular a propósito: solo se usa al pulsar
import { verFactura } from "./factura.js";

const NS = "http://www.w3.org/2000/svg";
const s = (etiqueta, props = {}, ...hijos) => { const e = document.createElementNS(NS, etiqueta); for (const [k, v] of Object.entries(props)) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v); e.append(...hijos); return e; };
const cuantos = (n, uno, varios) => `${n.toLocaleString("es-ES")} ${n === 1 ? uno : varios}`;
const seccion = () => location.hash.slice(1).split("/")[1] || "";
const varias = () => datos.categorias.length > 1;
const nombreCategoria = (id) => datos.categorias.find((c) => c.id === id)?.nombre || id;
const suave = (texto, onclick, mas = {}) => h("button", { type: "button", class: "suave", onclick, ...mas }, texto);

// Datos que no vienen en /api/estado. Se enseña lo último que se supo mientras llega lo nuevo.
const guardado = new Map();
function traer(ruta) {
  const c = guardado.get(ruta) || {}; guardado.set(ruta, c);
  if (!c.va && (c.viejo || !("d" in c || c.error))) {
    c.va = true; c.viejo = false;
    api(ruta).then((d) => { const igual = JSON.stringify(d) === JSON.stringify(c.d); c.d = d; c.error = null; c.va = false; if (!igual) pintar(true); })
      .catch((e) => { const igual = c.error === e.message; c.error = e.message; c.estado = e.estado; c.va = false; if (!igual) pintar(true); });
  }
  return c.d;
}
// También el estado: sus cuentas son las que ofrecen los diálogos, y no deben esperar al siguiente repaso.
const renovar = () => { for (const c of guardado.values()) c.viejo = true; pintar(true); refrescar(); };
const tras = async (f, bien) => { const d = await intentar(f, bien); renovar(); return d; };
const espera = (ruta) => h("p", { class: "cargando" }, guardado.get(ruta)?.error || "Cargando…");
async function bajar(ruta) {
  try {
    const r = await fetch("/api/" + ruta);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se ha podido descargar.");
    descargar(/filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "")?.[1] || "datos.csv", await r.blob());
  } catch (e) { avisar(e.message, true); }
}
const pestanas = (base, l) => l.length > 1 && h("nav", { class: "pestanas", "aria-label": "Apartados" }, l.map(([id, t]) => h("a", { href: "#" + base + (id ? "/" + id : ""), "aria-current": seccion() === id ? "page" : null }, t)));
const elige = (clave, etiqueta, valor, opciones, poner) => h("select", { "aria-label": etiqueta, class: "elige", "data-k": "s" + clave, onchange: (ev) => { poner(ev.target.value); pintar(true); } }, opciones.map(([v, t]) => h("option", { value: v, selected: v === valor }, t)));

// Cuentas
const LOTE = 100, elegidas = new Set(), filtro = { texto: "", categoria: "", grupo: "*", rol: "", estado: "" };
let ver = LOTE;
const limpiarFiltro = (mas = {}) => { Object.assign(filtro, { texto: "", categoria: "", grupo: "*", rol: "", estado: "" }, mas); elegidas.clear(); ver = LOTE; };
const pasa = (p) => (!filtro.categoria || p.categoria === filtro.categoria) && (filtro.grupo === "*" || p.grupo === filtro.grupo || p.secundarios.includes(filtro.grupo) && filtro.grupo !== "") && (!filtro.rol || p.rol === filtro.rol)
  && (!filtro.estado || (filtro.estado === "dentro" ? p.sesiones > 0 : filtro.estado === "nunca" ? !p.entrada : !!p.activa === (filtro.estado === "activa"))) && llano([p.nombre, p.usuario, p.grupo, ...p.secundarios].join(" ")).includes(llano(filtro.texto.trim()));
// Desde «Buscar y mandar órdenes»: la lista de cuentas con esa persona a la vista.
export function verPersona(p) { limpiarFiltro({ texto: p.usuario }); if (location.hash === "#personas") pintar(true); else location.hash = "personas"; }
const claves = (p) => confirmar("Contraseña nueva", `La contraseña actual de ${p.nombre} dejará de valer y se cerrarán sus sesiones.`, "Generar otra", async () => { const r = await tras(() => api(`personas/${p.id}/clave`, "POST")); if (r) credenciales([r]); });

function menuPersona(p) {
  if (!p.mando || p.baja) return p.id === yo.id && h("span", { class: "tenue" }, "Eres tú");
  const gestor = alMenos("gestor");
  return menuDe("p" + p.id, [gestor && ["Editar", () => editar(p)], ["Contraseña nueva", () => claves(p)],
    p.motivo_clave === "pedida" && !p.cambiar ? ["No pedirle otra contraseña", () => tras(() => api("personas/claves", "POST", { a: "personas", ids: [p.id], no: true }), "Hecho.")] : !p.cambiar && ["Pedir que la cambie", () => pedirClaves(`Pedir a ${p.nombre} que cambie la contraseña`, p.nombre, { a: "personas", ids: [p.id] })], gestor && p.rol !== "admin" && ["Cuota", () => cuota("persona", String(p.id), `Cuota de ${p.nombre}`)],
    yo.rol === "admin" && p.rol !== "admin" && p.activa && ["Ver como esta persona", () => verComo(p)], p.sesiones > 0 && ["Cerrar sus sesiones", () => tras(() => api(`personas/${p.id}/sesiones`, "POST"), "Sesiones cerradas.")],
    ...junta("persona", p), gestor && [p.activa ? "Desactivar" : "Activar", () => activar(p)], gestor && ["Eliminar", () => eliminar(p), 1]]);
}
function activar(p) {
  const f = () => tras(() => api("personas/" + p.id, "POST", { activa: !p.activa }), p.activa ? "Cuenta desactivada." : "Cuenta activada.");
  if (p.activa) confirmar(`Desactivar a ${p.nombre}`, "No podrá entrar y se cortan ahora mismo sus sesiones y pantallas. Sus escritorios se paran y se conservan con sus archivos.", "Desactivar", f); else f();
}
function verComo(p) {
  confirmar(`Ver como ${p.nombre}`, "Verás sus escritorios y sus archivos. Hazlo solo si te ha pedido ayuda. Queda anotado en la actividad y dura una hora como máximo.", "Ver como esta persona", async () => {
    try { await api(`personas/${p.id}/ver-como`, "POST"); location.hash = ""; location.reload(); } catch (e) { avisar(e.message, true); }
  });
}
const SIN_GUIAS = " También se eliminan sus borradores de guías; lo publicado se queda.";
async function eliminar(p) {
  let n, tirados, pasan; try { const x = await api(`personas/${p.id}/borrar`); n = x.escritorios; tirados = x.papelera; pasan = Object.entries(x.pasan).filter(([, l]) => l.length); } catch (e) { return avisar(e.message, true); }     // los de ahora, no los de la última consulta
  const herencia = pasan.length ? ` Pasa a ser tuyo: ${pasan.map(([k, l]) => `${k} (${l.slice(0, 5).join(", ")}${l.length > 5 ? ` y ${l.length - 5} más` : ""})`).join(", ")}.` : "";
  const ruta = `personas/${p.id}/borrar`, borra = async (r, que) => { await api(r, "POST", que); avisar("Cuenta eliminada."); renovar(); };
  if (!n) return confirmarBorrado(`Eliminar a ${p.nombre}`, ruta, {}, ["Se elimina su cuenta para siempre" + (tirados ? ", con lo que tiene en la papelera" : "") + "." + (p.rol === "alumno" ? "" : SIN_GUIAS) + herencia], "Eliminar", (r) => borra(r, {}));
  const otras = datos.personas.filter((x) => x.id !== p.id && x.activa).sort((a, b) => (b.id === yo.id) - (a.id === yo.id));
  const elegido = () => f.elements.que.value ? { destino: +f.elements.que.value } : { escritorios: true };
  const zona = h("div");
  let e, d;       // undefined: calculando; null: este portal no lo cuenta
  const mirar = async () => {
    const que = JSON.stringify(elegido()); e = undefined; zona.replaceChildren(h("p", { class: "cargando" }, "Calculando…"));
    const x = await loQueSeBorra(ruta, elegido());
    if (que !== JSON.stringify(elegido())) return;
    e = x; zona.replaceChildren(x ? loQuePasa(x) : h("p", { class: "tenue" }, herencia));
  };
  const f = formulario([["que", "Sus escritorios", { opciones: [["", "Borrarlos para siempre, con sus archivos"], ...otras.map((x) => [String(x.id), `Pasarlos a ${x.nombre}${x.id === yo.id ? " (tú)" : ""}`])] }]],
    "Eliminar", async () => {
      if (e === undefined) throw new Error("Espera a que termine de calcularse.");
      try { await borra(visto(ruta, e), elegido()); d.close(); } catch (x) { if (cambiado(x)) await mirar(); throw x; }
    }, cerrarCon(() => d));
  f.querySelector("[role=alert]").before(zona); f.addEventListener("change", mirar);
  d = dialogo(`Eliminar a ${p.nombre}`, h("p", { class: "tenue" }, `Tiene ${cuantos(n, "escritorio", "escritorios")}. Elige qué hacer.${p.rol === "alumno" ? "" : SIN_GUIAS}`), f); mirar();
}
const tipos = () => [["alumno", "Alumnado: usa sus escritorios"], ["docente", "Docente: lleva sus grupos"], ["gestor", "Gestión: lleva su categoría"], ["admin", "Administración: lo gestiona todo"]].filter(([r]) => yo.rol === "admin" || ROLES.indexOf(r) < ROLES.indexOf(yo.rol));
const sugerencias = (grupos) => h("datalist", { id: "lista-grupos" }, [...new Set(grupos.map((g) => g.nombre))].map((g) => h("option", { value: g })));
// Casillas de grupos: devuelve el apartado y una función con lo marcado.
function casillas(titulo, ayuda, nombres, marcadas) {
  const l = [...new Set([...nombres, ...marcadas])].map((n) => [n, h("input", { type: "checkbox", checked: marcadas.includes(n) })]);
  return [h("fieldset", {}, h("legend", {}, titulo), h("p", { class: "tenue" }, l.length ? ayuda : "Aún no hay grupos."), h("div", { class: "casillas" }, l.map(([n, i]) => h("label", { class: "casilla" }, i, n)))), () => l.filter(([, i]) => i.checked).map(([n]) => n)];
}
const cerrarCon = (d) => suave("Cancelar", () => d().close());
async function editar(p) {
  const grupos = await api("grupos").catch(() => []), suyos = grupos.filter((g) => g.categoria === p.categoria).map((g) => g.nombre); let d;
  const [zonaSec, sec] = casillas("Otros grupos", "Verá también lo que se comparta con ellos.", suyos.filter((g) => g !== p.grupo), p.secundarios), [zonaDoc, doc] = casillas("Grupos que lleva", "Verá las pantallas y llevará los escritorios de su alumnado.", suyos, p.docencia);
  const f = formulario([["nombre", "Nombre", { value: p.nombre, maxlength: 60 }], ["rol", "Tipo de cuenta", { opciones: tipos(), value: p.rol }],
    ...(yo.rol === "admin" && varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: p.categoria }]] : []), ["grupo", "Grupo", { value: p.grupo, maxlength: 30, required: false, list: "lista-grupos", autocomplete: "off" }]],
  "Guardar", async (v) => {
    const otra = v.categoria && v.categoria !== p.categoria;
    await api("personas/" + p.id, "POST", { ...v, ...(otra ? {} : { secundarios: sec(), ...(v.rol === "docente" ? { docencia: doc() } : {}) }) });
    d.close(); avisar("Cambios guardados."); renovar();
  }, cerrarCon(() => d));
  const nota = h("p", { class: "nota", hidden: true }, "Al cambiar de categoría deja sus grupos y lo que se le había compartido. Sus escritorios van con ella.");
  const ajustar = () => { const otra = f.elements.categoria && f.elements.categoria.value !== p.categoria; zonaDoc.hidden = otra || f.elements.rol.value !== "docente"; zonaSec.hidden = otra; nota.hidden = !otra; if (otra && f.elements.grupo.value === p.grupo) f.elements.grupo.value = ""; };
  f.querySelector("[role=alert]").before(zonaSec, zonaDoc, nota, sugerencias(grupos)); f.addEventListener("change", ajustar); ajustar();
  d = dialogo(`Editar a ${p.nombre}`, h("p", { class: "tenue" }, "Usuario: ", h("code", {}, p.usuario)), f);
}
async function nueva() {
  const grupos = await consultar(() => api("grupos").catch(() => [])); if (!grupos) return;
    let d;
  const f = formulario([["nombre", "Nombre", { maxlength: 60 }], ["usuario", "Usuario", { maxlength: 32, autocapitalize: "none", autocomplete: "off", ayuda: "Letras sin tilde, números, punto o guion." }], ["grupo", "Grupo", { maxlength: 30, required: false, list: "lista-grupos", autocomplete: "off" }],
    ["rol", "Tipo de cuenta", { opciones: tipos() }], ...(varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: yo.categoria }]] : [])],
  "Crear cuenta", async (v) => { const p = await api("personas", "POST", v); d.close(); renovar(); credenciales([p]); }, cerrarCon(() => d));
  f.append(sugerencias(grupos)); d = dialogo("Nueva cuenta", f);
}

// En bloque
async function enBloque(accion, valor, bien, ruta = "personas/bloque") {
  const r = await tras(() => api(ruta, "POST", { ids: [...elegidas], accion, valor }));
  if (!r) return;
  if (accion === "borrar") elegidas.clear();
  avisar(`${bien}: ${cuantos(r.hechos, "cuenta", "cuentas")}.`);
  if (r.fallos.length) avisar("No se ha podido con: " + r.fallos.slice(0, 5).map((f) => `${f.nombre} (${f.error})`).join(" ") + (r.fallos.length > 5 ? ` y ${r.fallos.length - 5} más.` : ""), true);
  if (r.claves.length) credenciales(r.claves);
  pintar(true);
}
async function borrarElegidas() {
  const n = elegidas.size, orden = "personas/bloque", e = await loQueSeBorra(orden, { ids: [...elegidas], accion: "borrar" });
  escribir("Eliminar cuentas", e ? "No tiene vuelta atrás. Sus borradores de guías se eliminan." : `Se borran para siempre ${cuantos(n, "cuenta", "cuentas")} con todos sus escritorios y archivos. Sus plantillas, despliegues, medios, redes de grupo y prácticas pasan a ser tuyos. Sus borradores de guías se eliminan.`,
    String(n), "Escribe el número de cuentas para confirmar", "Eliminar", () => enBloque("borrar", null, "Eliminándose", visto(orden, e)), ...(e ? [loQuePasa(e)] : []));
}
function barraBloque() {
  const n = elegidas.size, gestor = alMenos("gestor");
  const grupo = async (titulo, texto, accion, bien) => {
    const grupos = await consultar(() => api("grupos").catch(() => [])); if (!grupos) return;
    let d;
    const f = formulario([["grupo", "Grupo", { maxlength: 30, required: accion !== "grupo", list: "lista-grupos", autocomplete: "off" }]], "Aplicar", async (v) => { d.close(); await enBloque(accion, v.grupo, bien); }, cerrarCon(() => d));
    f.append(sugerencias(grupos)); d = dialogo(titulo, h("p", { class: "tenue" }, texto), f);
  };
  return h("div", { class: "bloque", role: "region", "aria-label": "Acciones en bloque" }, h("strong", {}, cuantos(n, "cuenta elegida", "cuentas elegidas")), h("span", { class: "hueco" }),
    suave("Contraseñas nuevas", () => confirmar("Contraseñas nuevas", `Se cambian las de ${cuantos(n, "cuenta", "cuentas")} y se cierran sus sesiones. Podrás descargarlas o imprimirlas.`, "Generar", () => enBloque("claves", null, "Contraseñas renovadas"))),
    gestor && suave("Cambiar de grupo", () => grupo("Cambiar de grupo", "Vacío para dejarlas sin grupo.", "grupo", "Grupo cambiado")),
    menuDe("bloque", [["Pedir que cambien la contraseña", () => pedirClaves("Pedir que cambien la contraseña", "Cada persona", { a: "personas", ids: [...elegidas] })], ["Cerrar sus sesiones", () => enBloque("sesiones", null, "Sesiones cerradas")], ...(gestor ? [["Activar", () => enBloque("activar", null, "Activadas")],
      ["Desactivar", () => confirmar("Desactivar cuentas", `${cuantos(n, "persona no podrá", "personas no podrán")} entrar y se cortan sus sesiones. Sus escritorios se paran y se conservan.`, "Desactivar", () => enBloque("desactivar", null, "Desactivadas"))],
      ["Añadir otro grupo", () => grupo("Añadir otro grupo", "Además del suyo: verán lo que se comparta con él.", "anadir", "Grupo añadido")], ["Quitar otro grupo", () => grupo("Quitar otro grupo", "Solo se quita como grupo adicional.", "quitar", "Grupo quitado")],
      ["Eliminar", borrarElegidas, 1]] : [])]),
    h("button", { class: "limpio", onclick: () => { elegidas.clear(); pintar(true); } }, "Quitar selección"));
}
// Confirmación escribiendo un texto: para lo que no tiene vuelta atrás.
function escribir(titulo, texto, esperado, etiqueta, accion, hacer, ...mas) {
  let d; const f = formulario([["confirma", etiqueta, { autocomplete: "off", sinBorrador: true }]], accion, async (v) => { if (v.confirma.trim() !== esperado) throw new Error("No coincide."); await hacer(v); d.close(); }, cerrarCon(() => d));
  f.querySelector("button[type=submit]").classList.add("fuerte"); f.prepend(...mas); d = dialogo(titulo, h("p", {}, texto), f);
}

function verCuentas() {
  const todas = traer("personas"), gestor = alMenos("gestor");
  if (!todas) return espera("personas");
  for (const i of [...elegidas]) if (!todas.some((p) => p.id === i && p.mando && !p.baja)) elegidas.delete(i);
  const l = todas.filter(pasa), posibles = l.filter((p) => p.mando && !p.baja), marcadas = posibles.filter((p) => elegidas.has(p.id)).length, escritorios = new Map();
  for (const e of datos.escritorios) escritorios.set(e.dueno, (escritorios.get(e.dueno) || 0) + 1);
  const grupos = [...new Set(todas.filter((p) => !filtro.categoria || p.categoria === filtro.categoria).flatMap((p) => [p.grupo, ...p.secundarios]))].filter(Boolean).sort((a, b) => a.localeCompare(b, "es", { numeric: true }));
  const cambia = (k) => (v) => { filtro[k] = v; ver = LOTE; if (k === "categoria") filtro.grupo = "*"; };
  const todasCaja = h("input", { type: "checkbox", "aria-label": "Elegir todas", "data-k": "todas", checked: marcadas > 0 && marcadas === posibles.length, onchange: (ev) => { for (const p of posibles) ev.target.checked ? elegidas.add(p.id) : elegidas.delete(p.id); pintar(true); } });
  todasCaja.indeterminate = marcadas > 0 && marcadas < posibles.length;
  const q = new URLSearchParams(); if (filtro.categoria) q.set("categoria", filtro.categoria); if (filtro.grupo !== "*") q.set("grupo", filtro.grupo); if (filtro.rol) q.set("rol", filtro.rol);
  return [h("div", { class: "util" },
    h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": "Buscar personas", placeholder: "Buscar", "data-k": "busca", value: filtro.texto, oninput: (ev) => { cambia("texto")(ev.target.value); pintar(true); } }), !filtro.texto && h("kbd", { "aria-hidden": "true" }, "/")),
    varias() && elige("cat", "Categoría", filtro.categoria, [["", "Todas las categorías"], ...datos.categorias.map((c) => [c.id, c.nombre])], cambia("categoria")),
    grupos.length > 0 && elige("gru", "Grupo", filtro.grupo, [["*", "Todos los grupos"], ...grupos.map((g) => [g, g]), ["", "Sin grupo"]], cambia("grupo")),
    gestor && elige("rol", "Tipo de cuenta", filtro.rol, [["", "Todos los tipos"], ...ROLES.map((r) => [r, ROL[r]])], cambia("rol")),
    elige("est", "Estado", filtro.estado, [["", "Cualquier estado"], ["activa", "Activas"], ["desactivada", "Desactivadas"], ["dentro", "Dentro ahora"], ["nunca", "Nunca han entrado"]], cambia("estado")),
    h("span", { class: "hueco" }), App.clase && boton("clase", "Preparar una clase", "suave", () => App.clase()),
    gestor && h("details", { class: "menu", "data-k": "csv" }, h("summary", { class: "boton suave" }, icono("carga"), "CSV", icono("baja")), h("div", {}, [["Crear cuentas desde un CSV", altaCsv], ["Actualizar cuentas con un CSV", cambioCsv], ["Exportar las que se ven aquí", () => bajar("personas/csv?" + q)]].map(([t, f]) => h("button", { onclick: (ev) => { ev.currentTarget.closest("details").open = false; f(); } }, t)))),
    alMenos("admin") && suave("Traer un centro", traerCentro),
    gestor && boton("mas", "Nueva cuenta", null, nueva)),
  elegidas.size > 0 && barraBloque(),
  l.length ? h("div", { class: "tabla personas" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "marca-fila" }, todasCaja), ["Nombre", "Grupo", "Tipo", "Escritorios", "Último acceso", ""].map((t) => h("th", {}, t || oculto("Más opciones"))))),
    h("tbody", {}, l.slice(0, ver).map((p) => h("tr", { class: p.activa ? null : "apagada", "data-id": p.id },
      h("td", { class: "marca-fila" }, p.mando && !p.baja && h("input", { type: "checkbox", "aria-label": `Elegir a ${p.nombre}`, "data-k": "e" + p.id, checked: elegidas.has(p.id), onchange: (ev) => { ev.target.checked ? elegidas.add(p.id) : elegidas.delete(p.id); pintar(true); } })),
      h("td", {}, h("div", { class: "fila" }, h("span", { class: "avatar" + (p.sesiones ? " dentro" : ""), title: p.sesiones ? "Tiene la sesión abierta" : null }, iniciales(p.nombre)), h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, p.usuario)))),
      h("td", {}, p.grupo || (p.rol === "docente" && p.docencia.length ? h("span", { class: "tenue" }, "Lleva " + p.docencia.join(", ")) : "–"), p.secundarios.length > 0 && h("div", { class: "tenue" }, "y " + p.secundarios.join(", ")), varias() && h("div", { class: "tenue" }, nombreCategoria(p.categoria))),
      h("td", {}, ROL[p.rol], p.baja ? h("div", {}, h("span", { class: "chapa " + (p.baja_aviso ? "error" : "paso") }, p.baja_aviso ? "No se puede eliminar" : "Eliminando"), p.baja_aviso && h("div", { class: "tenue" }, p.baja_aviso)) : !p.activa && h("div", {}, h("span", { class: "chapa" }, "Desactivada")), !p.baja && (!!p.cambiar || p.motivo_clave) && h("div", { class: "tenue" }, p.motivo_clave ? "Elegirá contraseña al entrar" : "Clave temporal")),
      h("td", {}, escritorios.get(p.id) || h("span", { class: "tenue" }, "0")), h("td", { class: "tenue" }, cuando(p.entrada)), h("td", { class: "fin" }, menuPersona(p)))))),
  h("div", { class: "tenue cuenta entre" }, l.length === todas.length ? cuantos(l.length, "cuenta", "cuentas") : `${l.length} de ${cuantos(todas.length, "cuenta", "cuentas")}`, l.length > ver && suave("Ver más", () => { ver += LOTE; pintar(true); })))
    : h("div", { class: "caja vacio" }, h("h2", {}, "Nada coincide"), h("p", { class: "tenue" }, "Prueba con otro nombre o quita los filtros."), suave("Quitar filtros", () => { limpiarFiltro(); pintar(true); }))];
}

// CSV
const leerArchivo = async (a) => {
  if (a.size > 200000) throw new Error("El archivo es demasiado grande.");
  const b = await a.arrayBuffer();
  const [x, y] = new Uint8Array(b); if (x === 255 && y === 254 || x === 254 && y === 255) return new TextDecoder(x === 255 ? "utf-16le" : "utf-16be").decode(b);     // «Texto Unicode» de Excel
  try { return new TextDecoder("utf-8", { fatal: true }).decode(b); } catch { return new TextDecoder("windows-1252").decode(b); }     // Excel guarda así muchos CSV
};
function dialogoCsv({ titulo, texto, ejemplo, nombre, extra = [], ruta, tabla, boton: t, hacer }) {
  const zona = h("textarea", { "data-secreto": true, rows: 6, "aria-label": "Contenido del CSV", placeholder: ejemplo[0].join(";"), spellcheck: "false" }), error = h("p", { class: "nota mal", role: "alert", hidden: true }), cuerpo = h("div");
  const mal = (e) => { error.textContent = e ? e.message : ""; error.hidden = !e; };
  const archivo = h("input", { type: "file", accept: ".csv,.txt,text/csv", "aria-label": "Archivo CSV", onchange: async () => { mal(); try { if (archivo.files[0]) zona.value = await leerArchivo(archivo.files[0]); } catch (e) { mal(e); } } });
  const d = dialogo(titulo, cuerpo, error); d.classList.add("ancho");
  const primero = () => cuerpo.replaceChildren(h("p", { class: "tenue" }, texto), h("p", {}, h("button", { class: "enlace", type: "button", onclick: () => descargar(nombre, csv(ejemplo)) }, "Descargar un ejemplo")), archivo, h("p", { class: "tenue" }, "O pega aquí las filas, con la primera línea de títulos:"), zona, ...extra,
    h("div", { class: "fila pie" }, suave("Cancelar", () => d.close()), h("button", { onclick: async (ev) => { mal(); ev.target.disabled = true; try { segundo(await api(ruta, "POST", pide())); } catch (e) { mal(e); } ev.target.disabled = false; } }, "Revisar")));
  const pide = () => ({ texto: zona.value, ...Object.fromEntries(extra.flatMap((x) => [...x.querySelectorAll("select")].map((y) => [y.name, y.value]))) });
  const segundo = ({ filas, ignoradas }) => {
    const [resumen, buenas, nodo] = tabla(filas);
    const b = h("button", { disabled: !buenas, onclick: async () => { mal(); b.disabled = true; b.textContent = "Un momento…"; try { await hacer(pide(), (l) => l.filter((f) => !filas.some((x) => x.error && x.linea === f.linea))); d.close(); renovar(); } catch (e) { mal(e); b.disabled = false; b.textContent = t(buenas); } } }, t(buenas));
    cuerpo.replaceChildren(h("p", {}, resumen), ...(ignoradas.length ? [h("p", { class: "nota" }, `No se usa ${ignoradas.length > 1 ? "lo de las columnas" : "lo de la columna"} ${ignoradas.map((x) => `«${x}»`).join(", ")}: revisa cómo se llama.`)] : []), h("div", { class: "previa" }, nodo), h("div", { class: "fila pie" }, suave("Volver", () => { mal(); primero(); }), b));
  };
  primero();
}
const fallos = (l) => { if (l.length) avisar(`${cuantos(l.length, "fila sin hacer", "filas sin hacer")}: ` + l.slice(0, 4).map((f) => `línea ${f.linea}: ${f.error}`).join(" "), true); };
const estadoFila = (f, bien) => f.error ? [h("span", { class: "chapa error" }, "Error"), h("div", { class: "tenue" }, f.error)] : bien;
function altaCsv() {
  dialogoCsv({ titulo: "Crear cuentas desde un CSV", texto: "Hasta 200 personas. Solo es obligatorio el nombre: el usuario se inventa si falta y el tipo es alumno si no se dice. Verás el resultado antes de crear nada.",
    ejemplo: [["nombre", "usuario", "grupo", "rol", "secundarios"], ["Ana Gil", "", "SMX 1A", "alumno", ""], ["Pep Mas", "pep.mas", "", "docente", ""], ["Eva Paz", "eva.paz", "SMX 1A", "alumno", "Robótica|Taller"]], nombre: "ejemplo-altas.csv", ruta: "personas/csv",
    extra: varias() ? [campo(["categoria", "Categoría, si el archivo no la dice", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: yo.categoria }])] : [],
    tabla: (l) => {
      const n = l.filter((f) => !f.error && !f.ya).length, ya = l.filter((f) => !f.error && f.ya).length, e = l.filter((f) => f.error).length;
      return [[h("strong", {}, `${cuantos(n, "cuenta nueva", "cuentas nuevas")}. `), ya > 0 && `${cuantos(ya, "ya existe y se deja", "ya existen y se dejan")} como está. `, e > 0 && `${cuantos(e, "fila con errores no se creará", "filas con errores no se crearán")}.`], n,
        cuadro(["Línea", "Nombre", "Usuario", "Grupo", "Tipo", "Resultado"], l.map((f) => [f.linea, f.nombre || "–", f.usuario ? h("code", {}, f.usuario) : "–", [f.grupo || "–", f.secundarios.length > 0 && h("div", { class: "tenue" }, "y " + f.secundarios.join(", "))], ROL[f.rol] || "–", estadoFila(f, f.ya ? [h("span", { class: "chapa" }, "Ya existe"), f.de && h("div", { class: "tenue" }, `Es de ${f.de}. Si es otra persona, cambia el usuario.`)] : h("span", { class: "chapa listo" }, "Se creará"))]))];
    }, boton: (n) => `Crear ${cuantos(n, "cuenta", "cuentas")}`, hacer: async (d, nuevos) => { const r = await api("personas/csv", "POST", { ...d, crear: true }); fallos(nuevos(r.fallos)); if (r.creadas.length) credenciales(r.creadas); } });
}
const CAMPO = { nombre: "Nombre", grupo: "Grupo", rol: "Tipo", activa: "Activa", secundarios: "Otros grupos" };
const valor = (k, v) => k === "activa" ? (v ? "sí" : "no") : k === "rol" ? ROL[v] : (Array.isArray(v) ? v.join(", ") : v) || "nada";
function cambioCsv() {
  dialogoCsv({ titulo: "Actualizar cuentas con un CSV", texto: "Exporta las cuentas, cambia lo que quieras y vuelve a cargarlas. Se busca por «usuario». Una celda vacía deja el dato como estaba.",
    ejemplo: [["usuario", "nombre", "grupo", "rol", "activa", "secundarios"], ["ana.gil", "", "SMX 2A", "", "", ""], ["pep.mas", "", "", "", "no", ""]], nombre: "ejemplo-cambios.csv", ruta: "personas/csv/cambios",
    tabla: (l) => {
      const n = l.filter((f) => !f.error && f.cambios.length).length, e = l.filter((f) => f.error).length;
      return [[h("strong", {}, `${cuantos(n, "cuenta cambia", "cuentas cambian")}. `), e > 0 && `${cuantos(e, "fila con errores se deja", "filas con errores se dejan")} sin tocar.`], n,
        cuadro(["Línea", "Usuario", "Nombre", "Cambios"], l.map((f) => [f.linea, h("code", {}, f.usuario), f.nombre, estadoFila(f, f.cambios.length ? f.cambios.map(([k, a, b]) => h("div", {}, `${CAMPO[k]}: `, h("span", { class: "tenue" }, valor(k, a)), " → ", h("strong", {}, valor(k, b)))) : h("span", { class: "tenue" }, "Sin cambios"))]))];
    }, boton: (n) => `Actualizar ${cuantos(n, "cuenta", "cuentas")}`, hacer: async (d, nuevos) => { const r = await api("personas/csv/cambios", "POST", { ...d, aplicar: true }); avisar(`${cuantos(r.hechos, "cuenta actualizada", "cuentas actualizadas")}.`); fallos(nuevos(r.fallos)); } });
}

// Cuotas
const CUOTAS = [["escritorios", "Escritorios que puede crear", "Escritorios"], ["temporales", "De usar y tirar, contados aparte", "De usar y tirar"], ["marcha", "En marcha a la vez", "En marcha a la vez"], ["cpu", "Procesadores en marcha", "Procesadores en marcha"], ["ram", "Memoria en marcha (GB)", "Memoria en marcha (GB)"], ["plantillas", "Plantillas", "Plantillas"], ["medios", "Medios", "Medios"], ["despliegues", "Despliegues", "Despliegues"], ["en_despliegue", "Escritorios en cada despliegue"], ["gente_despliegue", "Personas en cada despliegue"], ["disco", "Disco ampliado o añadido (GB)", "Disco ampliado o añadido (GB)"], ["personas", null, "Cuentas"]];
const aPantalla = (k, v) => v == null ? "" : String(k === "ram" ? v / 1024 : v), enTexto = (k, v) => v == null ? "sin límite" : k === "ram" ? gb(v) : v.toLocaleString("es-ES") + (k === "disco" ? " GB" : "");
const DE = { persona: "propia", grupo: "del grupo", categoria: "de la categoría", rol: "del tipo" };
async function cuota(ambito, clave, titulo) {
  let r; try { r = await api(`cuotas?ambito=${ambito}&clave=${encodeURIComponent(clave)}`); } catch (e) { return avisar(e.message, true); }
  const hereda = ambito !== "rol", conjunto = "limite" in r;
  const parte = (cual, datosDe, libre) => CUOTAS.filter(([, a, b]) => cual === "limite" ? b : a).map(([k, a, b]) => {
    const [hv, ho] = r.heredada[k] || [null, ""], limpio = datosDe[k] === null && libre;
    const i = h("input", { type: "number", min: 0, step: k === "ram" ? 0.5 : 1, value: aPantalla(k, datosDe[k]), disabled: limpio, "aria-label": cual === "limite" ? b : a, placeholder: libre ? (ho ? `${enTexto(k, hv)} (${DE[ho]})` : "La de categoría o tipo") : "Sin límite" });
    if (k === "temporales" && !ho) i.placeholder = "Con los demás";
    if (libre && ambito === "categoria" && k !== "temporales") i.placeholder = "La del tipo de cuenta";
    const c = libre && h("input", { type: "checkbox", checked: limpio, "aria-label": `${a}: sin límite`, onchange: () => { i.disabled = c.checked; if (c.checked) i.value = ""; } });
    return { k, nodo: h("tr", {}, h("td", {}, cual === "limite" ? b : a), h("td", {}, i), libre && h("td", {}, h("label", { class: "casilla" }, c, "Sin límite")), "uso" in r && (cual === "limite" || !conjunto) && h("td", { class: "tenue" }, r.uso[k] == null ? "" : enTexto(k, r.uso[k]))),
      lee: () => { if (c && c.checked) return null; if (i.value === "") return undefined; const n = Math.round(+i.value * (k === "ram" ? 1024 : 1)); if (!(n >= 0)) throw new Error("Revisa los números."); return n; } };
  });
  const tabla = (filas, cabeza) => h("div", { class: "tabla cuotas" }, h("table", {}, h("thead", {}, h("tr", {}, cabeza.map((t, i) => h("th", {}, t || oculto(i ? "De dónde sale" : "Qué"))))), h("tbody", {}, filas.map((f) => f.nodo))));
  const una = parte("cuota", r.cuota, hereda), todas = conjunto && parte("limite", r.limite, false); let d;
  const lee = (l) => { const x = {}; for (const f of l) { const v = f.lee(); if (v !== undefined) x[f.k] = v; } return x; };
  const f = formulario([], "Guardar", async () => { await api("cuotas", "POST", { ambito, clave, cuota: lee(una), ...(todas ? { limite: lee(todas) } : {}) }); d.close(); avisar("Cuota guardada."); renovar(); }, cerrarCon(() => d));
  f.prepend(...[conjunto && h("h3", {}, "Cada persona"), h("p", { class: "tenue" }, { persona: "Lo que dejes vacío lo toma de su grupo, su categoría o su tipo de cuenta.", grupo: "Para quien no tenga una cuota propia.", categoria: "Para quien no tenga una cuota propia ni de su grupo.", rol: "Lo que dejes vacío no tiene límite. Se aplica si no hay otra cuota más concreta." }[ambito] + " Los escritorios que da el docente no gastan la cuota de crear, pero sí la de tener en marcha."),
    tabla(una, ["", "Máximo", ...(hereda ? [""] : []), ...(!conjunto && "uso" in r ? ["Ahora"] : [])]), ...(todas ? [h("h3", {}, "Entre todas las personas"), h("p", { class: "tenue" }, "Lo que suman juntas. Vacío: sin límite."), tabla(todas, ["", "Máximo", "Ahora"])] : [])].filter(Boolean));
  d = dialogo(titulo, f); d.classList.add("ancho");
}
ganchos.cuenta.push(() => {
  const zona = h("section", { class: "mi-cuota" }, h("p", { class: "tenue" }, "Cargando…"));
  api("cuota").then((r) => {
    const l = CUOTAS.filter(([k, a, b]) => a && b && (k !== "temporales" || r.aparte) && (r.cuota[k] == null ? r.uso[k] > 0 && ["escritorios", "marcha", "ram"].includes(k) : r.cuota[k] > 0 || r.uso[k] > 0));
    zona.replaceChildren(h("h3", {}, "Lo que usas"), ...l.map(([k, , t]) => h("div", { class: "medida-propia" }, h("div", { class: "entre" }, h("span", {}, t.replace(" (GB)", "")), h("strong", {}, r.cuota[k] == null ? enTexto(k, r.uso[k]) : `${enTexto(k, r.uso[k])} de ${enTexto(k, r.cuota[k])}`)), r.cuota[k] != null && h("progress", { max: Math.max(1, r.cuota[k]), value: Math.min(r.uso[k], Math.max(1, r.cuota[k])), class: r.uso[k] >= r.cuota[k] ? "lleno" : null, "aria-label": t }))),
      ...(l.length ? [] : [h("p", { class: "tenue" }, "Nada por ahora.")]), ...(r.secundarios.length ? [h("p", { class: "tenue" }, "También estás en: " + r.secundarios.join(", "))] : []),
      h("p", { class: "tenue" }, `El centro guarda tus entradas ${r.conservar.entradas} días, y las horas de uso de tus escritorios, ${r.conservar.uso}.`),
      boton("reloj", "Mi factura de mentira", "suave", () => verFactura()));
  }).catch((e) => zona.replaceChildren(h("p", { class: "tenue" }, e.message)));
  return zona;
});

// Grupos
const cuerpoGrupo = (g, mas = {}) => ({ categoria: g.categoria, nombre: g.nombre, ...mas });
async function docentesDe(g) {
  const l = datos.personas.filter((p) => p.rol === "docente" && p.categoria === g.categoria).map((p) => [p, h("input", { type: "checkbox", checked: g.docentes.some((x) => x.id === p.id) })]); let d;
  const f = formulario([], "Guardar", async () => { await api("grupos/docentes", "POST", cuerpoGrupo(g, { personas: l.filter(([, i]) => i.checked).map(([p]) => p.id) })); d.close(); avisar("Docentes asignados."); renovar(); }, cerrarCon(() => d));
  f.prepend(h("div", { class: "comparte" }, l.length ? l.map(([p, i]) => h("label", { class: "casilla" }, i, `${p.nombre} (${p.usuario})`)) : h("p", { class: "tenue" }, "Aún no hay cuentas de docente en esta categoría.")));
  d = dialogo(`Docentes de ${g.nombre}`, h("p", { class: "tenue" }, "Verán las pantallas del grupo y podrán llevar los escritorios y las contraseñas de su alumnado."), f);
}
function menuGrupo(g, todos) {
  const otros = todos.filter((x) => x.categoria === g.categoria && x.nombre !== g.nombre), casilla = h("input", { type: "checkbox", checked: true });
  const van = `${cuantos(g.alumnado, "cuenta de alumnado", "cuentas de alumnado")} con ${g.alumnado === 1 ? "sus" : "todos sus"} escritorios y archivos`;
  return menuDe("g" + g.categoria + g.nombre, [["Ver sus cuentas", () => { limpiarFiltro({ grupo: g.nombre, categoria: varias() ? g.categoria : "" }); location.hash = "personas"; }],
    ["Editar", () => pedir("Editar grupo", null, [["nuevo", "Nombre", { value: g.nombre, maxlength: 30 }], ["detalle", "Descripción", { value: g.detalle, maxlength: 255, required: false }]], "Guardar", async (d) => { await api("grupos/editar", "POST", cuerpoGrupo(g, d)); renovar(); })],
    ["Docentes", () => docentesDe(g)], ["Pedir que cambien la contraseña", () => pedirClaves(`Contraseñas de ${g.nombre}`, "Cada persona del grupo", cuerpoGrupo(g, { a: "grupo" }))], ["Cuota y límites", () => cuota("grupo", `${g.categoria}/${g.nombre}`, `Cuota de ${g.nombre}`)],
    g.alumnado > 0 && otros.length > 0 && ["Mover al alumnado", () => pedir(`Mover al alumnado de ${g.nombre}`, `${cuantos(g.alumnado, "persona cambia", "personas cambian")} de grupo con sus escritorios.`, [["destino", "Al grupo", { opciones: otros.map((x) => [x.nombre, x.nombre]) }]], "Mover", async (d) => { await api("grupos/mover", "POST", cuerpoGrupo(g, d)); renovar(); })],
    g.alumnado > 0 && ["Vaciar", () => borrarGrupo(g, "vaciar", van), 1],
    ["Eliminar", () => g.alumnado ? borrarGrupo(g, "borrar", van)
      : confirmarBorrado(`Eliminar ${g.nombre}`, "grupos/borrar", cuerpoGrupo(g), ["El grupo desaparece. No se borra ninguna cuenta.", "No se borra ninguna cuenta."], "Eliminar", async (r) => { await api(r, "POST", cuerpoGrupo(g)); avisar("Grupo eliminado."); renovar(); }), 1]]);
}
// Vaciar o eliminar un grupo con alumnado: se cuenta lo que se va y se escribe su nombre.
async function borrarGrupo(g, accion, van) {
  const orden = "grupos/" + accion, casilla = accion === "borrar" && h("input", { type: "checkbox", checked: true }), zona = h("div");
  const elegido = () => cuerpoGrupo(g, casilla ? { cuentas: casilla.checked } : {});
  let e;       // undefined: calculando; null: este portal no lo cuenta
  const mirar = async () => {
    const que = JSON.stringify(elegido()); e = undefined; zona.replaceChildren(h("p", { class: "cargando" }, "Calculando…"));
    const x = await loQueSeBorra(orden, elegido());
    if (que === JSON.stringify(elegido())) { e = x; zona.replaceChildren(x ? loQuePasa(x) : ""); }
  };
  if (casilla) casilla.addEventListener("change", mirar);
  const texto = casilla ? "El grupo desaparece y sus docentes dejan de llevarlo." : `Se borran para siempre ${van}. El grupo y sus docentes se quedan.`;
  const hacer = async () => {
    if (e === undefined) throw new Error("Espera a que termine de calcularse.");
    try { await api(visto(orden, e), "POST", { ...elegido(), confirma: g.nombre }); renovar(); } catch (x) { if (cambiado(x)) await mirar(); throw x; }
  };
  escribir(`${casilla ? "Eliminar" : "Vaciar"} ${g.nombre}`, texto, g.nombre, `Escribe «${g.nombre}» para confirmar`, casilla ? "Eliminar" : "Vaciar", hacer,
    ...(casilla ? [h("label", { class: "casilla" }, casilla, `Borrar también ${van}`), zona] : [zona]));
  mirar();
}
function verGrupos() {
  const l = traer("grupos");
  if (!l) return espera("grupos");
  const nuevo = () => pedir("Nuevo grupo", null, [["nombre", "Nombre", { maxlength: 30, placeholder: "Por ejemplo, SMX 1A" }], ["detalle", "Descripción", { maxlength: 255, required: false }], ...(varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: yo.categoria }]] : [])], "Crear grupo", async (d) => { await api("grupos", "POST", d); renovar(); });
  if (!l.length) return h("div", { class: "caja vacio" }, h("h2", {}, "Aún no hay grupos"), h("p", { class: "tenue" }, "Un grupo reúne a una clase: sus docentes, su cuota y lo que se comparte con ella."), boton("mas", "Nuevo grupo", null, nuevo));
  return [h("div", { class: "util" }, h("p", { class: "tenue" }, cuantos(l.length, "grupo", "grupos")), h("span", { class: "hueco" }), boton("mas", "Nuevo grupo", null, nuevo)),
    cuadro(["Grupo", ...(varias() ? ["Categoría"] : []), "Alumnado", "Escritorios", "Docentes", ""], l.map((g) => [[h("strong", {}, g.nombre), g.detalle && h("div", { class: "tenue" }, g.detalle), g.repetido.length > 0 && h("div", {}, h("span", { class: "chapa paso", title: "Solo cambian en cómo están escritos. Para juntarlos, mueve el alumnado de uno a otro y elimina el que sobre." }, `Se repite como «${g.repetido.join("», «")}»`))], ...(varias() ? [g.categoria_nombre] : []),
      [String(g.alumnado), g.secundarios > 0 && h("span", { class: "tenue" }, ` y ${g.secundarios} de otros grupos`)], String(g.escritorios), g.docentes.length ? g.docentes.map((d) => d.nombre).join(", ") : h("button", { class: "enlace", onclick: () => docentesDe(g) }, "Asignar"), h("td", { class: "fin" }, menuGrupo(g, l))]))];
}

// Categorías
const CLASES = [["minuscula", "Minúsculas"], ["mayuscula", "Mayúsculas"], ["numero", "Números"], ["simbolo", "Símbolos"]];
async function normas(c, rol = "") {
  const ruta = `categorias/${c.id}/politica${rol && "/" + rol}`;
  const x = await consultar(() => api(ruta)); if (!x) return;
  const n = (k, t, mas) => [k, t, { type: "number", min: 0, max: 10, value: x[k], ...mas }];
  pedir(`Contraseñas de ${c.nombre}`, "Se piden al elegir una contraseña nueva. Las que ya existen siguen valiendo.", [["para", "Para", { opciones: [["", "Todas las cuentas de la categoría"], ...ROLES.filter((r) => ROLES.indexOf(r) <= ROLES.indexOf(yo.rol)).map((r) => [r, `Solo ${ROL[r].toLowerCase()}`])], value: rol }],
    ...(rol ? [["propia", "Con normas distintas de las de la categoría", { type: "checkbox", checked: x.propia }]] : []),
    ["largo", "Longitud mínima", { type: "number", min: 10, max: 64, value: x.largo, ayuda: "Una contraseña larga protege más que una corta con símbolos." }], CLASES.slice(0, 2).map(([k, t]) => n(k, t + ", como mínimo")), CLASES.slice(2).map(([k, t]) => n(k, t + ", como mínimo")),
    ["sin_usuario", "Que no contenga el usuario", { type: "checkbox", checked: x.sin_usuario }],
    [n("ultimas", "Sin repetir las últimas", { ayuda: "0: se puede repetir." }), ["dias", "Caduca a los (días)", { type: "number", min: 30, max: 1000, value: x.dias || "", required: false, placeholder: "Nunca", ayuda: "Mejor en blanco: si caduca, acaba en un papel." }]]],
  "Guardar", async ({ para, ...d }) => { await api(ruta, "POST", rol && !d.propia ? { propia: false } : { ...d, ...Object.fromEntries(["largo", "dias", "ultimas", ...CLASES.map(([k]) => k)].map((k) => [k, +d[k] || 0])) }); renovar(); });
  const f = [...document.querySelectorAll("dialog form")].at(-1), propia = f.elements.propia, ver = () => { for (const e of f.elements) if (e.name && !["para", "propia"].includes(e.name)) e.disabled = !!propia && !propia.checked; };
  f.elements.para.addEventListener("change", (ev) => { const r = ev.target.value; f.closest("dialog").close(); normas(c, r); });
  propia?.addEventListener("change", ver); ver();
}
// Pedir otra contraseña sin tener que repartirla: cada cual sigue entrando con la suya y elige la nueva.
function pedirClaves(titulo, quien, cuerpo) {
  pedir(titulo, `${quien} seguirá entrando con la contraseña que tiene, y al entrar tendrá que elegir otra. No hay que repartir nada.`, [["ya", "Cerrar ahora sus sesiones, para que sea ya mismo", { type: "checkbox" }]], "Pedirla", async (d) => {
    const r = await api("personas/claves", "POST", { ...cuerpo, ya: d.ya }); if (cuerpo.a === "personas") elegidas.clear(); renovar();
    avisar(!r.hechos ? (r.externas ? "Todas esas cuentas entran por otra web: su contraseña se cambia allí." : "No hay a quién pedírsela.") : `Pedida a ${cuantos(r.hechos, "cuenta", "cuentas")}.` + (r.externas ? ` ${cuantos(r.externas, "entra", "entran")} por otra web y no tienen contraseña aquí.` : ""));
  });
}
async function quitarCategoria(c) {
  let v; try { v = await api(`categorias/${c.id}/arrastre`); } catch (e) { return avisar(e.message, true); }
  const l = [["personas", "cuenta", "cuentas"], ["escritorios", "escritorio, con sus archivos", "escritorios, con sus archivos"], ["grupos", "grupo", "grupos"], ["medios", "medio", "medios"], ["despliegues", "despliegue", "despliegues"]].filter(([k]) => v[k]).map(([k, a, b]) => h("li", {}, cuantos(v[k], a, b)));
  escribir(`Eliminar ${c.nombre}`, l.length ? "Se borra para siempre todo esto:" : "La categoría está vacía.", c.nombre, `Escribe «${c.nombre}» para confirmar`, "Eliminar para siempre", async () => { await api(`categorias/${c.id}/borrar`, "POST", { confirma: c.nombre }); avisar("Se está eliminando."); renovar(); },
    ...[l.length > 0 && h("ul", {}, l), v.plantillas > 0 && h("p", { class: "tenue" }, `${cuantos(v.plantillas, "plantilla pasa", "plantillas pasan")} a ser tuya${v.plantillas > 1 ? "s" : ""}, por si se usa en otro sitio.`), v.administradores > 0 && h("p", { class: "tenue" }, `${cuantos(v.administradores, "cuenta de administración pasa", "cuentas de administración pasan")} a la categoría inicial.`)].filter(Boolean));
}
function verCategorias() {
  const l = traer("categorias"), admin = yo.rol === "admin";
  if (!l) return espera("categorias");
  const campos = (c = {}) => [["nombre", "Nombre", { value: c.nombre || "", maxlength: 50 }], ["detalle", "Descripción", { value: c.detalle || "", maxlength: 255, required: false }]];
  const tipo = (r) => { const x = traer("cuotas?ambito=rol&clave=" + r)?.cuota; return x ? CUOTAS.filter(([k]) => x[k] != null).map(([k, a, t = a]) => `${t.replace(" (GB)", "").toLowerCase()}: ${enTexto(k, x[k])}`).join(" · ") || "Sin límite" : "…"; };
  return [h("div", { class: "util" }, h("p", { class: "tenue" }, admin ? "Cada categoría es un centro o departamento aparte: sus personas, escritorios y plantillas no se ven desde otra." : "Tu categoría."), h("span", { class: "hueco" }),
    admin && varias() && suave("Pedir a todos otra contraseña", () => pedirClaves("Contraseñas de todo el portal", "Cada persona, menos tú,", { a: "todos" })), admin && boton("mas", "Nueva categoría", null, () => pedir("Nueva categoría", null, campos(), "Crear categoría", async (d) => { await api("categorias", "POST", d); renovar(); }))),
  cuadro(["Categoría", "Cuentas", "Grupos", "Escritorios", "Contraseñas", ""], l.map((c) => [[h("strong", {}, c.nombre), c.baja ? h("div", {}, h("span", { class: "chapa paso" }, "Eliminando")) : c.detalle && h("div", { class: "tenue" }, c.detalle)], String(c.personas), String(c.grupos), String(c.escritorios), h("td", { class: "tenue" }, c.politica, c.politica_propia.length > 0 && h("div", {}, `Normas propias: ${c.politica_propia.map((r) => ROL[r].toLowerCase()).join(", ")}.`)), h("td", { class: "fin" }, !c.baja && menuDe("c" + c.id, [
    admin && ["Editar", () => pedir("Editar categoría", null, campos(c), "Guardar", async (d) => { await api("categorias/" + c.id, "POST", d); renovar(); })], ["Normas de contraseña", () => normas(c)], ["Pedir que cambien la contraseña", () => pedirClaves(`Contraseñas de ${c.nombre}`, "Cada persona de la categoría", { a: "categoria", categoria: c.id })], admin && ["Cuota y límites", () => cuota("categoria", c.id, `Cuota de ${c.nombre}`)], admin && c.id !== "general" && ["Eliminar", () => quitarCategoria(c), 1]]))])),
  admin && h("section", { class: "grupo aparte" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Cuotas por tipo de cuenta"), h("span", { class: "tenue" }, "Para quien no tenga otra propia, de su grupo o de su categoría"))),
    cuadro(["Tipo", "Máximos", ""], ["alumno", "docente", "gestor"].map((r) => [ROL[r], h("td", { class: "tenue" }, tipo(r)), h("td", { class: "fin" }, suave("Cambiar", () => cuota("rol", r, `Cuota de ${ROL[r].toLowerCase()}`)))])))];
}

// Actividad
const PERIODOS = [["", "Siempre"], ["1", "Hoy"], ["7", "Últimos 7 días"], ["30", "Últimos 30 días"], ["90", "Últimos 90 días"], ["365", "Último año"], ["otro", "Elegir fechas…"]];
const dia = (d) => d.toLocaleDateString("sv-SE"), hace = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return dia(d); };
const act = { quien: "", accion: "", texto: "", dias: "", desde: "", hasta: "" }, ent = { quien: "", dias: "", desde: "", hasta: "" }, uso = { por: "persona", grupo: "", dias: "30", desde: "", hasta: "" };
const mas = new Map();
function periodo(x, clave) {
  const l = PERIODOS.filter(([v]) => v || x !== uso), fechas = x.desde ? [["fechas", `${x.desde.split("-").reverse().join("/")} – ${x.hasta.split("-").reverse().join("/")}`]] : [];
  return h("select", { class: "elige", "aria-label": "Fechas", "data-k": "s" + clave, onchange: (ev) => {
    const v = ev.target.value;
    if (v === "otro") { pintar(true); return pedir("Elegir fechas", null, [[["desde", "Desde", { type: "date", value: x.desde || hace(30), max: hace(0) }], ["hasta", "Hasta", { type: "date", value: x.hasta || hace(0) }]]], "Aplicar", async (d) => { if (d.desde > d.hasta) throw new Error("La primera fecha debe ser anterior."); if (x === uso && new Date(d.hasta) - new Date(d.desde) > 369 * 864e5) throw new Error("Como máximo, un año."); Object.assign(x, d, { dias: "" }); pintar(true); }); }
    Object.assign(x, { dias: v, desde: "", hasta: "" }); pintar(true);
  } }, [...fechas, ...l].map(([v, t]) => h("option", { value: v, selected: x.desde ? v === "fechas" : v === x.dias }, t)));
}
const consulta = (x) => { const q = new URLSearchParams(); for (const [k, v] of Object.entries(x)) if (v && k !== "dias") q.set(k, v); if (x.dias) { q.set("desde", hace(+x.dias - 1)); q.set("hasta", hace(0)); } return q.toString(); };
let pausa = 0;
const escribe = (x, k, etiqueta, clave) => h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": etiqueta, placeholder: etiqueta, "data-k": clave, value: x[k], maxlength: 60, oninput: (ev) => { x[k] = ev.target.value; clearTimeout(pausa); pausa = setTimeout(() => pintar(true), 300); } }));
function pagina(ruta, r, cabeceras, fila, dias) {
  const extra = mas.get(ruta) || [], l = [...r.filas, ...extra], ultima = extra.length ? extra.lleno : r.filas.length === 200;
  return [l.length ? cuadro(cabeceras, l.map(fila)) : h("div", { class: "caja vacio" }, h("h2", {}, "Nada en estas fechas"), h("p", { class: "tenue" }, "Prueba con otras fechas o quita los filtros.")),
    h("div", { class: "pie-lista tenue" }, h("span", {}, icono("reloj"), `Se borra solo a los ${dias} días.`), ultima && suave("Ver más", async () => { try { const s2 = await api(`${ruta}${ruta.includes("?") ? "&" : "?"}antes=${l.at(-1).n}`), n = [...extra, ...s2.filas]; n.lleno = s2.filas.length === 200; mas.set(ruta, n); pintar(true); } catch (e) { avisar(e.message, true); } }))];
}
function verAcciones() {
  const q = consulta(act), ruta = "registro" + (q && "?" + q), r = traer(ruta), verbos = r?.verbos || [];
  return [h("div", { class: "util" }, escribe(act, "quien", "Quién", "aq"), escribe(act, "texto", "Qué", "at"), elige("ver", "Acción", act.accion, [["", "Cualquier acción"], ...verbos.concat(act.accion && !verbos.includes(act.accion) ? act.accion : []).map((v) => [v, v])], (v) => { act.accion = v; }), periodo(act, "ap"), h("span", { class: "hueco" }), boton("descarga", "Exportar", "suave", () => bajar(`registro?csv=1&${q}`))),
    r ? pagina(ruta, r, ["Cuándo", "Quién", "Qué"], (x) => [h("td", { class: "tenue" }, new Date(x.cuando * 1000).toLocaleString("es-ES", { dateStyle: "short", timeStyle: "medium" })), h("code", {}, x.quien), [x.que, x.llave && h("div", { class: "tenue con-llave" }, icono("llave"), "Con la clave de API " + x.llave)]], r.conservar.acciones) : espera(ruta)];
}
const dura = (seg) => seg < 60 ? "menos de 1 min" : seg < 3600 ? `${Math.round(seg / 60)} min` : `${Math.floor(seg / 3600)} h ${String(Math.floor(seg % 3600 / 60)).padStart(2, "0")} min`;
function verEntradas() {
  const q = consulta(ent), ruta = "entradas" + (q && "?" + q), r = traer(ruta);
  return [h("div", { class: "util" }, escribe(ent, "quien", "Persona", "eq"), periodo(ent, "ep"), h("span", { class: "hueco" }), boton("descarga", "Exportar", "suave", () => bajar(`entradas?csv=1&${q}`))),
    r ? pagina(ruta, r, ["Persona", "Grupo", "Entra", "Sale", "Duración", "Dirección"], (x) => [[h("strong", {}, x.nombre), h("div", { class: "tenue" }, x.usuario, x.suplente && ` · la abrió ${x.suplente} para ver como esta persona`)], x.grupo || "–", cuando(x.desde), x.hasta ? cuando(x.hasta) : x.viva ? h("span", { class: "chapa listo" }, "Dentro") : h("span", { class: "tenue" }, "Caducó"), x.hasta ? dura(x.hasta - x.desde) : "–", h("code", {}, x.direccion || "–")], r.conservar.entradas) : espera(ruta)];
}
const horas = (seg) => (seg / 3600).toLocaleString("es-ES", { maximumFractionDigits: seg < 36000 ? 1 : 0 });
// Barras por día, o por semana si hay muchos. Una sola serie: sin leyenda, con los valores al pasar por encima y en la tabla.
function grafica(dias) {
  let l = dias.map(([d, x]) => ({ de: d, a: d, x }));
  if (l.length > 62) { const sem = []; for (const x of l) { const lunes = new Date(x.de + "T12:00").getDay() === 1; if (!sem.length || lunes) sem.push({ ...x }); else { sem.at(-1).x += x.x; sem.at(-1).a = x.a; } } l = sem; }
  const corto = (d) => new Date(d + "T12:00").toLocaleDateString("es-ES", { day: "numeric", month: "short" }), nombre = (b) => b.de === b.a ? new Date(b.de + "T12:00").toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long" }) : `${corto(b.de)} – ${corto(b.a)}`;
  const W = Math.max(300, Math.min(1700, (document.querySelector("main.pag")?.clientWidth || innerWidth) - (innerWidth > 640 ? 110 : 66))), H = 210, izq = 44, pie = 26, arriba = 10, max = Math.max(...l.map((b) => b.x), 1) / 3600;
  const paso = [0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find((p) => max / p <= 4) || 10000, tope = Math.max(paso, Math.ceil(max / paso) * paso), y = (v) => arriba + (H - arriba - pie) * (1 - v / tope), ancho = (W - izq) / l.length, bar = Math.max(1, Math.min(24, ancho - 2));
  const dato = h("div", { class: "globo", hidden: true }), g = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "grafica", role: "img", "aria-label": `Horas de uso por ${l.length < dias.length ? "semana" : "día"}. Los datos están en la tabla de debajo.` });
  for (let v = 0; v <= tope + 1e-9; v += paso) g.append(s("line", { x1: izq, x2: W, y1: y(v), y2: y(v), class: v ? "guia" : "base" }), s("text", { x: izq - 8, y: y(v) + 4, "text-anchor": "end" }, v.toLocaleString("es-ES") + (v + paso > tope + 1e-9 ? " h" : "")));
  const cada = Math.max(1, Math.ceil(l.length / Math.floor((W - izq) / 66)));
  l.forEach((b, i) => {
    const x = izq + i * ancho + (ancho - bar) / 2, alto = y(0) - y(b.x / 3600), r = Math.min(4, bar / 2, alto);
    const barra = s("path", { class: "barra-uso", d: alto > 0 ? `M${x} ${y(0)}v${-(alto - r)}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}v${alto - r}z` : "" });
    const encima = () => { dato.replaceChildren(h("strong", {}, b.x ? dura(b.x) : "Sin uso"), h("div", {}, nombre(b))); dato.hidden = false; const c = g.closest(".grafica-caja").getBoundingClientRect(), k = g.getBoundingClientRect().width / W; dato.style.left = Math.min(c.width - dato.offsetWidth, Math.max(0, (x + bar / 2) * k + 14 - dato.offsetWidth / 2)) + "px"; dato.style.top = Math.max(0, y(b.x / 3600) * k - dato.offsetHeight) + "px"; barra.classList.add("elegida"); };
    g.append(barra, s("rect", { x: izq + i * ancho, y: 0, width: ancho, height: H - pie, fill: "transparent", onpointerenter: encima, onpointerleave: () => { dato.hidden = true; barra.classList.remove("elegida"); } }));
    if (i % cada === 0) g.append(s("text", { x: Math.min(x + bar / 2, W - 24), y: H - 6, "text-anchor": "middle" }, corto(b.de)));
  });
  const caja = h("div", { class: "caja grafica-caja" }, h("h3", {}, `Horas de uso por ${l.length < dias.length ? "semana" : "día"}`), h("div", { class: "lamina", "data-entero": JSON.stringify([W, l]) }, g, dato), h("details", { "data-k": "verdias" }, h("summary", { class: "enlace" }, "Ver los datos"), cuadro(["Fecha", "Tiempo"], l.map((b) => [nombre(b), b.x ? dura(b.x) : "–"]))));
  return caja;
}
// El portal de Python no reparte por periodos: allí se ve como siempre.
function verUsoPorDias() {
  const q = consulta(uso), ruta = "uso?" + q, r = traer(ruta), max = r?.filas[0]?.segundos || 1;
  const grupos = gruposDeUso(), dato = (t, v) => h("div", { class: "caja cifra" }, h("span", { class: "tenue" }, t), h("strong", {}, v));
  return [h("div", { class: "util" }, periodo(uso, "up"), filtrosDeUso(grupos), h("span", { class: "hueco" }), boton("reloj", "Mi factura", "suave", () => verFactura()), boton("descarga", "Exportar", "suave", () => bajar("uso?csv=1&" + q))),
  r ? r.arranques ? [h("div", { class: "cifras" }, dato("Horas de uso", horas(r.segundos)), dato("Personas", r.personas.toLocaleString("es-ES")), dato("Máximo a la vez", cuantos(r.pico, "escritorio", "escritorios")), dato("Veces iniciados", r.arranques.toLocaleString("es-ES"))), grafica(r.dias),
    cuadro([POR[uso.por][1], "Tiempo", "", "Veces", "Último uso", ...(uso.por === "persona" ? ["Factura"] : [])], r.filas.map((x) => [[h("strong", {}, x.nombre || "Sin grupo"), uso.por !== "grupo" ? h("div", { class: "tenue" }, x.detalle) : varias() && h("div", { class: "tenue" }, nombreCategoria(x.detalle))], h("td", { class: "numero" }, dura(x.segundos)), h("td", { class: "proporcion" }, s("svg", { viewBox: "0 0 100 8", preserveAspectRatio: "none", "aria-hidden": "true" }, s("rect", { width: Math.max(0.5, 100 * x.segundos / max), height: 8, class: "barra-uso" }))), x.veces.toLocaleString("es-ES"), h("td", { class: "tenue" }, cuando(x.ultimo)), ...(uso.por === "persona" ? [suave("Ver", () => verFactura(String(x.clave), periodoFactura()), { "aria-label": "Ver la factura de mentira de " + x.nombre, "data-k": "fa" + x.clave })] : [])])),
    h("div", { class: "pie-lista tenue" }, h("span", {}, icono("reloj"), `Cuenta el tiempo con el escritorio encendido. Se borra solo a los ${r.conservar.uso} días.`))]
    : h("div", { class: "caja vacio" }, h("h2", {}, "Aún no hay horas de uso"), h("p", { class: "tenue" }, "Aparecerán cuando se enciendan escritorios en estas fechas.")) : espera(ruta)];
}
// La factura sale con las mismas fechas que se están mirando.
const periodoFactura = () => { const q = new URLSearchParams(consulta(uso)); return q.has("desde") && q.has("hasta") ? { desde: q.get("desde"), hasta: q.get("hasta") } : undefined; };
const POR = { persona: ["Personas", "Persona"], grupo: ["Grupos", "Grupo"], escritorio: ["Escritorios", "Escritorio"] };
const gruposDeUso = () => [...new Map(datos.personas.filter((p) => p.grupo).map((p) => [p.categoria + "/" + p.grupo, p])).entries()].sort((a, b) => a[0].localeCompare(b[0], "es", { numeric: true }));
const filtrosDeUso = (grupos) => [grupos.length > 0 && elige("ug", "Grupo", uso.grupo, [["", "Todos los grupos"], ...grupos.map(([k, p]) => [k, varias() ? `${p.grupo} (${nombreCategoria(p.categoria)})` : p.grupo])], (v) => { uso.grupo = v; }),
  elige("ur", "Reparto", uso.por, Object.entries(POR).map(([k, [t]]) => [k, "Por " + t.toLowerCase()]), (v) => { uso.por = v; })];
function verUso() {
  const ruta = Uso.ruta(uso.grupo), r = traer(ruta);
  if (guardado.get(ruta)?.estado === 404) return verUsoPorDias();
  const q = r && Uso.rango(r);
  if (q) { q.set("por", uso.por); if (uso.grupo) q.set("grupo", uso.grupo); }
  const filas = q && traer("uso?" + q);
  return [h("div", { class: "util" }, Uso.controles(r), filtrosDeUso(gruposDeUso()), h("span", { class: "hueco" }), boton("reloj", "Mi factura", "suave", () => verFactura()), q && boton("descarga", "Exportar", "suave", () => bajar("uso?csv=1&" + q))),
    r ? Uso.vista(r, filas, { por: uso.por, varias, nombreCategoria, dura, horas, factura: (x) => suave("Ver", () => verFactura(String(x.clave), Object.fromEntries(Uso.rango(r))), { "aria-label": "Ver la factura de mentira de " + x.nombre, "data-k": "fa" + x.clave }) }) : espera(ruta)];
}
async function conservacion() {
  const g = await consultar(() => api("registro")); if (!g) return;
  const r = g.conservar;
  const n = (k, t) => [k, t, { type: "number", min: 7, max: 3650, value: r[k] }];
  pedir("Cuánto se guarda", "Pasados estos días, se borra solo y para siempre. Si acortas el plazo, lo más antiguo se borra al guardar. Guarda lo justo y di al centro cuánto es: son datos personales.", [n("acciones", "Acciones (días)"), n("entradas", "Entradas y salidas, con su dirección (días)"), n("uso", "Horas de uso (días)")], "Guardar", async (d) => { await api("conservacion", "POST", { acciones: +d.acciones, entradas: +d.entradas, uso: +d.uso }); renovar(); });
}

function buscarError() {
  pedir("Buscar un error", "Escribe el número que ve quien lo ha sufrido. Se guardan 14 días.", [["numero", "Número", { inputmode: "numeric", pattern: "[0-9]{6}", maxlength: 6, autocomplete: "off" }]], "Buscar", async ({ numero }) => {
    const x = await api("averias/" + encodeURIComponent(numero));
    const dato = (t, v) => h("p", {}, h("strong", {}, t + ": "), v);
    const d = dialogo("Error " + x.numero, dato("Cuándo", new Date(x.cuando * 1000).toLocaleString("es-ES")), dato("Quién", x.usuario || "Sin sesión"), dato("Petición", h("code", {}, `${x.metodo} ${x.camino}`)), dato("Qué pasó", x.detalle), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
  });
}

// Vistas
const conCabeza = (titulo, sub, base, l, ...mas2) => { const x = l.find(([id]) => id === seccion()) || l[0]; return [cinta(titulo, sub), l.length > 1 && h("div", { class: "entre apartados" }, pestanas(base, l), mas2), x[2]()]; };
const alEntrar = () => { mas.clear(); for (const c of guardado.values()) c.viejo = true; };
ganchos.vistas.push({ id: "personas", titulo: "Personas", icono: "personas", rol: "docente", seccion: "Gestión", orden: 10, al_entrar: alEntrar,
  ver: () => conCabeza("Personas", alMenos("gestor") ? "Cuentas, grupos y lo que puede usar cada cual" : "El alumnado de tus grupos", "personas", alMenos("gestor") ? [["", "Cuentas", verCuentas], ["grupos", "Grupos", verGrupos], ["categorias", yo.rol === "admin" ? "Categorías y cuotas" : "Categoría", verCategorias]] : [["", "Cuentas", verCuentas]]) },
{ id: "actividad", titulo: "Actividad", icono: "actividad", rol: "docente", seccion: "Gestión", orden: 90, al_entrar: alEntrar,
  ver: () => conCabeza("Actividad", alMenos("gestor") ? "Quién ha hecho qué y cuánto se usa" : "Cuánto usa los escritorios tu alumnado", "actividad", alMenos("gestor") ? [["", "Acciones", verAcciones], ["entradas", "Entradas y salidas", verEntradas], ["uso", "Horas de uso", verUso]] : [["", "Horas de uso", verUso]], yo.rol === "admin" && boton("buscar", "Buscar un error", "suave", buscarError), yo.rol === "admin" && boton("reloj", "Cuánto se guarda", "suave", conservacion)) });
let firma = "";
ganchos.datos.push(() => {      // si cambia alguna cuenta, o hay bajas en marcha, se vuelve a pedir la lista
  if (!location.hash.startsWith("#personas")) return;
  const n = JSON.stringify([datos.personas, datos.bajas]), cambia = n !== firma; firma = n;
  if (cambia || datos.bajas) { for (const c of guardado.values()) c.viejo = true; pintar(true); }
});
let ancho = innerWidth, giro = 0;
addEventListener("resize", () => { clearTimeout(giro); giro = setTimeout(() => { if (ancho !== innerWidth && yo && datos && location.hash.startsWith("#actividad")) { ancho = innerWidth; pintar(true); } }, 200); });
ganchos.campos.push((para) => para === "clase" && yo.rol === "admin" && varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: yo.categoria }]] : []);
ganchos.encima.push(() => yo.suplente && h("div", { class: "suplente", role: "status" }, icono("ojo"), h("span", {}, "Estás viendo Pupitre como ", h("strong", {}, yo.nombre), `. Lo que hagas queda anotado a tu nombre, ${yo.suplente}.`),
  h("button", { onclick: async () => { try { await api("volver", "POST"); } catch (e) { avisar(e.message, true); } location.hash = ""; location.reload(); } }, "Volver a mi cuenta")));
