// Iconos y portadas propias. Todo se crea como SVG en el DOM: sin imágenes externas ni HTML incrustado.
const NS = "http://www.w3.org/2000/svg";
function s(etiqueta, props = {}, ...hijos) {
  const e = document.createElementNS(NS, etiqueta);
  for (const [k, v] of Object.entries(props)) e.setAttribute(k, v);
  e.append(...hijos); return e;
}
const TRAZOS = {
  escritorios: "M3 5h18v11H3zM8 20h8M12 16v4", aula: "M3 4h7v6H3zM14 4h7v6h-7zM3 14h7v6H3zM14 14h7v6h-7z", plantillas: "M12 3l9 5-9 5-9-5zM3 12.5l9 5 9-5M3 17l9 5 9-5",
  personas: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21c0-4 3-7 7-7s7 3 7 7M16 3.5a4 4 0 0 1 0 7M18 14.5c2.500 1 4 3.300 4 6.500", actividad: "M3 12h4l3-8 4 16 3-8h4",
  buscar: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l5 5", tarjetas: "M4 4h16v7H4zM4 15h16v5H4z", tabla: "M4 6h16M4 12h16M4 18h16", mas: "M12 5v14M5 12h14", info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 7.500v.5",
  menu: "M12 5v.01M12 12v.01M12 19v.01", abrir: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6", cpu: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", ram: "M3 7h18v9H3zM7 16v3M12 16v3M17 16v3M7 10v3M12 10v3M17 10v3",
  red: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18", clase: "M2 9l10-5 10 5-10 5zM6 11.500V17c3 2.500 9 2.500 12 0v-5.500", llave: "M8 19a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM11 12l9-9M16 7l3 3", salir: "M10 4H4v16h6M9 12h12M17 8l4 4-4 4", filtro: "M3 5h18l-7 8.500V20l-4-2v-4.500z", baja: "M6 9l6 6 6-6", ordena: "M8 9l4-4 4 4M8 15l4 4 4-4", pliega: "M4 4v16M20 12H9M13 8l-4 4 4 4", luna: "M20 14.500A8.500 8.500 0 0 1 9.500 4 8.500 8.500 0 1 0 20 14.500z", cierra: "M6 6l12 12M18 6L6 18", ojo: "M2 12c3-5 6-7 10-7s7 2 10 7c-3 5-6 7-10 7s-7-2-10-7zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  sonido: "M4 9.500v5h4l5 4v-13l-5 4zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11", mudo: "M4 9.500v5h4l5 4v-13l-5 4zM16.500 9.500l5 5M21.500 9.500l-5 5",
  portapapeles: "M8 5H5v16h14V5h-3M8 3h8v4H8zM8.500 12h7M8.500 16h5", teclado: "M2.500 6h19v12h-19zM6 10v.01M10 10v.01M14 10v.01M18 10v.01M7 14h10",
  ajustes: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.500v5M9 14.500v5", completa: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5", enlace: "M10 14a4 4 0 0 0 6 0l4-4a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-4 4a4 4 0 0 0 6 6l1-1",
};
export function icono(n) {
  const g = s("svg", { viewBox: "0 0 24 24", class: "ico", "aria-hidden": "true" });
  if (n === "iniciar") g.append(s("path", { d: "M7 4.500v15l13-7.500z", fill: "currentColor" }));
  else if (n === "parar") g.append(s("rect", { x: 5, y: 5, width: 14, height: 14, rx: 3, fill: "currentColor" }));
  else g.append(s("path", { d: TRAZOS[n], fill: "none", stroke: "currentColor", "stroke-width": n === "menu" ? 3.2 : 1.9, "stroke-linecap": "round", "stroke-linejoin": "round" }));
  return g;
}
// Adorno de los títulos: tres piezas de las portadas.
export const adorno = () => s("svg", { viewBox: "0 0 54 18", class: "adorno", "aria-hidden": "true" }, s("path", { d: "M0 0h16a16 16 0 0 1-16 16z", fill: "#62bdb3" }), s("circle", { cx: 27, cy: 8, r: 8, fill: "#a9b83c" }), s("path", { d: "M54 16H38A16 16 0 0 1 54 0z", fill: "#ec7144" }));
// La marca: un pupitre visto de lado con la pantalla encendida.
export const marca = () => s("svg", { viewBox: "0 0 40 40", class: "marca", "aria-hidden": "true" },
  s("rect", { width: 40, height: 40, rx: 11, fill: "#ec7144" }), s("path", { d: "M7 25h26M11 25v8M29 25v8", stroke: "#fbf8ec", "stroke-width": 3.4, "stroke-linecap": "round" }), s("rect", { x: 13, y: 8, width: 17, height: 12, rx: 2.5, fill: "#fbf8ec" }), s("path", { d: "M21.500 20v4", stroke: "#fbf8ec", "stroke-width": 3.4 }));

export const COLORES = [["#1f7f78", "#114a55"], ["#c9552c", "#7d2f17"], ["#6d7a1c", "#414a0e"], ["#3f6ea3", "#234468"], ["#8a5290", "#54305a"], ["#b07c15", "#6b490a"]];
function semilla(texto) { let x = 2166136261; for (const c of texto) x = Math.imul(x ^ c.codePointAt(0), 16777619); return x >>> 0; }
export const colorDe = (clave) => semilla(clave) % COLORES.length;
// Portada única por escritorio: azulejos elegidos por su identificador y teñidos con el color del grupo.
export function portada(id, color) {
  const [a, b] = COLORES[color], tonos = [b, "#ffffff2e", "#00000026", "#ec7144"]; let x = semilla(id) || 1;
  const azar = (n) => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return (x >>> 0) % n; };
  const g = s("svg", { viewBox: "0 0 320 180", preserveAspectRatio: "xMidYMid slice", class: "portada", "aria-hidden": "true" }, s("rect", { width: 320, height: 180, fill: a }));
  for (let f = 0; f < 5; f++) for (let c = 0; c < 8; c++) {
    const px = c * 40, py = f * 40, t = azar(7), fill = tonos[azar(20) === 0 ? 3 : azar(3)], giro = `rotate(${azar(4) * 90} ${px + 20} ${py + 20})`;
    if (t < 3) g.append(s("path", { d: `M${px} ${py}h40a40 40 0 0 1-40 40z`, fill, transform: giro }));
    else if (t === 3) g.append(s("circle", { cx: px + 20, cy: py + 20, r: 13, fill }));
    else if (t === 4) g.append(s("path", { d: `M${px} ${py}h40v20h-40z`, fill, transform: giro }));
  }
  return g;
}
