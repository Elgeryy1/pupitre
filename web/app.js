import { adorno, colorDe, icono, marca, portada } from "./dibujos.js";
const app = document.getElementById("app"), avisos = document.getElementById("avisos");
let yo = null, datos = null, huella = "", reloj = 0, registro = null;
let vista = localStorage.getItem("vista") === "tabla" ? "tabla" : "tarjetas", texto = "", orden = ["", 1];
const filtros = new Set();
const fotos = new Map();

// Todo el texto entra como nodo de texto: nada de lo que escriba un usuario se interpreta como HTML.
function h(etiqueta, props = {}, ...hijos) {
  const e = document.createElement(etiqueta);
  for (const [k, v] of Object.entries(props)) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...hijos.flat(3).filter((x) => x != null && x !== false));
  return e;
}
function avisar(texto, mal = false) {
  const e = h("div", { class: mal ? "mal" : null }, texto);
  avisos.append(e); setTimeout(() => e.remove(), mal ? 8000 : 4500);
}
async function api(ruta, metodo = "GET", cuerpo) {
  let r;
  try {
    r = await fetch("/api/" + ruta, { method: metodo, headers: metodo === "GET" ? {} : { "Content-Type": "application/json" }, body: metodo === "POST" ? JSON.stringify(cuerpo || {}) : undefined });
  } catch { throw new Error("No hay conexión con el portal."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && yo) { yo = null; iniciar(); }
    throw new Error(d.error || "No se ha podido completar.");
  }
  return d;
}
async function intentar(f, bien) {
  try { const d = await f(); if (bien) avisar(bien); await refrescar(); return d; } catch (e) { avisar(e.message, true); }
}
const gb = (mib) => (mib / 1024).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
const logo = () => h("div", { class: "logo" }, marca(), "Pupitre");

// Formularios: campo = [nombre, etiqueta, props o lista de opciones]
function campo([nombre, etiqueta, p = {}]) {
  if (p.type === "checkbox") return h("label", { class: "casilla" }, h("input", { name: nombre, type: "checkbox", checked: p.checked }), etiqueta);
  const id = "c-" + nombre;
  const control = p.opciones ? h("select", { id, name: nombre }, p.opciones.map(([v, t]) => h("option", { value: v, selected: v === p.value }, t)))
    : p.filas ? h("textarea", { id, name: nombre, rows: p.filas, placeholder: p.placeholder, required: true })
      : h("input", { id, name: nombre, required: true, ...p, ayuda: null, "aria-describedby": p.ayuda ? id + "-a" : null });
  return h("div", {}, h("label", { for: id }, etiqueta), control, p.ayuda && h("div", { class: "tenue", id: id + "-a" }, p.ayuda));
}
function formulario(campos, boton, enviar, extra) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, boton);
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true;
    const d = Object.fromEntries(new FormData(f));
    f.querySelectorAll("input[type=checkbox]").forEach((x) => { d[x.name] = x.checked; });
    try { await enviar(d); } catch (e) { error.textContent = e.message; error.hidden = false; }
    b.disabled = false;
  } }, campos.map((c) => Array.isArray(c[0]) ? h("div", { class: "dos" }, c.map(campo)) : campo(c)), error, extra ? h("div", { class: "fila pie" }, extra, b) : b);
  return f;
}
function dialogo(titulo, ...contenido) {
  const d = h("dialog", { "aria-label": titulo, onclose: () => d.remove() }, h("h2", {}, titulo), ...contenido);
  document.body.append(d); d.showModal(); return d;
}
function pedir(titulo, texto, campos, boton, enviar) {
  const f = formulario(campos, boton, async (v) => { await enviar(v); d.close(); refrescar(); }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const d = dialogo(titulo, texto && h("p", { class: "tenue" }, texto), f);
}
function confirmar(titulo, texto, boton, hacer) {
  const d = dialogo(titulo, h("p", {}, texto), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"),
    h("button", { class: "fuerte", onclick: async () => { d.close(); await hacer(); } }, boton)));
}
function credenciales(personas) {
  const nuevas = personas.filter((p) => p.clave);
  if (!nuevas.length) return avisar("Todas esas personas ya tenían cuenta. No se han cambiado sus contraseñas.");
  const d = dialogo(nuevas.length > 1 ? "Cuentas creadas" : "Contraseña temporal",
    h("p", {}, "Guárdalas ahora: no se vuelven a mostrar. Cada persona la cambiará al entrar por primera vez en ", h("strong", {}, location.host), "."),
    h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, ["Nombre", "Usuario", "Contraseña"].map((t) => h("th", {}, t)))),
      h("tbody", {}, nuevas.map((p) => h("tr", {}, h("td", {}, p.nombre), h("td", {}, h("code", {}, p.usuario)), h("td", {}, h("code", {}, p.clave))))))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => window.print() }, "Imprimir"), h("button", { onclick: () => d.close() }, "Ya las he guardado")));
}

// Puerta de entrada
const puerta = (titulo, texto, f) => { document.title = titulo + " · Pupitre"; app.replaceChildren(h("div", { class: "puerta" }, h("div", { class: "arte" }, portada("pupitre-entrada", 0)), h("div", { class: "dentro" }, h("div", { class: "caja" }, logo(), h("h1", {}, titulo), texto && h("p", { class: "tenue" }, texto), f)))); f.querySelector("input")?.focus(); };
const nuevaClave = { type: "password", minlength: 10, autocomplete: "new-password", ayuda: "Al menos 10 caracteres." };
function repetida(d, a, b) { if (d[a] !== d[b]) throw new Error("Las dos contraseñas no coinciden."); }

async function iniciar() {
  clearTimeout(reloj); datos = null; huella = "";
  document.querySelectorAll("dialog").forEach((d) => d.remove());
  let r;
  try { r = await api("yo"); } catch (e) { app.replaceChildren(h("p", { class: "cargando" }, e.message + " Reintentando…")); reloj = setTimeout(iniciar, 3000); return; }
  yo = r.persona;
  if (!r.configurado) {
    return puerta("Primer acceso", "Crea la cuenta de administración. El código de instalación está guardado en el servidor.", formulario([
      ["codigo", "Código de instalación", { autocomplete: "off", inputmode: "numeric", placeholder: "0000-0000-0000-0000" }],
      ["nombre", "Tu nombre", { autocomplete: "name", maxlength: 60 }], ["usuario", "Usuario", { autocomplete: "username", maxlength: 32, autocapitalize: "none" }],
      ["clave", "Contraseña", nuevaClave], ["otra", "Repite la contraseña", { type: "password", autocomplete: "new-password" }],
    ], "Crear cuenta y entrar", async (d) => { repetida(d, "clave", "otra"); await api("configurar", "POST", d); await iniciar(); }));
  }
  if (!yo) {
    return puerta("Entrar", null, formulario([["usuario", "Usuario", { autocomplete: "username", autocapitalize: "none" }], ["clave", "Contraseña", { type: "password", autocomplete: "current-password" }]],
      "Entrar", async (d) => { await api("entrar", "POST", d); await iniciar(); }));
  }
  if (yo.cambiar) {
    return puerta("Elige tu contraseña", `Hola, ${yo.nombre}. La que te han dado es temporal.`, formulario(camposClave("Contraseña temporal"), "Guardar y continuar", cambiarClave));
  }
  await refrescar();
}
const camposClave = (t) => [["actual", t, { type: "password", autocomplete: "current-password" }], ["nueva", "Contraseña nueva", nuevaClave], ["otra", "Repite la contraseña nueva", { type: "password", autocomplete: "new-password" }]];
async function cambiarClave(d) { repetida(d, "nueva", "otra"); await api("clave", "POST", d); avisar("Contraseña cambiada."); await iniciar(); }

// Escritorios
const ESTADOS = { creando: ["Preparando", "paso"], apagado: ["Parado", ""], arrancando: ["Arrancando", "paso"], listo: ["En marcha", "listo"], apagando: ["Parando", "paso"], restaurando: ["Restaurando", "paso"], guardando: ["Guardando plantilla", "paso"], borrando: ["Eliminando", "paso"], error: ["Error", "error"] };
const VIVO = ["listo", "arrancando"], QUIETO = ["apagado", "error"];
const hacer = (e, que, bien) => intentar(() => api(`escritorios/${e.id}/${que}`, "POST"), bien);
const abrir = (e) => { location.href = "/consola?id=" + encodeURIComponent(e.id); };
const ajena = (e) => yo.rol === "admin" && e.dueno !== yo.id;
// Lo tuyo, siempre en turquesa. Cada grupo, su propio color en todas las vistas.
const color = (e) => { if (e.dueno === yo.id) return 0; const g = [...new Set(datos.escritorios.filter(ajena).map((x) => x.grupo))].sort(); return 1 + g.indexOf(e.grupo) % 5; };
const cinta = (t, sub) => h("header", { class: "cinta" }, h("h1", {}, t), adorno(), h("p", {}, sub));
const boton = (ico, texto, clase, onclick, mas = {}) => h("button", { class: clase, onclick, ...mas }, icono(ico), texto);
const chapa = (e) => h("span", { class: "chapa " + ESTADOS[e.estado][1] }, ESTADOS[e.estado][0]);
// En marcha: pantalla en directo. Parado: cómo se dejó. Sin captura: su portada.
function imagen(e) {
  const f = fotos.get(e.id), vale = f && (VIVO.includes(e.estado) || QUIETO.includes(e.estado));
  return h("div", { class: "lienzo" + (e.estado === "listo" ? "" : " dormido"), "data-foto": e.id }, vale ? h("img", { src: f.url, alt: "" }) : portada(e.id, color(e)));
}
function opciones(e) {
  const vivo = VIVO.includes(e.estado), quieto = QUIETO.includes(e.estado), admin = yo.rol === "admin", l = [];
  if (e.estado === "listo") l.push(["Reiniciar", () => hacer(e, "reiniciar")]);
  if (vivo || e.estado === "apagando") l.push(["Forzar parada", () => confirmar("Forzar la parada", "Se corta la corriente al escritorio. Se puede perder lo que no esté guardado.", "Forzar", () => hacer(e, "forzar"))]);
  if (admin && e.estado === "listo") l.push(["Guardar como plantilla", () => pedir("Guardar como plantilla", "El escritorio se parará y su contenido completo servirá de punto de partida para otros. Antes, cierra sesión en webs y borra lo personal: todo se copia.",
    [["nombre", "Nombre de la plantilla", { maxlength: 40 }], ["detalle", "Descripción", { maxlength: 140, required: false }]], "Guardar plantilla", (d) => api("plantillas", "POST", { ...d, escritorio: e.id }))]);
  if (vivo || quieto) l.push(["Restaurar", () => confirmar(`Restaurar «${e.nombre}»`, `Vuelve al estado de la plantilla. Se borran para siempre todos los archivos y programas de este escritorio${ajena(e) ? ` de ${e.dueno_nombre}` : ""}.`, "Borrar y restaurar", () => hacer(e, "restaurar")), 1]);
  if (admin && (vivo || quieto)) l.push(["Eliminar", () => confirmar(`Eliminar «${e.nombre}»`, `Se borra para siempre el escritorio de ${e.dueno_nombre} con todos sus archivos.`, "Eliminar", () => intentar(() => api("escritorios/" + e.id, "DELETE"))), 1]);
  return l.length > 0 && h("details", { class: "menu", "data-k": "m" + e.id }, h("summary", { class: "redondo", "aria-label": "Más opciones", title: "Más opciones" }, icono("menu")),
    h("div", {}, l.map(([t, f, mal]) => h("button", { class: mal ? "mal" : null, onclick: (ev) => { ev.currentTarget.closest("details").open = false; f(); } }, t))));
}
function mandos(e) {
  if (QUIETO.includes(e.estado)) return [boton("iniciar", "Iniciar", "iniciar", () => hacer(e, "encender"), { "data-k": "e" + e.id })];
  if (e.estado === "listo") return [boton("parar", "Parar", "parar", () => hacer(e, "apagar"), { "data-k": "p" + e.id }), boton("abrir", "Abrir", null, () => abrir(e), { "data-k": "a" + e.id })];
  if (e.estado === "arrancando") return [boton("parar", "Parar", "parar", () => hacer(e, "apagar"), { "data-k": "p" + e.id }), h("button", { class: "espera", disabled: true }, "Arrancando…")];
  return [h("button", { class: "espera", disabled: true }, ESTADOS[e.estado][0] + "…")];
}
function informacion(e) {
  const dato = (k, v) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v)), pieza = (i, x) => h("span", { class: "ficha" }, icono(i), x);
  const d = dialogo("Información", h("button", { class: "cerrar", "aria-label": "Cerrar", onclick: () => d.close() }, icono("cierra")), h("div", { class: "caja franja c" + color(e) }, h("div", { class: "entre" }, h("h3", {}, e.nombre), chapa(e)),
    h("dl", {}, dato("De", e.dueno_nombre + (e.grupo ? ` · ${e.grupo}` : "")), dato("Plantilla", e.plantilla_nombre), dato("Creado", cuando(e.creado)), dato("Último acceso", cuando(e.visto))),
    h("div", { class: "fila" }, pieza("cpu", `${e.cpu} CPU`), pieza("ram", gb(e.ram)), pieza("red", e.red === "internet" ? "Con internet, sin red local" : "Sin red"))));
}
const redondo = (i, texto, onclick) => h("button", { class: "redondo", "aria-label": texto, title: texto, onclick }, icono(i));
function tarjeta(e) {
  const m = mandos(e), t1 = ajena(e) ? e.dueno_nombre : e.nombre, t2 = ajena(e) ? e.nombre : e.plantilla_nombre;
  return h("article", { class: "tarjeta franja c" + color(e) },
    h("div", { class: "visor" }, imagen(e), h("div", { class: "velo" }), VIVO.includes(e.estado) && h("button", { class: "toca", "aria-label": `Abrir ${e.nombre} de ${e.dueno_nombre}`, onclick: () => abrir(e) }),
      h("span", { class: "pestana" }, icono(ajena(e) || yo.rol !== "admin" ? "clase" : "escritorios")), h("div", { class: "rotulo" }, h("h3", {}, t1), h("span", {}, t1 === t2 ? `${gb(e.ram)} · ${e.cpu} CPU` : t2))),
    h("div", { class: "esquina" }, chapa(e), redondo("info", "Información", () => informacion(e)), opciones(e)),
    e.aviso && h("p", { class: "nota" + (e.estado === "error" ? " mal" : "") }, e.aviso), h("div", { class: "mando" + (m.length < 2 ? " solo" : "") }, m));
}
const cuando = (x) => x ? new Date(x * 1000).toLocaleString("es-ES", { dateStyle: "short", timeStyle: "short" }) : "Nunca";
const COLUMNAS = [["Nombre", (e) => ajena(e) ? e.dueno_nombre : e.nombre], ["Plantilla", (e) => e.plantilla_nombre], ["Estado", (e) => ESTADOS[e.estado][0]], ["Último acceso", (e) => e.visto || 0]];
function tabla(es) {
  const f = COLUMNAS.find(([n]) => n === orden[0])?.[1], l = f ? [...es].sort((a, b) => orden[1] * (typeof f(a) === "number" ? f(a) - f(b) : f(a).localeCompare(f(b), "es"))) : es;
  return h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, h("th"), COLUMNAS.map(([n]) => h("th", { "aria-sort": n === orden[0] ? (orden[1] > 0 ? "ascending" : "descending") : null }, h("button", { class: "orden", "data-k": "o" + n, onclick: () => { orden = [n, n === orden[0] ? -orden[1] : 1]; pintar(true); } }, n, icono("ordena")))), h("th", {}, "Acciones"), h("th"))),
    h("tbody", {}, l.map((e) => h("tr", {}, h("td", {}, h("div", { class: "mini c" + color(e) }, imagen(e))), h("td", {}, h("strong", {}, ajena(e) ? e.dueno_nombre : e.nombre), ajena(e) && h("div", { class: "tenue" }, e.nombre)), h("td", {}, e.plantilla_nombre), h("td", {}, chapa(e), e.aviso && h("div", { class: "tenue" }, e.aviso)), h("td", { class: "tenue" }, cuando(e.visto)), h("td", {}, h("div", { class: "fila" }, mandos(e))), h("td", { class: "fin" }, h("div", { class: "fila" }, redondo("info", "Información", () => informacion(e)), opciones(e))))))),
    h("div", { class: "tenue cuenta" }, l.length === 1 ? "1 fila" : `${l.length} filas`));
}
const pinta = (es) => vista === "tabla" ? tabla(es) : h("div", { class: "rejilla" }, es.map(tarjeta));

const plantillas = () => datos.plantillas.filter((p) => p.estado === "lista").map((p) => [p.id, p.nombre]);
const equipo = () => [[["ram", "Memoria", { opciones: datos.recursos.rams.map((r) => [String(r), gb(r)]), value: "2048" }], ["cpu", "Procesadores", { opciones: datos.recursos.cpus.map((c) => [String(c), String(c)]), value: "2" }]],
  ["red", "Red", { opciones: [["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]] }]];
const numeros = (d) => ({ ...d, ram: +d.ram, cpu: +d.cpu });
function nuevo() {
  pedir("Nuevo escritorio", null, [["nombre", "Nombre", { value: "Mi escritorio", maxlength: 40 }], ["dueno", "Para", { opciones: datos.personas.map((p) => [String(p.id), p.id === yo.id ? `${p.nombre} (tú)` : p.nombre + (p.grupo ? ` · ${p.grupo}` : "")]), value: String(yo.id) }],
    ["plantilla", "Plantilla", { opciones: plantillas() }], ...equipo(), ["encender", "Iniciarlo al terminar", { type: "checkbox", checked: true }]],
  "Crear escritorio", (d) => api("escritorios", "POST", { ...numeros(d), dueno: +d.dueno }));
}
function clase() {
  pedir("Preparar una clase", "Crea una cuenta y un escritorio para cada persona. Si repites un nombre del mismo grupo, no se duplica.",
    [["grupo", "Grupo", { maxlength: 30, placeholder: "Por ejemplo, SMX 1A" }], ["lista", "Alumnado, un nombre por línea", { filas: 7 }], ["plantilla", "Plantilla", { opciones: plantillas() }], ...equipo(), ["encender", "Iniciar los escritorios ahora", { type: "checkbox" }]],
    "Preparar clase", async (d) => { const r = await api("clase", "POST", { ...numeros(d), nombres: d.lista.split("\n").map((x) => x.trim()).filter(Boolean) }); setTimeout(() => credenciales(r.personas), 50); });
}
const HECHO = { encender: "iniciando", apagar: "parando", restaurar: "restaurándose" };
const grupo = async (g, accion) => { const r = await intentar(() => api("grupo", "POST", { grupo: g, accion })); if (r) { avisar(r.hechos ? `${r.hechos} ${r.hechos > 1 ? "escritorios" : "escritorio"} ${HECHO[accion]}.` : "No había nada que hacer."); if (r.fallos.length) avisar("No se ha podido con: " + r.fallos.join(" "), true); } };
const pararTodos = (es) => confirmar("Parar todos los escritorios", `Se ${es.length > 1 ? `van a parar ${es.length} escritorios` : "va a parar 1 escritorio"}. Los archivos guardados se conservan.`, "Parar", () => intentar(async () => { await Promise.all(es.map((e) => api(`escritorios/${e.id}/apagar`, "POST"))); }));
const porGrupo = (l) => { const g = new Map(); for (const e of l) g.set(e.grupo, [...(g.get(e.grupo) || []), e]); return [...g]; };
const llano = (t) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
const FILTROS = { mio: ["Tipo", "Personales", "escritorios", (e) => e.dueno === yo.id], clase: ["Tipo", "De clase", "clase", (e) => e.dueno !== yo.id], vivo: ["Estado", "En marcha", "iniciar", (e) => VIVO.includes(e.estado)], quieto: ["Estado", "Parados", "parar", (e) => !VIVO.includes(e.estado)] };
const pasa = (e) => ["Tipo", "Estado"].every((s) => { const a = [...filtros].filter((f) => FILTROS[f][0] === s); return !a.length || a.some((f) => FILTROS[f][3](e)); });
function menuFiltros(todos) {
  const grupo1 = (s) => [h("strong", {}, s), Object.entries(FILTROS).filter(([, f]) => f[0] === s).map(([k, [, t, i, f]]) => h("label", {}, h("input", { type: "checkbox", "data-k": "f" + k, checked: filtros.has(k), onchange: (ev) => { ev.target.checked ? filtros.add(k) : filtros.delete(k); pintar(true); } }), icono(i), h("span", {}, t), h("small", {}, String(todos.filter(f).length))))];
  return h("details", { class: "menu filtros", "data-k": "filtros" }, h("summary", { class: "boton suave" }, icono("filtro"), "Filtros", filtros.size > 0 && h("small", { class: "cuantos" }, String(filtros.size)), icono("baja")), h("div", {}, yo.rol === "admin" && grupo1("Tipo"), grupo1("Estado")));
}

function verEscritorios() {
  const admin = yo.rol === "admin", todos = datos.escritorios, busca = llano(texto.trim()), r = datos.recursos;
  const l = todos.filter((e) => pasa(e) && llano([e.nombre, e.dueno_nombre, e.grupo, e.plantilla_nombre].join(" ")).includes(busca));
  const mios = l.filter((e) => e.dueno === yo.id), parables = todos.filter((e) => e.dueno === yo.id && VIVO.includes(e.estado)), otra = vista === "tabla" ? "tarjetas" : "tabla";
  const cabeza = cinta("Escritorios", admin ? "Crea y abre escritorios virtuales al instante" : "Lo que guardas sigue ahí cuando los paras. Tu docente puede ver tu pantalla.");
  const altas = admin && [boton("clase", "Preparar una clase", "suave", clase), boton("mas", "Nuevo escritorio", null, nuevo)];
  if (!todos.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, admin ? "Crea tu primer escritorio" : "Aún no tienes escritorios"), h("p", { class: "tenue" }, admin ? "Estará listo en unos segundos y se abre aquí mismo, en el navegador." : "Pídele uno a tu docente. Aparecerá aquí."), altas && h("div", { class: "fila centro" }, altas))];
  return [cabeza, h("div", { class: "util" },
    h("button", { class: "suave cuadro", "aria-label": "Ver como " + otra, title: "Ver como " + otra, "data-k": "vista", onclick: () => { vista = otra; localStorage.setItem("vista", vista); pintar(true); } }, icono(otra)),
    h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": "Buscar escritorios", placeholder: "Buscar", "data-k": "busca", value: texto, oninput: (ev) => { texto = ev.target.value; pintar(true); } }), !texto && h("kbd", { "aria-hidden": "true" }, "/")),
    menuFiltros(todos), h("span", { class: "hueco" }), parables.length > 0 && boton("parar", "Parar los míos", "parar", () => pararTodos(parables)), altas),
  admin && r.ram_uso / r.ram_max > 0.85 && h("p", { class: "nota" }, "Queda poca memoria. Para los escritorios que no se usen y podrás iniciar otros."),
  admin && r.disco_libre < 30 * 2 ** 30 && h("p", { class: "nota mal" }, `Solo quedan ${Math.floor(r.disco_libre / 2 ** 30)} GB de disco en el servidor.`),
  !l.length && h("div", { class: "caja vacio" }, h("h2", {}, "Nada coincide"), h("p", { class: "tenue" }, "Prueba con otro nombre o quita el filtro."), h("button", { class: "suave", onclick: () => { texto = ""; filtros.clear(); pintar(true); } }, "Quitar filtros")),
  mios.length > 0 && pinta(mios),
  porGrupo(l.filter((e) => e.dueno !== yo.id)).map(([g, es]) => {
    const suyos = todos.filter((e) => e.grupo === g && e.dueno !== yo.id);
    return h("section", { class: `grupo c${color(es[0])}` }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, g || "Sin grupo"), h("span", { class: "tenue" }, `${suyos.filter((e) => e.estado === "listo").length} de ${suyos.length} en marcha`)),
      g && boton("iniciar", "Iniciar todos", "suave", () => grupo(g, "encender")), g && boton("parar", "Parar todos", "suave", () => grupo(g, "apagar")),
      g && h("button", { class: "peligro", onclick: () => confirmar(`Restaurar todo ${g}`, `Los ${suyos.length} escritorios del grupo vuelven a la plantilla. Se borran para siempre los archivos del alumnado.`, "Borrar y restaurar", () => grupo(g, "restaurar")) }, "Restaurar todos")), pinta(es));
  })];
}
function verAula() {
  const l = datos.escritorios.filter((e) => e.dueno !== yo.id), n = l.filter((e) => e.estado === "listo").length;
  return [cinta("Aula en vivo", "Todas las pantallas de la clase a la vez"), h("div", { class: "util" }, h("p", { class: "tenue" }, `${n} de ${l.length} en marcha. Si entras en una, quien la usa ve un aviso.`), h("span", { class: "hueco" }),
    boton("aula", "Pantalla completa", "suave", () => document.fullscreenElement ? document.exitFullscreen() : app.firstChild.requestFullscreen())),
  !l.length && h("div", { class: "caja vacio" }, h("h2", {}, "Aquí verás a toda la clase"), h("p", { class: "tenue" }, "Prepara una clase y aparecerán todas sus pantallas a la vez."), boton("clase", "Preparar una clase", null, clase)),
  porGrupo(l).map(([g, es]) => h("section", { class: `grupo c${color(es[0])}` }, h("div", { class: "titular" }, h("h2", {}, g || "Sin grupo")), h("div", { class: "aula" }, es.map((e) => h("article", { class: "puesto c" + color(e) },
    h("div", { class: "visor" }, imagen(e), VIVO.includes(e.estado) && h("button", { class: "toca", "aria-label": "Abrir la pantalla de " + e.dueno_nombre, onclick: () => abrir(e) })), h("div", { class: "nombre" }, h("span", {}, e.dueno_nombre), chapa(e)))))))];
}

function verPersonas() {
  const crear = () => pedir("Nueva cuenta", null, [["nombre", "Nombre", { maxlength: 60 }], ["usuario", "Usuario", { maxlength: 32, autocapitalize: "none", autocomplete: "off" }], ["grupo", "Grupo", { maxlength: 30, required: false }],
    ["rol", "Tipo de cuenta", { opciones: [["alumno", "Alumnado: usa sus escritorios"], ["admin", "Administración: lo gestiona todo"]] }]], "Crear cuenta", async (d) => { const p = await api("personas", "POST", d); setTimeout(() => credenciales([p]), 50); });
  return [cinta("Personas", "Cuentas de docentes y alumnado"), h("div", { class: "util" }, h("p", { class: "tenue" }, `${datos.personas.length} ${datos.personas.length > 1 ? "cuentas" : "cuenta"}`), h("span", { class: "hueco" }), boton("clase", "Preparar una clase", "suave", clase), boton("mas", "Nueva cuenta", null, crear)),
    h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, ["Nombre", "Usuario", "Grupo", "Tipo", ""].map((t) => h("th", {}, t)))), h("tbody", {}, datos.personas.map((p) => h("tr", {}, h("td", {}, h("div", { class: "fila" }, h("span", { class: "avatar" }, iniciales(p.nombre)), h("strong", {}, p.nombre))), h("td", {}, h("code", {}, p.usuario)), h("td", {}, p.grupo || "–"), h("td", {}, p.rol === "admin" ? "Administración" : "Alumnado"),
      h("td", { class: "fin" }, p.id === yo.id ? h("span", { class: "tenue" }, "Eres tú") : h("div", { class: "fila" },
        h("button", { class: "suave", onclick: () => confirmar("Contraseña nueva", `La contraseña actual de ${p.nombre} dejará de valer y se cerrarán sus sesiones.`, "Generar otra", async () => { const r = await intentar(() => api(`personas/${p.id}/clave`, "POST")); if (r) credenciales([r]); }) }, "Contraseña nueva"),
        h("button", { class: "peligro", onclick: () => confirmar(`Eliminar a ${p.nombre}`, "Se elimina su cuenta. Antes hay que eliminar sus escritorios.", "Eliminar", () => intentar(() => api("personas/" + p.id, "DELETE"), "Cuenta eliminada.")) }, "Eliminar"))))))))];
}
function verPlantillas() {
  return [cinta("Plantillas", "Puntos de partida para nuevos escritorios"), h("p", { class: "nota guia" }, "Para crear una, inicia un escritorio, instala lo que necesites y elige «Guardar como plantilla» en su menú."),
    h("div", { class: "rejilla" }, datos.plantillas.map((p) => h("article", { class: "tarjeta franja c" + colorDe(p.id) }, h("div", { class: "visor" }, portada(p.id, colorDe(p.id)), h("div", { class: "velo" }), h("div", { class: "rotulo" }, h("h3", {}, p.nombre), h("span", {}, p.usos === 1 ? "La usa 1 escritorio" : `La usan ${p.usos} escritorios`)),
      h("span", { class: "pestana" }, icono("plantillas"))), h("div", { class: "esquina" }, p.estado !== "lista" ? h("span", { class: "chapa paso" }, "Guardando") : p.fabrica && h("span", { class: "chapa" }, "De fábrica")),
    h("div", { class: "mando" }, h("span", { class: "tenue" }, p.detalle || "Sin descripción"),
      !p.fabrica && p.estado === "lista" && h("button", { class: "peligro", disabled: p.usos > 0, title: p.usos > 0 ? "Hay escritorios que la usan" : null, onclick: () => confirmar(`Eliminar «${p.nombre}»`, "La plantilla se borra para siempre.", "Eliminar", () => intentar(() => api("plantillas/" + p.id, "DELETE"), "Plantilla eliminada.")) }, "Eliminar")))))];
}
function verActividad() {
  if (!registro) { api("registro").then((r) => { registro = r; pintar(true); }).catch((e) => avisar(e.message, true)); return [h("p", { class: "cargando" }, "Cargando…")]; }
  return [cinta("Actividad", "Quién ha hecho qué, lo más reciente primero"), h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, ["Cuándo", "Quién", "Qué"].map((t) => h("th", {}, t)))),
    h("tbody", {}, registro.map((x) => h("tr", {}, h("td", { class: "tenue" }, new Date(x.cuando * 1000).toLocaleString("es-ES", { dateStyle: "short", timeStyle: "medium" })), h("td", {}, h("code", {}, x.quien)), h("td", {}, x.que))))))];
}

// Página y refresco
const VISTAS = { "": ["Escritorios", verEscritorios, "escritorios"], aula: ["Aula en vivo", verAula, "aula"], plantillas: ["Plantillas", verPlantillas, "plantillas"], personas: ["Personas", verPersonas, "personas"], actividad: ["Actividad", verActividad, "actividad"] };
const rutaActual = () => (yo.rol === "admin" && VISTAS[location.hash.slice(1)] ? location.hash.slice(1) : "");
function pintar(forzar) {
  const ruta = rutaActual(), nueva = JSON.stringify([ruta, datos, yo]);
  if (!forzar && nueva === huella) return;
  huella = nueva;
  const abiertos = [...app.querySelectorAll("details[open]")].map((d) => d.dataset.k), activo = document.activeElement?.closest?.("[data-k]"), foco = activo?.dataset.k, cursor = activo?.selectionStart, r = datos.recursos;
  document.title = VISTAS[ruta][0] + " · Pupitre";
  const lado = h("div", { class: "lado" }, h("div", { class: "entre" }, logo(), h("button", { class: "limpio", "aria-label": "Plegar el menú", title: "Plegar el menú", "data-k": "pliega", onclick: () => { const c = app.querySelector(".marco").classList.toggle("corto"); localStorage.setItem("corto", c ? "1" : ""); } }, icono("pliega"))),
    h("nav", { "aria-label": "Secciones" }, Object.entries(VISTAS).filter(([x]) => yo.rol === "admin" || !x).map(([x, [n, , i]]) => h("a", { href: "#" + x, title: n, "aria-current": x === ruta ? "page" : null }, icono(i), h("span", {}, n)))),
    h("div", { class: "pie-lado" }, r && h("div", { class: "medida" }, h("div", {}, h("span", {}, "Memoria"), h("span", {}, `${gb(r.ram_uso)} de ${gb(r.ram_max)}`)), h("progress", { max: r.ram_max, value: r.ram_uso, "aria-label": "Memoria en uso" })),
      h("div", { class: "yo" }, h("button", { class: "limpio cuenta-yo", title: "Cambiar contraseña", onclick: () => pedir("Cambiar contraseña", null, camposClave("Contraseña actual"), "Cambiar", cambiarClave) }, h("span", { class: "avatar" }, iniciales(yo.nombre)), h("span", {}, h("strong", {}, yo.nombre), h("small", {}, yo.rol === "admin" ? "Administración" : yo.grupo || "Alumnado"))),
        h("button", { class: "limpio", "aria-label": "Cambiar entre claro y oscuro", title: "Claro u oscuro", "data-k": "tema", onclick: () => ponerTema(document.documentElement.dataset.tema === "oscuro" ? "claro" : "oscuro") }, icono("luna")),
        h("button", { class: "limpio", "aria-label": "Salir", title: "Salir", onclick: async () => { await api("salir", "POST").catch(() => {}); yo = null; iniciar(); } }, icono("salir")))));
  const cuerpo = h("main", { class: "pag" }, VISTAS[ruta][1]());
  // El marco se conserva: si se cambiara, se saldría de la pantalla completa.
  const marco = app.querySelector(".marco");
  if (marco) marco.replaceChildren(lado, cuerpo); else app.replaceChildren(h("div", { class: "marco" + (localStorage.getItem("corto") ? " corto" : "") }, lado, cuerpo));
  for (const k of abiertos) { const d = app.querySelector(`details[data-k="${k}"]`); if (d) d.open = true; }
  if (foco) { const d = app.querySelector(`[data-k="${foco}"]`), x = d?.querySelector("summary") || d; x?.focus({ preventScroll: true }); if (cursor != null && x?.setSelectionRange) x.setSelectionRange(cursor, cursor); }
}
async function refrescar() {
  clearTimeout(reloj);
  if (!yo || yo.cambiar) return;
  try { const d = await api("estado"); if (!yo) return; datos = d; pintar(); } catch (e) { if (!yo) return; if (!datos) avisar(e.message, true); }
  const paso = datos?.escritorios.some((e) => !["listo", "apagado", "error"].includes(e.estado));
  reloj = setTimeout(refrescar, document.hidden ? 15000 : paso ? 1000 : 3000);
}
async function verFotos() {
  if (datos && yo && !document.hidden && ["", "aula"].includes(rutaActual())) {
    for (const [id, f] of fotos) if (!datos.escritorios.some((e) => e.id === id && !["restaurando", "borrando"].includes(e.estado))) { URL.revokeObjectURL(f.url); fotos.delete(id); }
    // De un escritorio parado basta una captura; de uno en marcha, la más reciente.
    const faltan = datos.escritorios.filter((e) => e.estado === "listo" || (QUIETO.includes(e.estado) && fotos.get(e.id)?.estado !== e.estado));
    const una = async (e) => {
      try {
        const r = await fetch(`/api/escritorios/${e.id}/miniatura`), vieja = fotos.get(e.id);
        if (r.status !== 200) return;
        const url = URL.createObjectURL(await r.blob()), i = new Image(); i.src = url; await i.decode();
        fotos.set(e.id, { url, estado: e.estado });
        for (const d of app.querySelectorAll(`[data-foto="${e.id}"]`)) d.replaceChildren(h("img", { src: url, alt: "" }));
        if (vieja) setTimeout(() => URL.revokeObjectURL(vieja.url), 1000);
      } catch { /* la siguiente vuelta lo reintenta */ }
    };
    for (let i = 0; i < faltan.length; i += 4) await Promise.all(faltan.slice(i, i + 4).map(una));
  }
  setTimeout(verFotos, 3000);
}
addEventListener("hashchange", () => { registro = null; if (yo && datos) { pintar(true); scrollTo(0, 0); } });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refrescar(); });
document.addEventListener("click", (ev) => { for (const d of document.querySelectorAll("details.menu[open]")) if (!d.contains(ev.target)) d.open = false; });
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") for (const d of document.querySelectorAll("details.menu[open]")) { d.open = false; d.querySelector("summary").focus(); }
  if (ev.key === "/" && !ev.target.closest("input,textarea,select,dialog")) { const b = app.querySelector("[data-k=busca]"); if (b) { ev.preventDefault(); b.focus(); } }
});
const iniciales = (n) => n.split(" ").slice(0, 2).map((x) => [...x][0]).join("").toUpperCase();
function ponerTema(x) { document.documentElement.dataset.tema = x; localStorage.setItem("tema", x); }
document.documentElement.dataset.tema = localStorage.getItem("tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
iniciar(); verFotos();
