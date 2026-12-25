import { alMenos, api, app, avisar, boton, cinta, confirmar, cuadro, datos, descargar, dialogo, ganchos, h, intentar, llano, pedir, pintar, redondo, yo } from "../nucleo.js";
import { VIVO, abrir, chapa, clase, color, hacer, imagen } from "../app.js";
import { icono } from "../dibujos.js";
import { verEmision } from "./emision.js";

// Ámbito: a quién se dirige lo que se hace. «grupo:categoría/grupo» o «despliegue:id»
const partir = (a) => { const i = a.indexOf(":"); return { tipo: a.slice(0, i), valor: a.slice(i + 1) }; };
const delAlumnado = () => { const rol = new Map(datos.personas.map((p) => [p.id, p.rol])); return datos.escritorios.filter((e) => e.dueno !== yo.id && (rol.get(e.dueno) || "alumno") === "alumno"); };
const suyos = (p) => [p.grupo, ...(p.secundarios || [])].filter(Boolean);
export function ambitos() {
  const grupos = new Map();
  for (const p of datos.personas) if (p.rol === "alumno") for (const g of suyos(p)) if (alMenos("gestor") || datos.docencia.includes(g)) grupos.set(p.categoria + "/" + g, { grupo: g, categoria: p.categoria });
  const varias = datos.categorias.length > 1;
  return [...[...grupos].map(([v, p]) => ["grupo:" + v, varias ? `${p.grupo} (${datos.categorias.find((c) => c.id === p.categoria)?.nombre || p.categoria})` : p.grupo, "Grupos"]),
    ...datos.despliegues.filter((d) => !d.borrando).map((d) => ["despliegue:" + d.id, d.nombre, "Despliegues"])];
}
export const elegirAmbito = (valor, cambiar, todos) => h("select", { "aria-label": "Grupo o despliegue", "data-k": "ambito", onchange: (ev) => cambiar(ev.target.value) }, todos && h("option", { value: "" }, todos),
  ["Grupos", "Despliegues"].map((g) => { const l = ambitos().filter((a) => a[2] === g); return l.length > 0 && h("optgroup", { label: g }, l.map(([v, t]) => h("option", { value: v, selected: v === valor }, t))); }));
let guardado = localStorage.getItem("aula-ambito") || "", tamano = localStorage.getItem("aula-tamano") || "m";
export const fijarAmbito = (a) => { guardado = a; localStorage.setItem("aula-ambito", a); };
function actual() {
  const l = ambitos();
  if (l.some(([v]) => v === guardado)) return guardado;
  const grupos = l.filter((x) => x[2] === "Grupos");
  return guardado === "" && grupos.length === 1 ? grupos[0][0] : "";
}
export const dentro = (a, e) => { const { tipo, valor } = partir(a); return !a || (tipo === "grupo" ? suyos(datos.personas.find((p) => p.id === e.dueno) || e).some((g) => e.categoria + "/" + g === valor) : e.despliegue === valor); };

// Acciones sobre una pantalla
export const mirar = (e) => { location.href = "/consola?id=" + encodeURIComponent(e.id); };
export const escribir = (a_quien, destino) => pedir("Mensaje para " + a_quien, "Aparece encima de su escritorio y al entrar en Pupitre.", [["texto", "Mensaje", { maxlength: 300, autocomplete: "off" }]], "Enviar", async (d) => { await api("mensajes", "POST", { ...destino, texto: d.texto }); avisar("Mensaje enviado."); });
// Buscar y filtrar solo cambia lo que se ve. Se recuerda en esta pestaña, también al volver de una pantalla.
const bloqueado = (e) => datos.bloqueos.some((b) => dentro(b.ambito.tipo + ":" + b.ambito.valor, e));
const ESTADOS_AULA = [["", "Todos", () => true], ["marcha", "En marcha", (e) => VIVO.includes(e.estado)], ["parado", "Parados", (e) => !VIVO.includes(e.estado)],
  ["ayuda", "Piden ayuda", (e) => datos.ayudas.some((x) => x.escritorio === e.id)], ["dentro", "Dentro", (e) => e.estado === "listo" && e.en_uso && !e.oculto],
  ["sin", "Sin abrir", (e) => e.estado === "listo" && !e.en_uso && !e.oculto], ["bloqueo", "Bloqueados", bloqueado]];
const filtro = { texto: "", estado: "" };
try { const x = JSON.parse(sessionStorage.getItem("aula-filtro")); filtro.texto = String(x.texto || "").slice(0, 60); if (ESTADOS_AULA.some(([k]) => k === x.estado)) filtro.estado = x.estado; } catch { /* sin filtro guardado */ }
function filtrar(x) {
  Object.assign(filtro, x);
  try { sessionStorage.setItem("aula-filtro", JSON.stringify(filtro)); } catch { /* sin almacenamiento, no se recuerda */ }
  pintar(true);
}
ganchos.olvidar.push(() => { Object.assign(filtro, { texto: "", estado: "" }); for (const k of ["aula-filtro", "aula-recorrido"]) sessionStorage.removeItem(k); });      // llevan nombres
const filtrando = () => !!(filtro.texto.trim() || filtro.estado);
const coincide = (e) => llano([e.dueno_nombre, e.nombre, e.grupo].join(" ")).includes(llano(filtro.texto.trim()));

// Lo que se ve ahora, en orden: es por donde se pasa con las flechas al verlo en grande.
let enPantalla = [];
function enGrande(e, ancla = "") {
  try { sessionStorage.setItem("aula-recorrido", JSON.stringify(enPantalla.filter((x) => VIVO.includes(x.estado)).map((x) => [x.id, x.dueno_nombre]))); } catch { /* sin almacenamiento, no hay flechas */ }
  location.href = "/consola?id=" + encodeURIComponent(e.id) + "&aula=1" + ancla;
}
// El mensaje a la clase va a todos, salvo que se marque lo contrario.
function mensajeClase(ambito, vistos) {
  const gente = [...new Map(vistos.map((e) => [e.dueno, e])).values()];
  if (!filtrando() || !gente.length) return escribir("toda la clase", { ambito });
  pedir("Mensaje a la clase", "Aparece encima de su escritorio y al entrar en Pupitre. Va a toda la clase, aunque haya un filtro puesto.", [["texto", "Mensaje", { maxlength: 300, autocomplete: "off" }],
    ["solo", gente.length === 1 ? "Enviarlo solo a la persona del filtro" : `Enviarlo solo a las ${gente.length} personas del filtro`, { type: "checkbox" }]], "Enviar", async (d) => {
    if (!d.solo) { await api("mensajes", "POST", { ambito, texto: d.texto }); return avisar("Mensaje enviado a toda la clase."); }
    const r = await Promise.allSettled(gente.map((e) => api("mensajes", "POST", { escritorio: e.id, texto: d.texto }))), mal = r.filter((x) => x.status === "rejected");
    if (mal.length === r.length) throw mal[0].reason;
    avisar(`Mensaje enviado a ${r.length - mal.length} ${r.length - mal.length === 1 ? "persona" : "personas"}.`);
    if (mal.length) avisar("No ha llegado a: " + gente.filter((_, n) => r[n].status === "rejected").map((e) => e.dueno_nombre).join(", "), true);
  });
}
function mostrar(e, a) {
  const { tipo, valor } = partir(a), nombre = ambitos().find(([v]) => v === a)[1], ajena = e.dueno !== yo.id;
  const hazlo = () => intentar(() => api("aula/mostrar", "POST", { ambito: { tipo, valor }, escritorio: e.id }), ajena ? `Mostrando la pantalla de ${e.dueno_nombre}.` : "Mostrando tu pantalla. Ábrela y empieza cuando quieras.");
  if (!ajena) return hazlo();
  confirmar(`Mostrar la pantalla de ${e.dueno_nombre}`, `Toda «${nombre}» verá su pantalla en directo hasta que la quites. ${e.dueno_nombre} recibe un aviso.`, "Mostrar", hazlo);
}

// Fijadas: en directo y arriba. El nodo se conserva entre repintados para no cortar la conexión.
const fijadas = new Map(), TOPE = 8;
function fijar(e) {
  if (fijadas.has(e.id)) { fijadas.get(e.id).parar(); fijadas.delete(e.id); } else if (fijadas.size >= TOPE) return avisar(`Puedes fijar hasta ${TOPE} pantallas a la vez.`, true); else fijadas.set(e.id, verEmision(e.id));
  pintar(true);
}
function limpiar() {
  const fuera = location.hash.slice(1).split("/")[0] !== "aula";
  for (const [id, x] of fijadas) if (fuera || !yo || !datos?.escritorios.some((e) => e.id === id && VIVO.includes(e.estado))) { x.parar(); fijadas.delete(id); }
}
ganchos.datos.push(limpiar);
addEventListener("hashchange", limpiar);

function puesto(e, a, fija) {
  const vivo = VIVO.includes(e.estado), listo = e.estado === "listo", ayuda = datos.ayudas.find((x) => x.escritorio === e.id), controla = e.dentro?.find((x) => ["controlar", "asistente"].includes(x.modo));
  const m = datos.muestras.find((x) => x.escritorio === e.id);
  return h("article", { class: `puesto c${color(e)}${ayuda ? " llama" : ""}${fija ? " fija" : ""}`, "data-id": e.id },
    h("div", { class: "visor" }, fija ? fijadas.get(e.id).nodo : imagen(e), vivo && h("button", { class: "toca", "data-k": "mira" + e.id, "aria-label": "Mirar la pantalla de " + e.dueno_nombre, title: "Mirar", onclick: () => enGrande(e) }),
      (ayuda || m || controla) && h("div", { class: "senales" }, ayuda && h("span", { class: "senal" }, icono("mano"), "Pide ayuda"), m && h("span", { class: "senal" }, icono("mostrar"), "A la vista de todos"), controla && h("span", { class: "senal" }, icono("puntero"), controla.modo === "asistente" ? "IA de " + controla.nombre : controla.nombre))),
    h("div", { class: "nombre" }, h("span", { class: "quien" }, e.dueno_nombre), e.oculto ? h("span", { class: "chapa" }, "Oculto") : !listo ? chapa(e) : h("span", { class: "chapa" + (e.en_uso ? " listo" : ""), title: e.en_uso ? "Tiene su escritorio abierto" : "El escritorio está en marcha, pero no lo tiene abierto" }, e.en_uso ? "Dentro" : "Sin abrir")),
    h("div", { class: "botones" }, vivo ? [redondo("ojo", "Mirar", () => enGrande(e)), redondo("puntero", "Controlar", () => enGrande(e, "#controlar"))] : redondo("iniciar", "Iniciar", () => hacer(e, "encender")),
      listo && [redondo("fijar", fija ? "Dejar de fijar" : "Fijar arriba, en directo", () => fijar(e)), redondo("mostrar", "Mostrar a la clase", () => a ? mostrar(e, a) : avisar("Elige antes un grupo o un despliegue.", true))],
      redondo("mensaje", "Enviar un mensaje", () => escribir(e.dueno_nombre, { escritorio: e.id }))));
}
const porGrupo = (l) => { const g = new Map(); for (const e of l) g.set(e.grupo, [...(g.get(e.grupo) || []), e]); return [...g]; };

// Con las flechas se pasa de una pantalla a otra; Intro la abre.
document.addEventListener("keydown", (ev) => {
  const paso = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -1, ArrowDown: 1 }[ev.key], este = ev.target.closest?.(".puesto button.toca");
  if (!paso || !este || ev.ctrlKey || ev.altKey || ev.metaKey || ev.shiftKey) return;
  const l = [...app.querySelectorAll(".puesto button.toca")], c = (x) => { const r = x.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }, [x0, y0] = c(este);
  let otro = l[l.indexOf(este) + paso];
  if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {      // la más cercana de la fila de arriba o de abajo
    const fila = l.map((b) => [b, ...c(b)]).filter(([, , y]) => (y - y0) * paso > 5);
    otro = fila.sort((a, b) => (a[2] - b[2]) * paso || Math.abs(a[1] - x0) - Math.abs(b[1] - x0))[0]?.[0];
  }
  ev.preventDefault(); if (otro) { otro.focus({ preventScroll: true }); otro.closest(".puesto").scrollIntoView({ block: "nearest" }); }
});

function verAula() {
  const todos = delAlumnado(), a = actual(), l = todos.filter((e) => dentro(a, e)), n = l.filter((e) => e.estado === "listo").length, sin = !a && { disabled: true, title: "Elige antes un grupo o un despliegue" };
  const cabeza = cinta("Aula en vivo", "Todas las pantallas de la clase a la vez");
  if (!todos.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Aquí verás a toda la clase"), h("p", { class: "tenue" }, "Prepara una clase y aparecerán todas sus pantallas a la vez."), boton("clase", "Preparar una clase", null, clase))];
  const { tipo, valor } = a ? partir(a) : {}, bloqueo = datos.bloqueos.find((b) => b.ambito.valor === valor), mios = datos.escritorios.filter((e) => e.dueno === yo.id && e.estado === "listo");
  const buscados = l.filter(coincide), vistos = buscados.filter(ESTADOS_AULA.find(([k]) => k === filtro.estado)[2]);
  const fijas = l.filter((e) => fijadas.has(e.id)), grupos = porGrupo(vistos.filter((e) => !fijadas.has(e.id)));
  enPantalla = [...fijas, ...grupos.flatMap(([, es]) => es)];
  return [cabeza, h("div", { class: "util" }, h("div", { class: "elige" }, elegirAmbito(a, (v) => { fijarAmbito(v || "todo"); pintar(true); }, "Toda mi clase")),
    h("div", { class: "segmentos", role: "group", "aria-label": "Tamaño de las pantallas" }, [["s", "Pequeñas"], ["m", "Medianas"], ["l", "Grandes"]].map(([k, t]) => h("button", { "aria-pressed": String(k === tamano), "aria-label": "Pantallas " + t.toLowerCase(), title: t, "data-k": "t" + k, onclick: () => { tamano = k; localStorage.setItem("aula-tamano", k); pintar(true); } }, k.toUpperCase()))),
    h("span", { class: "tenue" }, `${n} de ${l.length} en marcha`), h("span", { class: "hueco" }),
    bloqueo ? boton("candado", "Soltar", "fuerte", () => intentar(() => api("aula/soltar", "POST", { id: bloqueo.id })), { "data-k": "bloquea" })
      : boton("candado", "Atención", "suave", () => intentar(() => api("aula/bloquear", "POST", { ambito: { tipo, valor } }), "Clase parada: el alumnado ve tu aviso y no puede teclear."), { "data-k": "bloquea", title: "Para el teclado y el ratón de toda la clase", ...sin }),
    mios.length > 1 && a ? h("details", { class: "menu", "data-k": "muestra" }, h("summary", { class: "boton suave" }, icono("mostrar"), "Mostrar mi pantalla", icono("baja")), h("div", {}, mios.map((e) => h("button", { onclick: () => mostrar(e, a) }, e.nombre))))
      : boton("mostrar", "Mostrar mi pantalla", "suave", () => mios[0] ? mostrar(mios[0], a) : avisar("Inicia antes un escritorio tuyo: es el que verá la clase.", true), sin || {}),
    boton("mensaje", "Mensaje", "suave", () => mensajeClase({ tipo, valor }, vistos), sin || {}),
    h("button", { class: "suave cuadro", "aria-label": "Pantalla completa", title: "Pantalla completa", onclick: () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen() }, icono("abrir"))),
  h("div", { class: "util filtro-aula" }, h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": "Buscar en el aula", placeholder: "Buscar", maxlength: 60, "data-k": "busca", value: filtro.texto, oninput: (ev) => filtrar({ texto: ev.target.value }) }), !filtro.texto && h("kbd", { "aria-hidden": "true" }, "/")),
    h("div", { class: "estados", role: "group", "aria-label": "Filtrar por estado" }, ESTADOS_AULA.map(([k, t, f]) => (k !== "bloqueo" || datos.bloqueos.length || filtro.estado === k) && h("button", { "aria-pressed": String(k === filtro.estado), "data-k": "q" + k, onclick: () => filtrar({ estado: k }) }, t, " ", h("small", {}, String(buscados.filter(f).length)))))),
  filtrando() && h("p", { class: "nota filtrado", role: "status" }, h("strong", {}, `${vistos.length === 1 ? "Se ve" : "Se ven"} ${vistos.length} de ${l.length}.`), " El filtro solo cambia lo que ves: Atención, Mensaje y Mostrar mi pantalla van a toda la clase. ", h("button", { class: "suave", onclick: () => filtrar({ texto: "", estado: "" }) }, "Quitar filtro")),
  h("p", { class: "nota guia" }, "Al entrar en una pantalla solo miras. El alumnado sabe siempre que puedes verla, y ve tu nombre mientras estás dentro."),
  fijas.length > 0 && h("section", { class: "grupo", "data-id": "fijadas" }, h("div", { class: "titular" }, h("h2", { class: "llano" }, "Fijadas")), h("div", { class: "aula t-l" }, fijas.map((e) => puesto(e, a, true)))),
  !vistos.length && filtrando() && h("div", { class: "caja vacio" }, h("h2", {}, filtro.estado === "ayuda" && !filtro.texto.trim() ? "Nadie pide ayuda" : "Nada coincide"), h("p", { class: "tenue" }, "Prueba con otro nombre o quita el filtro."), h("button", { class: "suave", onclick: () => filtrar({ texto: "", estado: "" }) }, "Ver todas las pantallas")),
  grupos.map(([g, es]) => h("section", { class: `grupo c${color(es[0])}`, "data-id": g }, h("div", { class: "titular" }, h("h2", {}, g || "Sin grupo")), h("div", { class: "aula t-" + tamano }, es.map((e) => puesto(e, a)))))];
}

// Encima de cualquier vista: lo que no se puede olvidar
const hace = (t) => { const m = Math.floor((Date.now() / 1000 - t) / 60); return m < 1 ? "ahora mismo" : m < 60 ? `hace ${m} min` : `hace ${Math.floor(m / 60)} h`; };
ganchos.encima.push(() => {
  if (!alMenos("docente") || !datos.ayudas) return [];
  const quien = (x) => x.persona === yo.id ? "" : ` (${x.de})`;
  return [datos.bloqueos.map((b) => h("div", { class: "nota franjas", "data-id": "bloqueo" + b.id }, icono("candado"), h("span", { class: "hueco" }, h("strong", {}, `«${b.ambito.nombre}» está parada`), `${quien(b)}: el alumnado no puede usar el teclado ni el ratón.`), h("button", { class: "suave", onclick: () => intentar(() => api("aula/soltar", "POST", { id: b.id })) }, "Soltar la clase"))),
    datos.muestras.map((m) => h("div", { class: "nota franjas", "data-id": "muestra" + m.id }, icono("mostrar"), h("span", { class: "hueco" }, h("strong", {}, m.ajena ? `Se está mostrando la pantalla de ${m.titular}` : `Se está mostrando la pantalla de ${m.persona === yo.id ? "tu escritorio" : m.titular}`), ` a «${m.ambito.nombre}»${quien(m)}.`),
      !m.ajena && m.persona === yo.id && h("button", { class: "suave", onclick: () => abrir({ id: m.escritorio }) }, "Abrir mi escritorio"), h("button", { class: "suave", onclick: () => intentar(() => api("aula/no-mostrar", "POST", { id: m.id })) }, "Dejar de mostrar"))),
    datos.ayudas.length > 0 && h("section", { class: "caja cola", "aria-label": "Peticiones de ayuda" }, h("h2", {}, icono("mano"), datos.ayudas.length === 1 ? "Una persona pide ayuda" : `${datos.ayudas.length} personas piden ayuda`),
      h("ol", {}, datos.ayudas.map((x) => h("li", { "data-id": x.id }, h("strong", {}, x.nombre), h("span", { class: "tenue" }, [x.grupo, hace(x.cuando)].filter(Boolean).join(" · ")), h("span", { class: "hueco" }),
        VIVO.includes(x.estado) && h("button", { onclick: () => mirar({ id: x.escritorio }) }, "Ver su pantalla"), h("button", { class: "suave", onclick: () => intentar(() => api(`ayuda/${x.id}/atendida`, "POST")) }, "Atendida")))))];
});
// Alumnado: mensajes y pantalla mostrada, también fuera de la consola
ganchos.encima.push(() => {
  if (yo.rol !== "alumno") return [];
  const m = datos.muestra;
  return [m && h("div", { class: "nota franjas" }, icono("mostrar"), h("span", { class: "hueco" }, m.ajena ? `${m.de} está mostrando la pantalla de ${m.titular}.` : `${m.de} está mostrando su pantalla.`), h("button", { class: "suave", onclick: () => {
    const v = verEmision(m.escritorio), d = dialogo(m.ajena ? "Pantalla de " + m.titular : "Pantalla de " + m.de, h("div", { class: "ventana" }, v.nodo), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
    d.classList.add("ancho"); d.addEventListener("close", () => v.parar());
  } }, "Verla")), datos.mensajes.map((x) => h("div", { class: "nota guia franjas", "data-id": "mensaje" + x.id }, icono("mensaje"), h("span", { class: "hueco" }, h("strong", {}, x.de + ": "), x.texto), h("button", { class: "suave", onclick: () => intentar(() => api("mensajes/leidos", "POST", { ids: [x.id] })) }, "Entendido")))];
});

// Asistencia
let lista = null, pide = null;
const hora = (t) => t ? new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" }) : "–";
const rato = (s) => s < 60 ? (s ? "menos de 1 min" : "–") : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min`;
// Una hoja de cálculo ejecutaría lo que empiece por estos signos.
export const csv = (filas) => "\ufeff" + filas.map((f) => f.map((c) => { let t = String(c ?? ""); if (/^[=+\-@\t\r]/.test(t)) t = "'" + t; return /[;"\n\r]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; }).join(";")).join("\r\n");
function verAsistencia() {
  const ahora = new Date(), dos = (n) => String(n).padStart(2, "0"), l = ambitos();
  pide ||= { ambito: actual() || l[0]?.[0] || "", dia: `${ahora.getFullYear()}-${dos(ahora.getMonth() + 1)}-${dos(ahora.getDate())}`, desde: dos(Math.max(0, ahora.getHours() - 1)) + ":00", hasta: dos(Math.min(23, ahora.getHours() + 1)) + ":00" };
  const cabeza = cinta("Asistencia", "Quién ha tenido abierto su escritorio, y cuánto rato");
  if (!l.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Aún no hay grupos"), h("p", { class: "tenue" }, "Prepara una clase y aquí verás quién se conecta."))];
  const dato = (k) => ({ value: pide[k], "data-k": "a" + k, onchange: (ev) => { pide[k] = ev.target.value; } });
  const buscar = () => intentar(async () => {
    const t = (x) => new Date(`${pide.dia}T${x}`).getTime() / 1000, { tipo, valor } = partir(pide.ambito);
    lista = await api("asistencia?" + new URLSearchParams({ desde: t(pide.desde), hasta: t(pide.hasta), tipo, valor })); Object.assign(lista, { dia: pide.dia, desde: pide.desde, hasta: pide.hasta }); pintar(true);
  });
  const vinieron = lista?.filas.filter((f) => f.entrada).length;
  return [cabeza, h("form", { class: "util franja-horaria", "data-sin-borrador": true, onsubmit: (ev) => { ev.preventDefault(); buscar(); } }, h("div", {}, h("label", {}, "Grupo o despliegue"), elegirAmbito(pide.ambito, (v) => { pide.ambito = v; })),
    h("div", {}, h("label", { for: "a-dia" }, "Día"), h("input", { id: "a-dia", type: "date", required: true, ...dato("dia") })), h("div", {}, h("label", { for: "a-de" }, "Desde"), h("input", { id: "a-de", type: "time", required: true, ...dato("desde") })), h("div", {}, h("label", { for: "a-a" }, "Hasta"), h("input", { id: "a-a", type: "time", required: true, ...dato("hasta") })),
    h("button", { type: "submit" }, "Ver asistencia")),
  lista ? [h("div", { class: "titular" }, h("div", {}, h("h2", {}, lista.nombre), h("span", { class: "tenue" }, `${vinieron} de ${lista.filas.length} se conectaron el ${new Date(lista.dia + "T12:00").toLocaleDateString("es-ES")} de ${lista.desde} a ${lista.hasta}`)),
    boton("bajar", "Descargar CSV", "suave", () => descargar(`Asistencia ${lista.nombre} ${lista.dia}.csv`.replace(/[\\/:*?"<>|]/g, "-"), csv([["Nombre", "Usuario", "Grupo", "Día", "Entrada", "Última vez", "Minutos"], ...lista.filas.map((f) => [f.nombre, f.usuario, f.grupo, lista.dia, f.entrada ? hora(f.entrada) : "", f.salida ? hora(f.salida) : "", Math.round(f.segundos / 60)])])))),
  cuadro(["Nombre", "Usuario", "Entrada", "Última vez", "Rato", ""], lista.filas.map((f) => [h("strong", {}, f.nombre), h("code", {}, f.usuario), hora(f.entrada), hora(f.salida), rato(f.segundos), h("span", { class: "chapa " + (f.entrada ? "listo" : "error") }, f.entrada ? "Se conectó" : "No se conectó")])),
  h("p", { class: "tenue" }, "Solo cuenta el escritorio abierto en el navegador. Los datos se guardan un año.")]
    : h("p", { class: "nota guia" }, "Elige el grupo y la franja de la clase.")];
}

ganchos.vistas.push({ id: "aula", titulo: "Aula en vivo", ver: verAula, icono: "aula", rol: "docente", seccion: "Docencia", orden: 10 },
  { id: "asistencia", titulo: "Asistencia", ver: verAsistencia, icono: "asistencia", rol: "docente", seccion: "Docencia", orden: 18 });
