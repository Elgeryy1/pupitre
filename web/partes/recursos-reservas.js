import { alMenos, api, avisar, boton, cinta, compartir, confirmar, cuadro, datos, dialogo, formulario, ganchos, gb, h, intentar, menuDe, nombreGrupo, pedir, pintar, refrescar, vacio, yo } from "../nucleo.js";
import { colorDe } from "../dibujos.js";
import { cabe, olvidar } from "./recursos-cabe.js";
import { editar, enganchar, guardado, pendiente, vista as vistaDe } from "./recursos-mover.js";
// Calendario de reservas, recursos, reglas y horarios.
const DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"], ALTO = 46;
const mas = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const hoy = () => new Date(new Date().setHours(0, 0, 0, 0)), lunes = (d) => mas(d, -((d.getDay() + 6) % 7));
const dos = (n) => String(n).padStart(2, "0"), fecha = (d) => `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}`, reloj = (d) => `${dos(d.getHours())}:${dos(d.getMinutes())}`;
const en = (t) => new Date(t * 1000), corto = (d, o = { day: "numeric", month: "short" }) => d.toLocaleDateString("es-ES", o);
let dia = hoy(), modo = "", recurso = "", lista = null, info = null, pedida = "";
export const cantidad = (r, n) => r === "memoria" ? gb(n) : n === 1 ? "1 unidad" : `${n} unidades`;
// Grupos que lleva quien ha entrado: [«categoria/grupo», texto, escritorios]
export function grupos() {
  return (datos.grupos || []).map((g) => [g.clave, nombreGrupo(g), datos.escritorios.filter((e) => g.alumnado.includes(e.dueno)).length]).sort((a, b) => a[1].localeCompare(b[1], "es"));
}

async function cargar(forzar) {
  const estrecho = innerWidth < 760; modo ||= estrecho ? "dia" : "semana";
  if (!datos.reservables.some((r) => r.id === recurso)) recurso = datos.reservables[0]?.id || "";
  if (!recurso) return;
  const i = modo === "dia" ? dia : lunes(dia), clave = [recurso, modo, fecha(i)].join(), ruta = `reservas?recurso=${recurso}&desde=${i.getTime() / 1000}&hasta=${mas(i, modo === "dia" ? 1 : 7).getTime() / 1000}`;
  if (!forzar && clave === pedida) return;
  pedida = clave;
  try { const [l, r] = await Promise.all([api(ruta), api("recursos")]); if (pedida === clave) { lista = l; info = r; pintar(true); } } catch (e) { avisar(e.message, true); }
}
const recargar = () => { olvidar(); return cargar(true); };
// Tras cambiar una, el calendario va a donde ha quedado.
const irA = (f) => { if (f) dia = new Date(f + "T00:00"); recargar(); };
guardado(recargar);

// Reservas que coinciden, una al lado de otra
function carriles(l) {
  const res = []; let grupo = [], fin = 0;
  const cerrar = () => { const n = Math.max(0, ...grupo.map((x) => x.carril + 1)); grupo.forEach((x) => { x.de = n; }); res.push(...grupo); grupo = []; };
  for (const x of l) {
    if (x.i >= fin) { cerrar(); fin = 0; }
    const usados = grupo.filter((y) => y.f > x.i).map((y) => y.carril); let c = 0; while (usados.includes(c)) c++;
    grupo.push({ ...x, carril: c }); fin = Math.max(fin, x.f);
  }
  cerrar(); return res;
}
const poner = (e, s) => { for (const [k, v] of Object.entries(s)) e.style.setProperty(k, v); return e; };      // la CSP no deja escribir style=""

function columna(d, h0, h1) {
  const a = d.getTime() / 1000, suyas = lista.reservas.map(vistaDe).filter((x) => x.fin > a && x.inicio < a + 86400), alto = (h1 - h0) * ALTO;
  const y = (t) => Math.min(alto, Math.max(0, (en(t).getHours() + en(t).getMinutes() / 60 - h0) * ALTO)), fin = (t) => t >= mas(d, 1).getTime() / 1000 ? alto : y(t);
  const capa = h("div", { class: "cal-dia" + (+d === +hoy() ? " hoy" : ""), onclick: (ev) => {
    if (ev.target !== ev.currentTarget && !ev.target.classList.contains("cal-lleno")) return;
    const m = Math.floor((ev.clientY - ev.currentTarget.getBoundingClientRect().top) / ALTO * 2) * 30 + h0 * 60, x = new Date(d); x.setMinutes(m);
    if (x > new Date(Date.now() - 1800000)) reservar({ inicio: x });
  } });
  poner(capa, { height: alto + "px" });
  capa.dataset.horas = h1 - h0;
  if (d < hoy()) capa.classList.add("pasado");
  for (let m = h0 * 2; m < h1 * 2; m++) {           // tramos sin sitio
    const t = a + m * 1800, usado = suyas.filter((x) => x.inicio <= t && x.fin > t).reduce((s, x) => s + x.unidades, 0);
    if (usado >= lista.capacidad) capa.append(poner(h("div", { class: "cal-lleno", title: "Completo" }), { top: (m / 2 - h0) * ALTO + "px", height: ALTO / 2 + "px" }));
  }
  for (const x of carriles(suyas.map((r) => ({ r, i: Math.max(r.inicio, a), f: r.fin })))) {
    const arriba = r0(y(x.i)), largo = Math.max(20, fin(x.r.fin) - arriba - 2), r = x.r;
    capa.append(enganchar(poner(h("button", { class: `cal-reserva ${r.titulo === "Ocupado" && !r.puedo ? "ajena" : "c" + (r.mia ? 0 : colorDe(r.titulo + r.para))}`, "data-k": "res-" + r.id, "aria-label": `${r.titulo}, ${corto(en(r.inicio), { weekday: "long", day: "numeric", month: "long" })} de ${reloj(en(r.inicio))} a ${reloj(en(r.fin))}`, onclick: () => detalle(r.original || r) },
      h("strong", {}, r.titulo), largo > 34 && h("span", {}, `${reloj(en(r.inicio))}–${reloj(en(r.fin))}`), largo > 56 && h("span", {}, r.para && r.para !== r.titulo ? `${r.para} · ${cantidad(recurso, r.unidades)}` : cantidad(recurso, r.unidades))),
    { top: arriba + "px", height: largo + "px", left: `calc(${100 * x.carril / x.de}% + 2px)`, width: `calc(${100 / x.de}% - 4px)` }), r, x.r.fin <= a + 86400));
  }
  if (+d === +hoy()) { const m = new Date(), p = (m.getHours() + m.getMinutes() / 60 - h0) * ALTO; if (p > 0 && p < alto) capa.append(poner(h("div", { class: "cal-ahora" }), { top: p + "px" })); }
  return capa;
}
const r0 = Math.round;

function calendario() {
  const dias = modo === "dia" ? [dia] : [...Array(7).keys()].map((n) => mas(lunes(dia), n));
  const horas = lista.reservas.flatMap((x) => [en(x.inicio).getHours(), en(x.fin).getMinutes() ? en(x.fin).getHours() + 1 : en(x.fin).getHours() || 24]);
  const h0 = Math.min(8, ...horas), h1 = Math.max(21, ...horas), regla = h("div", { class: "cal-horas" }, [...Array(h1 - h0).keys()].map((n) => h("span", {}, `${h0 + n}:00`)));
  return h("div", { class: "cal" + (modo === "dia" ? " uno" : "") },
    h("div", { class: "cal-cabeza" }, h("span"), dias.map((d) => h("button", { class: "limpio" + (+d === +hoy() ? " hoy" : ""), onclick: () => { modo = modo === "dia" ? "semana" : "dia"; dia = d; cargar(); } }, h("small", {}, DIAS[(d.getDay() + 6) % 7]), h("strong", {}, corto(d))))),
    h("div", { class: "cal-cuerpo" }, regla, dias.map((d) => columna(d, h0, h1))));
}

function detalle(r) {
  const dato = (k, v) => v && h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v)), i = en(r.inicio);
  const anular = (serie) => { d.close(); intentar(() => api(`reservas/${r.id}${serie ? "?serie=1" : ""}`, "DELETE"), "Reserva anulada.").then(recargar); };
  const d = dialogo(r.titulo, h("dl", {}, dato("Cuándo", `${corto(i, { weekday: "long", day: "numeric", month: "long" })}, de ${reloj(i)} a ${reloj(en(r.fin))}`), dato("Para", r.para), dato("La hizo", r.de), dato("Aparta", cantidad(recurso, r.unidades))),
    r.puedo && r.inicio * 1000 < Date.now() && r.fin * 1000 > Date.now() && h("p", { class: "nota" }, "Ya ha empezado. Si la anulas, lo que esté en marcha gracias a ella puede pararse."),
    h("div", { class: "fila pie" }, r.puedo && r.fin * 1000 > Date.now() && [h("button", { onclick: () => { d.close(); editar(r, irA); } }, "Cambiar"), r.serie > 1 && h("button", { class: "peligro", onclick: () => anular(true) }, "Anular esta y las siguientes"), h("button", { class: "peligro", onclick: () => anular(false) }, "Anular la reserva")], h("button", { class: "suave", onclick: () => d.close() }, "Cerrar")));
}

// Arranque por tandas: de pocos en pocos, para que no empiecen todos a la vez.
const TANDAS = [["0", "Por tandas, a su hora"], ...[5, 10, 15].map((n) => [String(n), `Por tandas, ${n} minutos antes`])];

// Nueva reserva. «previo»: { inicio, escritorio, recurso }
export function reservar(previo = {}) {
  const i = previo.inicio || new Date(Math.ceil(Date.now() / 1800000) * 1800000), gs = alMenos("docente") ? grupos() : [];
  const despliegues = alMenos("docente") ? datos.despliegues || [] : [];
  const para = [...gs.map(([k, t]) => ["g:" + k, "Grupo " + t]), ...despliegues.map((x) => ["d:" + x.id, "Despliegue " + x.nombre]), ...datos.escritorios.map((e) => ["e:" + e.id, e.dueno === yo.id ? e.nombre : `${e.nombre}, de ${e.dueno_nombre}`])];
  if (!para.length) return avisar("No tienes escritorios para los que reservar.", true);
  const fin = new Date(+i + 3600000), r = previo.recurso || recurso || datos.reservables[0].id;
  const enviar = async (v) => {
    const [t, ...o] = v.para.split(":"), c = { recurso: v.recurso, titulo: v.titulo || (t === "g" ? gs.find((g) => g[0] === o.join(":"))[1] : t === "d" ? despliegues.find((x) => x.id === o.join(":")).nombre : ""), ambito: { g: "grupo", d: "despliegue", e: "escritorio" }[t], objeto: o.join(":"), fecha: v.fecha, desde: v.desde, hasta: v.hasta, semanas: +v.semanas, puestos: +v.puestos, ram: +v.ram, sitio: !!v.sitio };
    if (t === "g" && v.recurso === "memoria" && v.antes !== "") c.antes = +v.antes;
    const hecho = (x) => { d.close(); avisar(x.hechas > 1 ? `Reservado durante ${x.hechas} semanas.` : "Reserva hecha."); dia = new Date(v.fecha + "T00:00"); recurso = v.recurso; refrescar(); recargar(); };
    const x = await api("reservas", "POST", c);
    if (!x.sustituye) return hecho(x);
    confirmar("Hay otras reservas a esa hora", `Para hacer sitio se anularía: ${x.sustituye.join("; ")}. Tienen menos prioridad que la tuya, y se avisará a quien las hizo.`, "Anular esas y reservar", async () => { try { hecho(await api("reservas", "POST", { ...c, sustituir: true })); } catch (e) { avisar(e.message, true); } });
  };
  const f = formulario([
    ["recurso", "Qué", { opciones: datos.reservables.map((x) => [x.id, x.nombre]), value: r }], ["para", "Para", { opciones: para, value: previo.escritorio ? "e:" + previo.escritorio : para[0][0] }],
    [["puestos", "Escritorios a la vez", { type: "number", min: 1, max: 500 }], ["ram", "Memoria de cada uno", { opciones: datos.rams.map((x) => [String(x), gb(x)]), value: "2048" }]],
    ["fecha", "Día", { type: "date", value: fecha(i), min: fecha(new Date()) }], [["desde", "Desde", { type: "time", value: reloj(i), step: 300 }], ["hasta", "Hasta", { type: "time", value: reloj(fin), step: 300 }]],
    ["antes", "Iniciar los escritorios", { opciones: [["", "No iniciarlos"], ...TANDAS], required: false }],
    ["semanas", "Repetir", { opciones: [["1", "Solo ese día"], ...[2, 4, 8, 12, 20, 36].map((n) => [String(n), `Cada semana, ${n} semanas`])] }], ["titulo", "Título", { maxlength: 60, required: false, placeholder: "Por ejemplo, Redes con 1A" }],
    ...(alMenos("gestor") ? [["sitio", "Si falta memoria al empezar, parar escritorios de otros que nadie esté mirando", { type: "checkbox" }]] : [])], "Reservar", enviar, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const c = (n) => f.elements[n], caja = (n) => c(n).closest(".dos, .casilla, form > div");
  const ajustar = () => {
    const g = c("para").value.startsWith("g:"), memoria = c("recurso").value === "memoria";
    caja("puestos").hidden = !g; c("puestos").required = g; c("ram").parentElement.hidden = !memoria || c("para").value.startsWith("d:"); caja("antes").hidden = !g || !memoria; if (c("sitio")) caja("sitio").hidden = !memoria;
  };
  // Lo normal es que quepa la clase entera, con la memoria que tienen sus escritorios.
  const contar = () => {
    if (!c("para").value.startsWith("g:")) return;
    const k = c("para").value.slice(2), suyos = datos.personas.filter((p) => p.rol === "alumno" && p.categoria + "/" + p.grupo === k).map((p) => p.id), ram = Math.max(0, ...datos.escritorios.filter((e) => suyos.includes(e.dueno)).map((e) => e.ram));
    c("puestos").value = gs.find((x) => x[0] === k)?.[2] || 20; if (ram) c("ram").value = String(datos.rams.find((x) => x >= ram) || 2048);
  };
  c("recurso").addEventListener("change", ajustar); c("para").addEventListener("change", () => { contar(); ajustar(); });
  c("desde").addEventListener("change", () => { if (c("hasta").value <= c("desde").value) { const x = new Date(`2000-01-01T${c("desde").value}`); x.setHours(x.getHours() + 1); c("hasta").value = reloj(x); } });
  contar(); ajustar();
  const d = dialogo("Reservar", f);
}

function ver() {
  cargar();
  const actual = info?.recursos.find((x) => x.id === recurso), regla = info?.regla, i = modo === "dia" ? dia : lunes(dia);
  const cabeza = cinta("Reservas", "Aparta memoria o recursos para una clase a una hora");
  if (!recurso) return [cabeza, alMenos("docente") && cabe(), vacio("No hay nada que reservar", alMenos("admin") ? "Activa un recurso para empezar." : "Quien administra el portal decide qué se puede reservar."), alMenos("admin") && h("div", { class: "fila centro" }, h("button", { class: "suave", onclick: verRecursos }, "Recursos"))];
  const paso = modo === "dia" ? 1 : 7;
  return [cabeza, alMenos("docente") && cabe(), h("div", { class: "util" }, datos.reservables.length > 1 && h("select", { class: "cal-que", "aria-label": "Recurso", "data-k": "cal-que", onchange: (ev) => { recurso = ev.target.value; cargar(); } }, datos.reservables.map((x) => h("option", { value: x.id, selected: x.id === recurso }, x.nombre))),
    h("div", { class: "fila cal-mueve" }, h("button", { class: "suave", "data-k": "cal-antes", "aria-label": "Anterior", onclick: () => { dia = mas(dia, -paso); cargar(); } }, "‹"), h("button", { class: "suave", "data-k": "cal-hoy", onclick: () => { dia = hoy(); cargar(); } }, "Hoy"), h("button", { class: "suave", "data-k": "cal-sig", "aria-label": "Siguiente", onclick: () => { dia = mas(dia, paso); cargar(); } }, "›")),
    h("strong", { class: "cal-titulo" }, modo === "dia" ? corto(i, { weekday: "long", day: "numeric", month: "long" }) : `${corto(i)} – ${corto(mas(i, 6), { day: "numeric", month: "short", year: "numeric" })}`), h("span", { class: "hueco" }),
    h("div", { class: "fila cal-modo", role: "group", "aria-label": "Vista" }, [["semana", "Semana"], ["dia", "Día"]].map(([k, t]) => h("button", { class: modo === k ? null : "suave", "aria-pressed": String(modo === k), "data-k": "cal-" + k, onclick: () => { modo = k; cargar(); } }, t))),
    boton("mas", "Reservar", null, () => reservar()), alMenos("admin") && h("div", { class: "claro" }, menuDe("cal", [["Recursos", verRecursos], ["Reglas", verReglas]]))),
  actual && h("p", { class: "tenue cal-nota" }, `${actual.detalle} Hay ${cantidad(recurso, actual.unidades)} en total.`,
    regla && ` Puedes reservar ${regla.duracion ? `hasta ${minutos(regla.duracion)} seguidas` : "el tiempo que quieras"}${regla.antelacion ? `, con ${minutos(regla.antelacion)} de antelación` : ""}${regla.maximo ? ` y tener ${regla.maximo} pendientes` : ""}.`),
  pendiente(), lista && pedida.startsWith(recurso + ",") ? calendario() : h("p", { class: "cargando" }, "Cargando…")];
}

// Administración de recursos y reglas
const conQuien = (l) => l.length ? l.length === 1 && l[0].con === "todos" ? "Todo el mundo" : l.map((x) => x.con === "rol" ? { alumno: "alumnado", docente: "docentes", gestor: "gestión", admin: "administración" }[x.valor] : x.con === "persona" ? datos.personas.find((p) => p.id === +x.valor)?.nombre || "una persona" : x.con === "categoria" ? datos.categorias.find((c) => c.id === x.valor)?.nombre || x.valor : x.con === "todos" ? "todo el mundo" : x.valor.split("/").pop()).join(", ") : "Solo administración";
async function verRecursos() {
  let l; try { l = (await api("recursos")).recursos; } catch (e) { return avisar(e.message, true); }
  const otra = (f) => async () => { d.close(); await f(); };
  const campos = (x = {}) => [["nombre", "Nombre", { maxlength: 40, value: x.nombre || "" }], ["detalle", "Descripción", { maxlength: 140, required: false, value: x.detalle || "" }],
    ...(x.id === "memoria" ? [] : x.id === "tarjeta" ? [["obligatoria", "Hace falta reserva para iniciar", { type: "checkbox", checked: !!x.obligatoria }]] : [["unidades", "Unidades", { type: "number", min: 1, max: 1000, value: x.unidades || 1, ayuda: x.id === "grafica" ? "Cuántos escritorios dibujan en 3D a la vez." : "Cuántos escritorios lo pueden usar a la vez." }], ["obligatoria", "Hace falta reserva para iniciar", { type: "checkbox", checked: x.id ? !!x.obligatoria : true }]]), ["activo", "Activado", { type: "checkbox", checked: x.id ? !!x.activo : true }]];
  const guardar = (x) => async (v) => { await api("recursos" + (x ? "/" + x.id : ""), "POST", { ...v, unidades: +v.unidades || 0 }); avisar("Recurso guardado."); setTimeout(verRecursos, 50); recargar(); };
  const d = dialogo("Recursos", h("p", { class: "tenue" }, "Lo que se puede reservar. Sirve para la memoria, la aceleración 3D y también para licencias de programas."),
    cuadro(["Recurso", "Unidades", "Quién lo usa", ""], l.map((x) => [h("div", {}, h("strong", {}, x.nombre), h("div", { class: "tenue" }, x.activo ? `${cantidad(x.id, x.en_uso)} en uso` : x.se_puede ? "Desactivado" : "Este servidor no puede")), cantidad(x.id, x.unidades), conQuien(x.compartida),
      h("td", { class: "fin" }, menuDe("rec" + x.id, [["Editar", otra(() => pedir(x.nombre, x.id === "grafica" ? "Las máquinas que la usen dibujan con la gráfica del servidor. Actívala solo si confías en quien las va a usar." : null, campos(x), "Guardar", guardar(x)))],
        ["Compartir", otra(() => compartir(`Quién puede usar «${x.nombre}»`, x.compartida, (con) => api("recursos/" + x.id, "POST", { ...x, obligatoria: !!x.obligatoria, activo: !!x.activo, con })))],
        !["memoria", "grafica", "tarjeta"].includes(x.id) && ["Eliminar", otra(() => confirmar(`Eliminar «${x.nombre}»`, "Se anulan también todas sus reservas.", "Eliminar", () => intentar(() => api("recursos/" + x.id, "DELETE")).then(recargar))), 1]]))])),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: otra(() => pedir("Nuevo recurso", null, campos(), "Crear", guardar())) }, "Nuevo recurso"), h("button", { onclick: () => d.close() }, "Cerrar")));
}
const minutos = (m) => m % 60 || !m ? `${m} min` : `${m / 60} h`;
const limites = (x) => [x.duracion && `Hasta ${minutos(x.duracion)}`, x.antelacion && `${minutos(x.antelacion)} de antelación`, x.maximo && `${x.maximo} pendientes`].filter(Boolean).join(", ") || "Ninguno";
async function verReglas() {
  let l; try { l = await api("reglas"); } catch (e) { return avisar(e.message, true); }
  const otra = (f) => async () => { d.close(); await f(); }, num = (v) => ({ ...v, ...Object.fromEntries(["prioridad", "antelacion", "duracion", "maximo"].map((k) => [k, Math.round(+v[k])])) });
  const campos = (x = { prioridad: 50, antelacion: 0, duracion: 120, maximo: 5 }) => [["nombre", "Nombre", { maxlength: 40, value: x.nombre || "" }], [["prioridad", "Prioridad", { type: "number", min: 0, max: 1000, value: x.prioridad, ayuda: "Una más alta puede ocupar el sitio de otra más baja." }], ["antelacion", "Antelación, en minutos", { type: "number", min: 0, max: 43200, value: x.antelacion }]],
    [["duracion", "Duración máxima, en minutos", { type: "number", min: 0, max: 10080, value: x.duracion, ayuda: "0 es sin límite." }], ["maximo", "Reservas pendientes a la vez", { type: "number", min: 0, max: 1000, value: x.maximo, ayuda: "0 es sin límite." }]]];
  const guardar = (x) => async (v) => { await api("reglas" + (x ? "/" + x.id : ""), "POST", num(v)); avisar(x ? "Regla guardada." : "Regla creada. Ahora di a quién se aplica."); setTimeout(verReglas, 50); };
  const d = dialogo("Reglas de reserva", h("p", { class: "tenue" }, "A cada persona se le aplica la suya; si no tiene, la de su grupo, la de su categoría o la de su tipo de cuenta."),
    cuadro(["Regla", "Prioridad", "Límites", ""], l.map((x) => [h("div", {}, h("strong", {}, x.nombre), h("div", { class: "tenue" }, conQuien(x.compartida))), String(x.prioridad), limites(x),
      h("td", { class: "fin" }, menuDe("reg" + x.id, [["Editar", otra(() => pedir("Editar la regla", null, campos(x), "Guardar", guardar(x)))], ["Elegir a quién se aplica", otra(() => compartir(`A quién se aplica «${x.nombre}»`, x.compartida, (con) => api("reglas/" + x.id, "POST", { ...x, con })))],
        ["Eliminar", otra(() => confirmar(`Eliminar «${x.nombre}»`, "A quienes la tenían se les aplicará la siguiente que les toque.", "Eliminar", () => intentar(() => api("reglas/" + x.id, "DELETE")))), 1]]))])),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: otra(() => pedir("Nueva regla", null, campos(), "Crear", guardar())) }, "Nueva regla"), h("button", { onclick: () => d.close() }, "Cerrar")));
}

// Horarios de encendido y apagado
let horarios = null;
const leerHorarios = async () => { try { horarios = await api("horarios"); pintar(true); } catch (e) { avisar(e.message, true); } };
function editarHorario(x) {
  const gs = grupos(), para = [...gs.map(([k, t]) => ["grupo:" + k, "Grupo " + t]), ...(datos.despliegues || []).map((d) => ["despliegue:" + d.id, "Despliegue " + d.nombre]), ...datos.escritorios.map((e) => ["escritorio:" + e.id, e.dueno === yo.id ? e.nombre : `${e.nombre}, de ${e.dueno_nombre}`])];
  if (!para.length) return avisar("Primero hace falta un grupo o un escritorio.", true);
  const semana = h("fieldset", { class: "semana" }, h("legend", {}, "Días"), DIAS.map((t, n) => h("label", {}, h("input", { type: "checkbox", checked: (x ? x.dias : "01234").includes(n), "data-dia": n }), h("span", { title: t }, t.slice(0, 1) === "M" && n === 2 ? "X" : t.slice(0, 1)))));
  const f = formulario([["nombre", "Nombre", { maxlength: 40, value: x?.nombre || "", placeholder: "Por ejemplo, Clase de la mañana" }], ["para", "Para", { opciones: para, value: x ? x.ambito + ":" + x.objeto : para[0][0] }],
    [["encender", "Iniciar a las", { type: "time", required: false, value: x?.encender || "" }], ["apagar", "Parar a las", { type: "time", required: false, value: x?.apagar || "" }]], ["antes", "Cómo se inician", { opciones: [["", "Todos a la vez, a su hora"], ...TANDAS], value: String(x?.antes ?? ""), required: false }], ["activo", "Activado", { type: "checkbox", checked: x ? !!x.activo : true }]], "Guardar", async (v) => {
    const [ambito, ...o] = v.para.split(":");
    await api("horarios" + (x ? "/" + x.id : ""), "POST", { nombre: v.nombre, ambito, objeto: o.join(":"), dias: [...semana.querySelectorAll("input")].filter((i) => i.checked).map((i) => +i.dataset.dia), encender: v.encender, apagar: v.apagar, antes: v.antes === "" ? null : +v.antes, activo: v.activo });
    d.close(); avisar("Horario guardado."); leerHorarios();
  }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  f.children[1].after(semana);
  const d = dialogo(x ? "Editar el horario" : "Nuevo horario", h("p", { class: "tenue" }, "Diez minutos antes de parar se avisa a quien esté trabajando."), f);
}
export const saltar = (id, si = true) => intentar(() => api(`horarios/${id}/saltar`, "POST", { saltar: si }), si ? "Hoy no se hará." : "Hoy vuelve a contar.").then(() => horarios && leerHorarios());
async function pasarHorario(x) {
  const l = await intentar(() => api("docentes"));
  if (!l) return;
  if (!l.length) return avisar("No hay más docentes en tu categoría.", true);
  pedir(`Pasar «${x.nombre}»`, "Elige a quien lleve ahora ese grupo. El horario seguirá funcionando en su nombre.", [["persona", "Docente", { opciones: l.map((p) => [String(p.id), p.nombre]) }]], "Pasar", async (v) => { await api(`horarios/${x.id}/dueno`, "POST", { persona: +v.persona }); avisar("Horario pasado."); leerHorarios(); });
}
const deQuien = (x) => x.ambito === "despliegue" ? (datos.despliegues || []).find((d) => d.id === x.objeto)?.nombre || "Despliegue" : x.ambito === "grupo" ? x.objeto.split("/").slice(1).join("/") : datos.escritorios.find((e) => e.id === x.objeto)?.nombre || "Escritorio";
function verHorarios() {
  if (!horarios) { leerHorarios(); return [h("p", { class: "cargando" }, "Cargando…")]; }
  const l = horarios.horarios, f = horarios.festivos.filter((x) => x >= fecha(hoy()));
  const festivos = () => pedir("Días sin horarios", "Festivos y vacaciones: esos días no se inicia ni se para nada solo.", [["fechas", "Fechas, una por línea", { filas: 8, placeholder: "2026-12-24" }]], "Guardar", async (v) => { await api("festivos", "POST", { fechas: v.fechas.split("\n").map((t) => t.trim()).filter(Boolean) }); leerHorarios(); });
  return [cinta("Horarios", "Escritorios que se inician y se paran solos"), h("div", { class: "util" }, h("p", { class: "tenue" }, f.length ? `Próximos días sin horarios: ${f.slice(0, 4).map((x) => corto(new Date(x + "T00:00"))).join(", ")}${f.length > 4 ? "…" : ""}` : "Si alguien inicia o para el suyo a mano, el horario no se lo deshace."), h("span", { class: "hueco" }),
    alMenos("admin") && h("button", { class: "suave", onclick: () => { festivos(); document.querySelector("dialog textarea").value = horarios.festivos.join("\n"); document.querySelector("dialog textarea").required = false; } }, "Festivos"), boton("mas", "Nuevo horario", null, () => editarHorario())),
  !l.length ? vacio("Que la clase empiece con todo en marcha", "Elige un grupo, los días y las horas. Los escritorios estarán listos cuando entre el alumnado y se pararán al salir.", h("div", { class: "fila centro" }, boton("mas", "Nuevo horario", null, () => editarHorario())))
    : cuadro(["Horario", "Días", "Inicia", "Para", "Última vez", ""], l.map((x) => {
      const hoyNo = x.saltar === fecha(new Date());
      return [h("div", {}, h("strong", {}, x.nombre), h("div", { class: "tenue" }, `${deQuien(x)} · ${x.cuantos} ${x.cuantos === 1 ? "escritorio" : "escritorios"}`)), h("div", { class: "dias" }, DIAS.map((t, n) => h("span", { class: x.dias.includes(n) ? "si" : null, title: t }, n === 2 ? "X" : t[0]))),
        h("div", {}, x.encender || "–", x.encender && x.antes != null && h("div", { class: "tenue" }, x.antes ? `por tandas, ${x.antes} min antes` : "por tandas")), x.apagar || "–", h("div", {}, !x.activo ? h("span", { class: "chapa" }, "Desactivado") : hoyNo && h("span", { class: "chapa paso" }, "Hoy no"), x.pausa && h("span", { class: "chapa paso" }, "En pausa"), h("div", { class: "tenue" }, x.pausa || x.resultado || "Aún no se ha usado")),
        h("td", { class: "fin" }, h("div", { class: "fila" }, x.activo && !x.pausa && x.dias.includes((new Date().getDay() + 6) % 7) && h("button", { class: "suave", onclick: () => saltar(x.id, !hoyNo) }, hoyNo ? "Hoy sí" : "Hoy no"),
          menuDe("hor" + x.id, [["Editar", () => editarHorario(x)], alMenos("gestor") && ["Pasar a otro docente", () => pasarHorario(x)], ["Eliminar", () => confirmar(`Eliminar «${x.nombre}»`, "Los escritorios no se tocan.", "Eliminar", () => intentar(() => api("horarios/" + x.id, "DELETE")).then(leerHorarios)), 1]])))];
    }))];
}

const vista = { id: "reservas", titulo: "Reservas", icono: "reserva", rol: "alumno", seccion: "Docencia", orden: 40, ver, al_entrar: () => { pedida = ""; olvidar(); } };
// Lo que va arrancando por tandas, a la vista de quien lo puede parar.
const pararTanda = (t) => confirmar(`Parar lo que queda de «${t.nombre}»`, `${t.esperan === 1 ? "El escritorio que espera no se iniciará" : `Los ${t.esperan} escritorios que esperan no se iniciarán`}. Los que ya están en marcha siguen.`, "Parar", () => intentar(() => api(`tandas/${t.id}/parar`, "POST"), "Arranque parado.").then(refrescar));
ganchos.encima.push(() => (datos.tandas || []).map((t) => h("div", { class: "nota guia arriba tanda", role: "status" },
  h("span", {}, h("strong", {}, `«${t.nombre}»: ${t.hechos} de ${t.total}`), " iniciados.", !!t.esperan && ` ${t.esperan} en espera.`, t.parada && " Se ha parado el resto.", !t.parada && t.hechos < t.total && t.motivo && " " + t.motivo),
  !!t.esperan && h("button", { class: "suave", "data-k": "tanda-" + t.id, onclick: () => pararTanda(t) }, "Parar lo que queda"))));

// Al alumnado solo le sale si tiene algo que reservar.
ganchos.datos.push(() => {
  const esta = ganchos.vistas.includes(vista), debe = alMenos("docente") || datos.reservables.length > 0;
  vista.seccion = alMenos("docente") ? "Docencia" : "";
  if (debe && !esta) ganchos.vistas.push(vista); else if (!debe && esta) ganchos.vistas.splice(ganchos.vistas.indexOf(vista), 1);
});
ganchos.vistas.push({ id: "horarios", titulo: "Horarios", icono: "horario", rol: "docente", seccion: "Docencia", orden: 50, ver: verHorarios, al_entrar: () => { horarios = null; } });
