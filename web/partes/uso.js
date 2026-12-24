// Uso de un día, una semana, un mes, un curso o unas fechas, junto al periodo anterior.
import { alMenos, cuadro, cuando, h, pintar } from "../nucleo.js";
import { icono } from "../dibujos.js";

const NS = "http://www.w3.org/2000/svg";
const s = (etiqueta, props = {}, ...hijos) => { const e = document.createElementNS(NS, etiqueta); for (const [k, v] of Object.entries(props)) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v); e.append(...hijos); return e; };
const CLASES = [["dia", "Día"], ["semana", "Semana"], ["mes", "Mes"], ["curso", "Curso"], ["fechas", "Fechas"]];
const POR = { persona: ["Personas", "Persona"], grupo: ["Grupos", "Grupo"], escritorio: ["Escritorios", "Escritorio"] };
const dia = (d) => d.toLocaleDateString("sv-SE"), de = (t) => new Date(t + "T12:00"), hoy = () => dia(new Date());
const mover = (t, dias) => { const d = de(t); d.setDate(d.getDate() + dias); return dia(d); };
const f = (t, o) => de(t).toLocaleDateString("es-ES", o);
const corto = (t) => f(t, { day: "numeric", month: "short" }), largo = (t) => f(t, { day: "numeric", month: "short", year: "numeric" });
export const estado = { periodo: "mes", fecha: "", desde: "", hasta: "" };

export function ruta(grupo) {
  const q = new URLSearchParams({ periodo: estado.periodo });
  if (estado.periodo === "fechas") { q.set("fecha", estado.desde || mover(hoy(), -29)); q.set("hasta", estado.hasta || hoy()); }
  else if (estado.fecha) q.set("fecha", estado.fecha);
  if (grupo) q.set("grupo", grupo);
  return "uso/periodos?" + q;
}
function titulo(periodo, x) {
  const t = periodo === "dia" ? f(x.desde, { weekday: "long", day: "numeric", month: "long", year: "numeric" })
    : periodo === "mes" ? f(x.desde, { month: "long", year: "numeric" })
    : periodo === "curso" ? `curso ${x.desde.slice(0, 4)}-${x.hasta.slice(0, 4)}`
    : x.desde === x.hasta ? largo(x.desde) : `${periodo === "semana" ? "semana " : ""}del ${x.desde.slice(0, 4) === x.hasta.slice(0, 4) ? corto(x.desde) : largo(x.desde)} al ${largo(x.hasta)}`;
  return t[0].toUpperCase() + t.slice(1);
}
// El día de antes o de después del que se ve: el periodo lo pone el servidor.
const saltar = (x, sentido) => { estado.fecha = sentido < 0 ? mover(x.desde, -1) : mover(x.hasta, 1); if (estado.fecha >= hoy()) estado.fecha = ""; pintar(true); };

export function controles(r) {
  const fecha = (etiqueta, clave, valor) => h("label", { class: "fecha-uso" }, etiqueta, h("input", { type: "date", "data-k": "u" + clave, value: valor, max: hoy(), onchange: (ev) => {
    const v = ev.target.value; if (v && v < "2000") return;      // a medio escribir
    estado[clave] = v; pintar(true); } }));
  const elegir = h("select", { class: "elige", "aria-label": "Periodo", "data-k": "uperiodo", onchange: (ev) => { Object.assign(estado, { periodo: ev.target.value, fecha: "" }); pintar(true); } },
    CLASES.map(([v, t]) => h("option", { value: v, selected: v === estado.periodo }, t)));
  if (estado.periodo === "fechas") return [elegir, fecha("Desde", "desde", estado.desde || mover(hoy(), -29)), fecha("Hasta", "hasta", estado.hasta || hoy())];
  const x = r?.actual;
  return [elegir, h("div", { class: "fila pasos-uso" },
    h("button", { type: "button", class: "suave", "data-k": "uantes", disabled: !x, onclick: () => saltar(x, -1) }, "Anterior"),
    h("button", { type: "button", class: "suave", "data-k": "udespues", disabled: !x || x.hasta >= hoy(), onclick: () => saltar(x, 1) }, "Siguiente"),
    h("button", { type: "button", class: "suave", "data-k": "uhoy", disabled: !estado.fecha, onclick: () => { estado.fecha = ""; pintar(true); } }, "Hoy")),
    fecha("Ir a", "fecha", estado.fecha || hoy())];
}
function cambio(ahora, antes) {
  if (ahora === antes) return "igual";
  if (!antes) return "antes, nada";
  const n = Math.round(100 * (ahora - antes) / antes);
  return n ? `${Math.abs(n).toLocaleString("es-ES")} % ${n > 0 ? "más" : "menos"}` : "casi igual";
}
const nombre = (tramo, t) => tramo === "hora" ? t : tramo === "dia" ? f(t, { weekday: "short", day: "numeric", month: "short" }) : tramo === "semana" ? `semana del ${corto(t)}` : f(t, { month: "long", year: "numeric" });
const marca = (tramo, t) => tramo === "hora" ? t : tramo === "mes" ? f(t, { month: "short" }) : corto(t);
const muestra = (clase, texto) => h("span", {}, s("svg", { viewBox: "0 0 16 12", width: 16, height: 12, "aria-hidden": "true" }, s("rect", { x: 1, y: 1, width: 14, height: 10, class: clase })), texto);

function grafica(r, dura) {
  const a = r.actual.tramos, b = r.anterior.tramos, n = Math.max(a.length, b.length), por = { hora: "hora", dia: "día", semana: "semana", mes: "mes" }[r.tramo];
  const W = Math.max(300, Math.min(1700, (document.querySelector("main.pag")?.clientWidth || innerWidth) - (innerWidth > 640 ? 110 : 66))), H = 210, izq = 44, pie = 26, arriba = 10;
  const max = Math.max(...a.map((x) => x[1]), ...b.map((x) => x[1]), 1) / 3600, paso = [0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find((p) => max / p <= 4) || 10000;
  const tope = Math.max(paso, Math.ceil(max / paso) * paso), y = (v) => arriba + (H - arriba - pie) * (1 - v / tope), ancho = (W - izq) / n, bar = Math.max(1, Math.min(18, ancho * 0.42));
  const dato = h("div", { class: "globo", hidden: true }), g = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "grafica", role: "img", "aria-label": `Horas de uso por ${por}, este periodo y el anterior. Los datos están en la tabla de debajo.` });
  for (let v = 0; v <= tope + 1e-9; v += paso) g.append(s("line", { x1: izq, x2: W, y1: y(v), y2: y(v), class: v ? "guia" : "base" }), s("text", { x: izq - 8, y: y(v) + 4, "text-anchor": "end" }, v.toLocaleString("es-ES") + (v + paso > tope + 1e-9 ? " h" : "")));
  const cada = Math.max(1, Math.ceil(n / Math.floor((W - izq) / 66)));
  const barra = (x, segundos, clase) => { const alto = y(0) - y(segundos / 3600); return alto > 0 ? s("rect", { x, y: y(segundos / 3600), width: bar, height: alto, class: clase }) : ""; };
  for (let i = 0; i < n; i++) {
    const centro = izq + i * ancho + ancho / 2, x = a[i], z = b[i];
    const encima = () => {
      dato.replaceChildren(...[x && h("div", {}, h("strong", {}, x[1] ? dura(x[1]) : "Sin uso"), ` · ${nombre(r.tramo, x[0])}`), z && h("div", {}, `Antes: ${z[1] ? dura(z[1]) : "sin uso"} · ${nombre(r.tramo, z[0])}`)].filter(Boolean)); dato.hidden = false;
      const c = caja.getBoundingClientRect(), k = g.getBoundingClientRect().width / W; dato.style.left = Math.min(c.width - dato.offsetWidth, Math.max(0, centro * k + 14 - dato.offsetWidth / 2)) + "px"; dato.style.top = "0px";
    };
    g.append(barra(centro - bar, z?.[1] || 0, "barra-antes"), barra(centro, x?.[1] || 0, "barra-uso"), s("rect", { x: izq + i * ancho, y: 0, width: ancho, height: H - pie, fill: "transparent", onpointerenter: encima, onpointerleave: () => { dato.hidden = true; } }));
    if (i % cada === 0) g.append(s("text", { x: Math.min(Math.max(centro, izq + 14), W - 24), y: H - 6, "text-anchor": "middle" }, marca(r.tramo, (x || z)[0])));
  }
  const celda = (x) => x ? h("td", {}, x[1] ? dura(x[1]) : "–", h("div", { class: "tenue" }, nombre(r.tramo, x[0]))) : h("td", {}, "–");
  const caja = h("div", { class: "caja grafica-caja" }, h("h3", {}, `Horas de uso por ${por}`), h("div", { class: "leyenda-uso tenue" }, muestra("barra-uso", "Este periodo (relleno)"), muestra("barra-antes", "Anterior (línea discontinua)")),
    h("div", { class: "lamina" }, g, dato), h("details", { "data-k": "verdias" }, h("summary", { class: "enlace" }, "Ver los datos"),
      cuadro([por[0].toUpperCase() + por.slice(1), "Este periodo", "Anterior"], Array.from({ length: n }, (_, i) => [a[i] ? nombre(r.tramo, a[i][0]) : "–", h("td", {}, a[i]?.[1] ? dura(a[i][1]) : "–"), celda(b[i])]))));
  return caja;
}

export function vista(r, filas, { por, varias, nombreCategoria, dura, horas, factura }) {
  const a = r.actual, b = r.anterior, num = (n) => n.toLocaleString("es-ES");
  const cifra = (t, k, texto) => h("div", { class: "caja cifra" }, h("span", { class: "tenue" }, t), h("strong", {}, texto(a[k])), h("div", { class: "tenue" }, `Antes: ${texto(b[k])} · ${cambio(a[k], b[k])}`));
  const nada = !a.arranques && !b.arranques, max = filas?.filas[0]?.segundos || 1;
  return [h("p", { class: "tenue periodo-uso" }, h("strong", {}, titulo(r.periodo, a)), ` · se compara con: ${titulo(r.periodo, b).toLowerCase()}`, r.en_curso && ". Aún no ha terminado: el anterior se cuenta hasta el mismo punto."),
    r.falta_antes_de && h("p", { class: "caja aviso-uso", role: "note" }, icono("reloj"), `Lo anterior al ${largo(r.falta_antes_de)} ya se ha borrado (se guarda ${num(r.conservar)} días): ${a.desde < r.falta_antes_de ? "faltan datos en las cifras" : "la comparación está incompleta"}.`),
    nada && h("div", { class: "caja vacio" }, h("h2", {}, "No hay horas de uso"), h("p", { class: "tenue" }, "No se encendió ningún escritorio en este periodo ni en el anterior.")),
    !nada && h("div", { class: "cifras" }, cifra("Horas de uso", "segundos", (n) => horas(n) + " h"), cifra("Personas", "personas", num), cifra("Máximo a la vez", "pico", num), cifra("Veces iniciados", "arranques", num)),
    !nada && grafica(r, dura),
    a.arranques > 0 && filas && cuadro([POR[por][1], "Tiempo", "", "Veces", "Último uso", ...(por === "persona" ? ["Factura"] : [])], filas.filas.map((x) => [[h("strong", {}, x.nombre || "Sin grupo"), por !== "grupo" ? h("div", { class: "tenue" }, x.detalle) : varias() && h("div", { class: "tenue" }, nombreCategoria(x.detalle))], h("td", { class: "numero" }, dura(x.segundos)), h("td", { class: "proporcion" }, s("svg", { viewBox: "0 0 100 8", preserveAspectRatio: "none", "aria-hidden": "true" }, s("rect", { width: Math.max(0.5, 100 * x.segundos / max), height: 8, class: "barra-uso" }))), x.veces.toLocaleString("es-ES"), h("td", { class: "tenue" }, cuando(x.ultimo)), ...(por === "persona" ? [factura(x)] : [])])),
    h("div", { class: "pie-lista tenue" }, h("span", {}, icono("reloj"), `Cuenta el tiempo con el escritorio encendido${alMenos("gestor") ? "" : " de tu alumnado"}. Se borra solo a los ${num(r.conservar)} días.`))];
}
export const rango = (r) => new URLSearchParams({ desde: r.actual.desde, hasta: r.actual.hasta });
