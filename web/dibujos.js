// Iconos y portadas propias. Todo se crea como SVG en el DOM: sin imágenes externas ni HTML incrustado.
const NS = "http://www.w3.org/2000/svg";
function s(etiqueta, props = {}, ...hijos) {
  const e = document.createElementNS(NS, etiqueta);
  for (const [k, v] of Object.entries(props)) e.setAttribute(k, v);
  e.append(...hijos); return e;
}
const TRAZOS = {
  nube: "M7 18a4.500 4.500 0 0 1-.500-9 6 6 0 0 1 11.500 1.500 3.800 3.800 0 0 1-.500 7.500z",
  asistente: "M10 4l1.800 5.200L17 11l-5.200 1.800L10 18l-1.800-5.200L3 11l5.200-1.800zM18 3v4M16 5h4M18.500 16v4M16.500 18h4",
  escritorios: "M3 5h18v11H3zM8 20h8M12 16v4", aula: "M3 4h7v6H3zM14 4h7v6h-7zM3 14h7v6H3zM14 14h7v6h-7z", plantillas: "M12 3l9 5-9 5-9-5zM3 12.5l9 5 9-5M3 17l9 5 9-5",
  personas: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21c0-4 3-7 7-7s7 3 7 7M16 3.5a4 4 0 0 1 0 7M18 14.5c2.500 1 4 3.300 4 6.500", actividad: "M3 12h4l3-8 4 16 3-8h4",
  buscar: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l5 5", tarjetas: "M4 4h16v7H4zM4 15h16v5H4z", tabla: "M4 6h16M4 12h16M4 18h16", mas: "M12 5v14M5 12h14", info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 7.500v.5",
  menu: "M12 5v.01M12 12v.01M12 19v.01", abrir: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6", cpu: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", ram: "M3 7h18v9H3zM7 16v3M12 16v3M17 16v3M7 10v3M12 10v3M17 10v3",
  red: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18", clase: "M2 9l10-5 10 5-10 5zM6 11.500V17c3 2.500 9 2.500 12 0v-5.500", llave: "M8 19a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM11 12l9-9M16 7l3 3", salir: "M10 4H4v16h6M9 12h12M17 8l4 4-4 4", filtro: "M3 5h18l-7 8.500V20l-4-2v-4.500z", baja: "M6 9l6 6 6-6", ordena: "M8 9l4-4 4 4M8 15l4 4 4-4", pliega: "M4 4v16M20 12H9M13 8l-4 4 4 4", luna: "M20 14.500A8.500 8.500 0 0 1 9.500 4 8.500 8.500 0 1 0 20 14.500z", cierra: "M6 6l12 12M18 6L6 18", ojo: "M2 12c3-5 6-7 10-7s7 2 10 7c-3 5-6 7-10 7s-7-2-10-7zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  descarga: "M12 4v11M7 11l5 5 5-5M5 20h14", carga: "M12 16V5M7 9l5-5 5 5M5 20h14", reloj: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3.500 2",
  campana: "M6 16V11a6 6 0 0 1 12 0v5l2 2.500H4zM10 21h4", escudo: "M12 3l8 3v5.500c0 4.500-3.200 7.800-8 9.500-4.800-1.700-8-5-8-9.500V6zM9 12l2.200 2.200L15.500 10", entrada: "M3 8.500V6h18v2.500a3.500 3.500 0 0 0 0 7V18H3v-2.500a3.500 3.500 0 0 0 0-7zM14 6v2M14 11v2M14 16v2", codigo: "M8 7l-5 5 5 5M16 7l5 5-5 5M13.500 5l-3 14",
  papelera: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5", disco: "M4 13l3-8h10l3 8v6H4zM4 13h16M16 16.500v.01M12 16.500v.01", copia: "M12 3l8 3v6c0 5-3.500 7.500-8 9-4.500-1.500-8-4-8-9V6zM8.500 12l2.500 2.500 4.500-5",
  nueva: "M12 19V5M6 11l6-6 6 6", compartir: "M8 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM22 5a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM22 19a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM7.700 10.600l8.600-4.200M7.700 13.400l8.600 4.200", ajustes: "M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0zM11 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z",
  enlace: "M9 7H7a5 5 0 0 0 0 10h2M15 7h2a5 5 0 0 1 0 10h-2M8 12h8", reserva: "M4 6h16v14H4zM4 10.500h16M8 3v5M16 3v5M9 15l2 2 4-4", horario: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3.500 2", servidor: "M4 4h16v7H4zM4 13h16v7H4zM8 7.500v.01M8 16.500v.01M12 7.500h5M12 16.500h5",
  practicas: "M9 3h6M10 3v6l-5.500 9.500A1.700 1.700 0 0 0 6 21h12a1.700 1.700 0 0 0 1.500-2.500L14 9V3M7.500 15h9", despliegues: "M3 4h8v6H3zM13 4h8v6h-8zM8 15h8v6H8zM7 10v2.5h10V10M12 12.5V15", tareas: "M6 4h12v17H6zM9.500 2.500h5v3h-5zM9 11h6M9 15h4", asistencia: "M4 5h16v16H4zM4 9.500h16M8 3v4M16 3v4M9 15.500l2 2 4-4", entregas: "M3 4h18v12H3zM12 7v5.500M9.500 10l2.500 2.500 2.500-2.500M8 20h8M12 16v4",
  mano: "M7.500 13V6.500a1.500 1.500 0 0 1 3 0V11M10.500 11V4.500a1.500 1.500 0 0 1 3 0V11M13.500 11V5.500a1.500 1.500 0 0 1 3 0V12M16.500 9.500a1.500 1.500 0 0 1 3 0V15c0 4-2.500 6.500-6 6.500-4 0-5.500-2-8-6.500-1-2 1-3 2-2l2 2.500",
  candado: "M5 11h14v10H5zM8 11V8a4 4 0 0 1 8 0v3M12 15v2", oculto: "M2 12c3-5 6-7 10-7s7 2 10 7c-3 5-6 7-10 7s-7-2-10-7zM5 20L19 4",
  repite: "M4 12a8 8 0 1 0 2.500-5.800M4 4v5h5", fijar: "M9 3h6l-1 6 4 4H6l4-4zM12 13v8", mensaje: "M4 5h16v11H11l-4 4v-4H4z", mostrar: "M2 4h20M4 4v11h16V4M12 15v3M8 21l4-3 4 3", bajar: "M12 4v11M7 10.500l5 5 5-5M5 20h14", puntero: "M5 3l6 17 2.500-7L20 10z",
  cd: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 14.500a2.500 2.500 0 1 0 0-5 2.500 2.500 0 0 0 0 5zM12 6a6 6 0 0 1 6 6", disquete: "M4 4h13l3 3v13H4zM8 4v5h7V4M7 20v-7h10v7", subir: "M12 16V5M7 9.500L12 4.500l5 5M4 16v4h16v-4", ventana: "M3 5h18v14H3zM3 9.500h18M6.500 7.200v.01M9.500 7.200v.01", consola: "M3 5h18v14H3zM7 10l3 2.500L7 15M12.500 15H17",
  sonido: "M4 9.500v5h4l5 4v-13l-5 4zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11", mudo: "M4 9.500v5h4l5 4v-13l-5 4zM16.500 9.500l5 5M21.500 9.500l-5 5", portapapeles: "M8 5H5v16h14V5h-3M8 3h8v4H8zM8.500 12h7M8.500 16h5", teclado: "M2.500 6h19v12h-19zM6 10v.01M10 10v.01M14 10v.01M18 10v.01M7 14h10", completa: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  hecho: "M5 12.500l4.500 4.500L19 7.500", ayuda: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.300 9.300a2.800 2.800 0 1 1 4 2.500c-.900.400-1.300.900-1.300 1.900M12 16.800v.01", imprime: "M7 9V3h10v6M7 17H4V9h16v8h-3M7 14h10v7H7z",
  pausa: "M8 5v14M16 5v14", grabar: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 15.500a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7z"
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
