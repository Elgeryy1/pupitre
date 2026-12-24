import { alMenos, api, avisar, cinta, cuadro, datos, dialogo, formulario, ganchos, gb, h, junta, pintar } from "../nucleo.js";
import { previsionDisco } from "./prevision.js";
// Vista «Servidor»: cómo va el equipo, su último día y los topes de velocidad.
const NS = "http://www.w3.org/2000/svg";
const s = (t, p = {}, ...hijos) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(p)) e.setAttribute(k, v); e.append(...hijos); return e; };
const num = (n, d = 0) => n.toLocaleString("es-ES", { maximumFractionDigits: d }), gib = (b) => num(b / 2 ** 30) + " GB", hora = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
let x = null, reloj = 0;

async function leer() {
  reloj = 0;
  if (location.hash !== "#servidor" || !alMenos("admin")) return;
  try { if (!document.hidden) { x = await api("servidor"); if (!document.querySelector(".graficas svg:focus, .graficas svg:hover")) pintar(true); } } catch (e) { if (!x) avisar(e.message, true); }
  reloj ||= setTimeout(leer, 5000);
}

// Una serie, un eje. Los huecos (servidor apagado) no se unen con una línea.
function grafica(titulo, clave, unidad, tope, limite) {
  const A = 520, B = 150, I = 34, D = 8, S = 8, P = 20, fin = Date.now() / 1000, ini = fin - 86400, l = x.historia.filter((p) => p[clave] != null);
  const max = tope || Math.max(4, Math.ceil(Math.max(0, ...l.map((p) => p[clave])) * 1.15)), px = (t) => I + (t - ini) / 86400 * (A - I - D), py = (v) => S + (1 - Math.min(v, max) / max) * (B - S - P);
  const tramos = []; let antes = null;
  for (const p of l) { if (p.t < ini) continue; if (!antes || p.t - antes.t > 1200) tramos.push([]); tramos.at(-1).push(p); antes = p; }
  const linea = (t) => t.map((p, i) => `${i ? "L" : "M"}${px(p.t).toFixed(1)} ${py(p[clave]).toFixed(1)}`).join(""), ultimo = antes;
  const guia = s("line", { y1: S, y2: B - P, class: "g-guia", visibility: "hidden" }), punto = s("circle", { r: 4.5, class: "g-punto", visibility: "hidden" }), dice = h("output", { class: "g-dice" });
  const texto = (p) => `${num(p[clave], clave === "encendidos" ? 0 : 1)}${unidad}`, reposo = () => { dice.replaceChildren(h("strong", {}, ultimo ? texto(ultimo) : "–"), ultimo ? ` a las ${hora(ultimo.t)}` : ""); for (const n of [guia, punto]) n.setAttribute("visibility", "hidden"); };
  let en = -1; const puntos = tramos.flat();
  const marcar = (p) => { for (const [k, v] of [["x1", px(p.t)], ["x2", px(p.t)]]) guia.setAttribute(k, v); punto.setAttribute("cx", px(p.t)); punto.setAttribute("cy", py(p[clave])); for (const n of [guia, punto]) n.setAttribute("visibility", "visible"); dice.replaceChildren(h("strong", {}, texto(p)), ` a las ${hora(p.t)}`); };
  const g = s("svg", { viewBox: `0 0 ${A} ${B}`, role: "img", tabindex: 0, "aria-label": `${titulo}, últimas 24 horas. ${ultimo ? `Lo último, ${texto(ultimo)}. Máximo, ${texto(l.reduce((a, b) => a[clave] > b[clave] ? a : b))}.` : "Sin datos."}` },
    ...[0, 0.5, 1].flatMap((f) => [s("line", { x1: I, x2: A - D, y1: py(max * f), y2: py(max * f), class: "g-reja" }), s("text", { x: I - 6, y: py(max * f) + 4, "text-anchor": "end" }, num(max * f, max < 5 ? 1 : 0))]),
    ...[0, 6, 12, 18, 24].map((n) => s("text", { x: px(ini + n * 3600), y: B - 4, "text-anchor": n === 0 ? "start" : n === 24 ? "end" : "middle" }, n === 24 ? "ahora" : hora(ini + n * 3600))),
    ...(limite ? [s("line", { x1: I, x2: A - D, y1: py(limite[0]), y2: py(limite[0]), class: "g-limite" }), s("text", { x: A - D, y: py(limite[0]) - 5, "text-anchor": "end" }, limite[1])] : []),
    ...tramos.flatMap((t) => [s("path", { d: `${linea(t)}L${px(t.at(-1).t).toFixed(1)} ${py(0)}L${px(t[0].t).toFixed(1)} ${py(0)}Z`, class: "g-area" }), s("path", { d: linea(t), class: "g-linea" })]), guia, punto);
  g.addEventListener("pointermove", (ev) => { const c = g.getBoundingClientRect(), t = ini + ((ev.clientX - c.left) / c.width * A - I) / (A - I - D) * 86400; if (!puntos.length) return; en = puntos.reduce((m, p, i) => Math.abs(p.t - t) < Math.abs(puntos[m].t - t) ? i : m, 0); marcar(puntos[en]); });
  g.addEventListener("pointerleave", reposo); g.addEventListener("blur", reposo);
  g.addEventListener("keydown", (ev) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[ev.key]; if (!d || !puntos.length) return; ev.preventDefault(); en = Math.max(0, Math.min(puntos.length - 1, (en < 0 ? puntos.length : en) + d)); marcar(puntos[en]); });
  reposo();
  // Con sus propios manejadores: se cambia entera, y solo con datos nuevos.
  return h("figure", { class: "caja", "data-id": clave, "data-entero": JSON.stringify([ultimo?.t, max, limite, puntos.map((p) => p[clave])]) }, h("figcaption", {}, h("h3", {}, titulo), dice), puntos.length ? g : h("p", { class: "tenue" }, "Los datos empiezan a verse a los pocos minutos."));
}
const tablaHistoria = () => { const d = dialogo("Últimas 24 horas", h("div", { class: "alto" }, cuadro(["Hora", "Procesador", "Memoria", "Escritorios", "Temperatura"], x.historia.filter((_, i) => i % 6 === 0).reverse().map((p) => [hora(p.t), num(p.cpu) + " %", num(p.ram) + " %", String(p.encendidos), p.temp ? num(p.temp) + " °C" : "–"]))), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar"))); };
const dato = (titulo, valor, detalle, parte) => h("div", { class: "caja dato-s" }, h("span", { class: "tenue" }, titulo), h("strong", {}, valor), parte != null && h("progress", { max: 100, value: parte, "aria-label": titulo }), h("span", { class: "tenue" }, detalle));

// Topes de velocidad
export const TOPES = [["bajada", "Bajada de internet", "Mbit/s"], ["subida", "Subida a internet", "Mbit/s"], ["practicas", "Red de prácticas", "Mbit/s"], ["lectura", "Lectura de disco", "MB/s"], ["escritura", "Escritura de disco", "MB/s"], ["iops", "Operaciones de disco", "por segundo"]];
const cifra = (v, u) => v ? `${num(v)} ${u}` : "Sin límite";
export function pedirTopes(titulo, texto, valores, heredados, guardar) {
  const uno = ([k, t, u]) => [k, `${t} (${u})`, { type: "number", min: 0, required: false, value: valores[k] ?? "", placeholder: heredados[k] ? num(heredados[k]) : "Sin límite" }];
  const f = formulario([[uno(TOPES[0]), uno(TOPES[1])], [uno(TOPES[2]), uno(TOPES[5])], [uno(TOPES[3]), uno(TOPES[4])]], "Guardar", async (v) => {
    await guardar(Object.fromEntries(TOPES.map(([k]) => [k, v[k] === "" ? null : Math.round(+v[k])]))); d.close(); avisar("Límites guardados. Ya cuentan también para lo que está en marcha.");
  }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const d = dialogo(titulo, h("p", { class: "tenue" }, texto), f);
}
let topes = null;
const leerTopes = async () => { try { topes = await api("limites"); pintar(true); } catch (e) { avisar(e.message, true); } };
function limites() {
  if (!topes) { topes = { fabrica: {}, general: {}, categorias: {} }; leerTopes(); }
  const g = { ...topes.fabrica, ...topes.general }, poner = (categoria) => async (l) => { await api("limites", "POST", { categoria, limites: l }); await leerTopes(); };
  return h("section", { class: "grupo c0" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Límites de velocidad"), h("span", { class: "tenue" }, "Por escritorio, para que uno solo no frene a los demás"))),
    cuadro(["", ...TOPES.map(([, t]) => t), ""], [["Para todos", g, () => pedirTopes("Límites para todos", "Deja un hueco vacío para usar el valor de fábrica, o pon 0 para no limitar.", topes.general, topes.fabrica, poner())],
      ...datos.categorias.map((c) => [c.nombre, { ...g, ...topes.categorias[c.id] }, () => pedirTopes(`Límites de ${c.nombre}`, "Deja un hueco vacío para usar el límite de todos, o pon 0 para no limitar.", topes.categorias[c.id] || {}, g, poner(c.id))])]
      .map(([n, v, f]) => [h("strong", {}, n), ...TOPES.map(([k, , u]) => cifra(v[k], u)), h("td", { class: "fin" }, h("button", { class: "suave", onclick: f }, "Cambiar"))])));
}

function ver() {
  reloj ||= setTimeout(leer, x ? 5000 : 0);
  const cabeza = cinta("Servidor", "Cómo va el equipo que mueve los escritorios");
  if (!x) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  const usado = x.disco.total - x.disco.libre, dias = Math.floor((Date.now() / 1000 - x.encendido_desde) / 86400);
  return [cabeza, x.avisos.map(([c, t]) => h("p", { class: "nota" + (c === "mal" ? " mal" : "") }, t)),
    h("div", { class: "datos-s" }, dato("Procesador", num(x.cpu) + " %", `${x.hilos} hilos`, x.cpu), dato("Memoria del equipo", gb(x.ram), `de ${gb(x.ram_total)}`, 100 * x.ram / x.ram_total), dato("Memoria para escritorios", gb(x.ram_escritorios), `de ${gb(x.ram_max)}`, 100 * x.ram_escritorios / x.ram_max),
      dato("Disco", gib(x.disco.libre), `libres, de ${gib(x.disco.total)}`, 100 * usado / x.disco.total), x.temp != null && dato("Temperatura", num(x.temp) + " °C", "del procesador")),
    h("div", { class: "graficas" }, grafica("Procesador", "cpu", " %", 100), grafica("Memoria del equipo", "ram", " %", 100), grafica("Escritorios en marcha", "encendidos", ""), x.temp != null && grafica("Temperatura", "temp", " °C", 100), previsionDisco()),
    h("p", { class: "fila" }, h("button", { class: "suave", onclick: tablaHistoria }, "Ver los datos en una tabla")),
    junta("servidor"),
    h("section", { class: "grupo c1" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "En marcha ahora"), h("span", { class: "tenue" }, `${x.maquinas.length} ${x.maquinas.length === 1 ? "escritorio" : "escritorios"}${x.ajenas.cuantas ? `, y ${x.ajenas.cuantas} ${x.ajenas.cuantas === 1 ? "máquina" : "máquinas"} de fuera del portal con ${gb(x.ajenas.ram)}` : ""}`))),
      x.maquinas.length ? cuadro(["Escritorio", "De", "Procesador", "Memoria que ocupa"], x.maquinas.map((m) => [h("strong", {}, m.nombre), m.dueno + (m.grupo ? ` · ${m.grupo}` : ""), m.cpu == null ? "…" : `${num(m.cpu)} % de ${m.cpus * 100} %`, `${gb(m.real)} de ${gb(m.ram)}`])) : h("p", { class: "tenue" }, "Ninguno.")),
    limites(),
    h("section", { class: "grupo c3" }, h("div", { class: "titular" }, h("h2", {}, "Equipo")), h("div", { class: "caja" }, h("dl", { class: "ficha-s" }, [["Nombre", x.nombre], ["Procesador", x.procesador], ["Sistema", `${x.sistema}, núcleo ${x.nucleo}`], ["Virtualización", `QEMU ${x.qemu}, libvirt ${x.libvirt}`], ["Aceleración 3D", x.grafica ? "Disponible con la gráfica del equipo" : "No hay una gráfica que se pueda compartir"], ["Encendido", dias ? `Hace ${dias} ${dias === 1 ? "día" : "días"}` : "Desde hoy"], ["Memoria en disco", gb(x.intercambio)]]
      .map(([k, v]) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v))))))];
}
ganchos.vistas.push({ id: "servidor", titulo: "Servidor", icono: "servidor", rol: "admin", seccion: "Gestión", orden: 80, ver, al_entrar: () => { topes = null; } });
