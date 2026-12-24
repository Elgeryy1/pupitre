// Informe mensual para dirección: una página que se entiende sin saber informática y se imprime.
import { api, cinta, cuadro, cuando, ganchos, h, pintar } from "../nucleo.js";

let v = null, mal = "", mes = "", pedido = 0;
const aqui = () => location.hash.startsWith("#informe");
const n = (x, uno, varios) => `${x.toLocaleString("es-ES")} ${x === 1 ? uno : varios}`;
const horas = (s) => n(s < 36000 ? Math.round(s / 360) / 10 : Math.round(s / 3600), "hora", "horas");
const gb = (m) => (m / 1024).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
const dia = (t) => new Date(t * 1000).toLocaleDateString("es-ES");
const enLetra = (m) => new Date(m + "-15T12:00").toLocaleDateString("es-ES", { month: "long", year: "numeric" });

async function cargar() {
  const yo = ++pedido;
  try {
    const d = await api("informe" + (mes ? "?mes=" + mes : ""));
    if (yo !== pedido) return;
    v = d; mes = d.mes; mal = "";
  } catch (e) { if (yo === pedido) mal = e.message; }
  if (aqui()) pintar(true);
}

const cifra = (titulo, valor, nota) => h("div", { class: "caja dato-s" }, h("span", { class: "tenue" }, titulo), h("strong", {}, valor), nota && h("span", { class: "tenue" }, nota));
const parte = (titulo, ...mas) => h("section", {}, h("h3", {}, titulo), ...mas);
const clase = (t) => h("p", { class: "tenue origen" }, t);
// Una barra en SVG: se imprime aunque el navegador no imprima fondos.
function barra(valor, tope) {
  const s = (t, p) => { const e = document.createElementNS("http://www.w3.org/2000/svg", t); for (const [k, x] of Object.entries(p)) e.setAttribute(k, x); return e; };
  const svg = s("svg", { class: "barra-inf", viewBox: "0 0 100 10", preserveAspectRatio: "none", "aria-hidden": "true" });
  svg.append(s("rect", { class: "fondo", width: 100, height: 10 }), s("rect", { width: tope ? 100 * valor / tope : 0, height: 10 }));
  return svg;
}
function puntas(lista) {
  const con = lista.map((x, i) => i).filter((i) => lista[i].segundos > 0);
  if (!con.length) return null;
  const tope = Math.max(...lista.map((x) => x.segundos));
  const hora = (i) => `${i}:00 a ${(i + 1) % 24}:00`;
  const mejor = lista.findIndex((x) => x.segundos === tope);
  return parte("Horas punta", h("p", {}, `La franja con más uso es de ${hora(mejor)}.`),
    cuadro(["Hora", "Cuánto se usa", "Máximo a la vez"], Array.from({ length: con.at(-1) - con[0] + 1 }, (_, k) => con[0] + k).map((i) => [hora(i), barra(lista[i].segundos, tope), lista[i].max])),
    clase("Medido: la barra compara el tiempo sumado de todos los escritorios en esa franja durante el mes."));
}

function uso() {
  const u = v.uso;
  if (!u) return parte("Cuánto se ha usado", h("p", { class: "nota" }, v.poco ? `Lo han usado menos de ${v.minimo} personas: no se resume para no señalar a nadie.` : "No hay ningún uso apuntado en este mes."));
  return [parte("Cuánto se ha usado", h("div", { class: "datos-s" },
    cifra("Horas de escritorio", horas(u.segundos), "Sumando todos los escritorios"), cifra("Personas", u.personas), cifra("Veces iniciado", u.arranques),
    cifra("Días con uso", u.dias_con_uso, `De ${n(v.dias, "día", "días")}`), cifra("Máximo a la vez", u.pico, u.pico === 1 ? "escritorio" : "escritorios")),
  clase("Medido: cuenta el tiempo encendido, aunque no haya nadie delante.")),
  parte("Por grupos", v.grupos.length ? cuadro(["Grupo", "Personas", "Horas"], v.grupos.map((g) => [g.nombre, g.personas, horas(g.segundos)])) : h("p", { class: "nota" }, "No hay grupos que se puedan separar."),
    clase(`Los grupos en los que lo usaron menos de ${v.minimo} personas van juntos.`)),
  puntas(v.horas)];
}

function sitio() {
  const s = v.sitio;
  if (!s) return parte("¿Ha faltado sitio?", h("p", { class: "nota" }, "Con tan poco uso no hay nada que mirar."));
  const pct = Math.round(100 * s.pico_ram / s.limite);
  return parte("¿Ha faltado sitio?",
    h("p", {}, h("strong", {}, pct >= 90 ? "Se llegó al límite o muy cerca. " : pct >= 70 ? "Hubo sitio, pero con poco margen. " : "No parece que faltara sitio. "),
      `En el momento de más uso había ${n(s.pico, "escritorio", "escritorios")} a la vez, que pedían ${gb(s.pico_ram)} de los ${gb(s.limite)} que hay (${pct} %).`,
      s.segundos_justo > 0 && ` Se pasó del 90 % durante ${horas(s.segundos_justo)}.`),
    clase("Estimado: se compara lo apuntado con la memoria que hay hoy, de todo el servidor. No se apunta cuántas veces alguien no pudo iniciar un escritorio."));
}

function incidencias() {
  const x = v.incidencias;
  return parte("Incidencias", h("ul", {},
    h("li", {}, x.comprobaciones ? `${n(x.comprobaciones, "comprobación", "comprobaciones")} del servidor, ${x.falladas} con fallo.` : "No hay comprobaciones del servidor apuntadas en el mes."),
    h("li", {}, x.reinicios ? `${n(x.reinicios, "escritorio parado solo se volvió", "escritorios parados solos se volvieron")} a iniciar.` : "Ningún escritorio se volvió a iniciar solo."),
    h("li", {}, x.abiertos.length ? `Sin resolver hoy: ${x.abiertos.join("; ").toLowerCase()}.` : "No hay avisos sin resolver hoy.")),
    clase("Los avisos ya resueltos no se guardan: puede haber habido más."));
}

function copias() {
  const c = v.copias;
  return parte("Copias de seguridad", h("ul", {},
    h("li", {}, !c.cuando ? "No hay ninguna copia de seguridad." : !c.ok ? `La última, del ${cuando(c.cuando)}, falló.` : `Última copia: ${cuando(c.cuando)}${c.completa ? "" : ", incompleta"}${c.comprobada ? ", comprobada" : ", sin comprobar"}.`),
    h("li", {}, c.probada ? `Última prueba de recuperarla: ${dia(c.probada.cuando)}, ${c.probada.bien ? "bien" : "no sirvió"}.` : "No consta que se haya probado a recuperar ninguna.")),
    clase("Es cómo están hoy, no cómo estaban ese mes."));
}

function selector() {
  const [a, m] = v.este.split("-").map(Number);
  const meses = Array.from({ length: 13 }, (_, i) => { const t = a * 12 + m - 1 - i; return `${Math.floor(t / 12)}-${String(t % 12 + 1).padStart(2, "0")}`; });
  return h("div", { class: "fila no-imprime" }, h("label", {}, "Mes ", h("select", { "data-k": "informe-mes", onchange: (ev) => { mes = ev.target.value; cargar(); } },
    meses.map((x) => h("option", { value: x, selected: x === v.mes }, enLetra(x))))),
  h("button", { "data-k": "informe-imprimir", onclick: () => window.print() }, "Imprimir o guardar en PDF"));
}

function ver() {
  const cabeza = cinta("Informe mensual", "Para dirección: sin nombres ni datos de nadie");
  if (mal) return [cabeza, h("p", { class: "nota mal" }, mal)];
  if (!v) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  return [cabeza, selector(), h("article", { class: "caja informe" },
    h("h2", {}, `Aula de informática: ${enLetra(v.mes)}`),
    h("p", { class: "tenue" }, `Sacado el ${dia(v.hoy)}${v.ambito ? `. Uso y grupos de «${v.ambito}»; el resto, de todo el servidor` : ""}.`),
    v.faltan.length > 0 && h("div", { class: "nota faltan" }, h("strong", {}, "Faltan datos"), h("ul", {}, v.faltan.map((f) => h("li", {}, f)))),
    parte("Qué conviene decidir", v.conviene.length ? h("ul", {}, v.conviene.map((x) => h("li", {}, h("strong", {}, x.que), " ", x.porque)))
      : h("p", {}, "Nada urgente con lo que hay apuntado."), clase("Son propuestas sacadas de los datos de abajo, no decisiones.")),
    uso(), sitio(), incidencias(), copias())];
}

ganchos.vistas.push({ id: "informe", titulo: "Informe mensual", icono: "info", rol: "gestor", seccion: "Gestión", orden: 76, al_entrar: () => { mal = ""; cargar(); }, ver: () => { if (!v && !mal) cargar(); return ver(); } });
