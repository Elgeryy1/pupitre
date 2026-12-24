import { alMenos, api, h, pintar } from "../nucleo.js";
// Cuándo se llenará el disco: una frase y una gráfica, en «Servidor», junto a las demás.
const NS = "http://www.w3.org/2000/svg";
const s = (t, p = {}, ...hijos) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(p)) e.setAttribute(k, v); e.append(...hijos); return e; };
const gib = (b) => Math.round(b / 2 ** 30).toLocaleString("es-ES") + " GB";
const fecha = (d) => new Date(d + "T12:00:00").toLocaleDateString("es-ES", { day: "numeric", month: "short" });
let x = null, hora = 0;

async function leer() {
  hora = Date.now();
  try { x = await api("servidor/prevision"); pintar(true); } catch { x = null; }
}

function dibujo(puntos) {
  const A = 520, B = 150, I = 56, D = 8, S = 8, P = 20;
  const dia = (p) => Date.parse(p.dia) / 86400000, ini = dia(puntos[0]), largo = Math.max(1, dia(puntos.at(-1)) - ini);
  const max = Math.max(1, ...puntos.map((p) => p.libre)) * 1.1;
  const px = (p) => I + (dia(p) - ini) / largo * (A - I - D), py = (v) => S + (1 - v / max) * (B - S - P);
  // Con el portal parado no hay punto: la línea no se une.
  const tramos = [];
  puntos.forEach((p, i) => { if (!i || dia(p) - dia(puntos[i - 1]) > 1) tramos.push([]); tramos.at(-1).push(p); });
  const a = puntos[0], z = puntos.at(-1);
  return s("svg", { viewBox: `0 0 ${A} ${B}`, role: "img", "aria-label": `Sitio libre para los escritorios. El ${fecha(a.dia)} quedaban ${gib(a.libre)} y el ${fecha(z.dia)}, ${gib(z.libre)}. ${x.texto}` },
    ...[0, 0.5, 1].flatMap((f) => [s("line", { x1: I, x2: A - D, y1: py(max * f), y2: py(max * f), class: "g-reja" }), s("text", { x: I - 6, y: py(max * f) + 4, "text-anchor": "end" }, gib(max * f))]),
    s("text", { x: I, y: B - 4 }, fecha(a.dia)), s("text", { x: A - D, y: B - 4, "text-anchor": "end" }, fecha(z.dia)),
    ...tramos.map((t) => t.length > 1 ? s("path", { d: t.map((p, i) => `${i ? "L" : "M"}${px(p).toFixed(1)} ${py(p.libre).toFixed(1)}`).join(""), class: "g-linea" }) : s("circle", { cx: px(t[0]), cy: py(t[0].libre), r: 2.5, class: "g-punto" })));
}

export function previsionDisco() {
  if (alMenos("admin") && Date.now() - hora > 600000) leer();
  if (!x) return false;
  return h("figure", { class: "caja" }, h("figcaption", {}, h("h3", {}, "Sitio libre en el disco")),
    h("p", { class: x.dias != null && x.dias < 14 ? "nota mal" : "nota" }, x.texto),
    x.puntos.length > 1 && dibujo(x.puntos), h("p", { class: "tenue" }, x.como));
}
