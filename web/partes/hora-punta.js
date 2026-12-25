// «Hora punta»: visitas de mentira a la web de un escritorio para ver qué aguanta. Se abre desde «Más opciones» de cada escritorio.
import { alMenos, api, avisar, boton, cuadro, cuando, dialogo, formulario, ganchos, h } from "../nucleo.js";

const SVG = "http://www.w3.org/2000/svg";
const s = (etiqueta, props = {}, ...hijos) => {
  const e = document.createElementNS(SVG, etiqueta);
  for (const [k, v] of Object.entries(props)) e.setAttribute(k, v);
  e.append(...hijos);
  return e;
};
const num = (v, sufijo = "") => v == null ? "–" : Math.round(v).toLocaleString("es-ES") + sufijo;

// Una gráfica por unidad, todas con el mismo eje de tiempo. Nunca dos escalas en la misma.
function grafica(titulo, serie, segundos, lineas, unidad, tope) {
  const W = 320, H = 92, abajo = H - 4;
  const max = tope || Math.max(1, ...serie.flatMap((p) => lineas.map(([k]) => p[k] ?? 0)));
  const x = (t) => 2 + (W - 4) * t / Math.max(1, segundos - 1), y = (v) => abajo - (H - 12) * Math.min(v, max) / max;
  const dibujo = s("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", "aria-hidden": "true" }, s("line", { x1: 0, x2: W, y1: abajo, y2: abajo, class: "eje" }), s("line", { x1: 0, x2: W, y1: y(max), y2: y(max), class: "eje" }));
  lineas.forEach(([k], i) => {
    let d = "", suelto = true;
    for (const p of serie) { if (p[k] == null) { suelto = true; continue; } d += `${suelto ? "M" : "L"}${x(p.t).toFixed(1)} ${y(p[k]).toFixed(1)}`; suelto = false; }
    dibujo.append(s("path", { d: d || "M0 0", class: "linea s" + i }));
  });
  const ultimo = serie.at(-1) || {};
  const dicho = lineas.map(([k, n]) => `${n}: ahora ${num(ultimo[k], unidad)}, como mucho ${serie.some((p) => p[k] != null) ? num(Math.max(...serie.map((p) => p[k] ?? 0)), unidad) : "–"}`).join(". ");
  return h("figure", { class: "hp-grafica" }, h("figcaption", {}, h("strong", {}, titulo), h("span", { class: "tenue" }, "hasta " + num(max, unidad))),
    serie.length && !serie.some((p) => lineas.some(([k]) => p[k] != null)) ? h("p", { class: "tenue" }, "Sin datos.") : h("div", { role: "img", "aria-label": `${titulo}. ${dicho}.` }, dibujo),
    lineas.length > 1 && h("p", { class: "hp-leyenda" }, lineas.map(([, n], i) => h("span", {}, h("i", { class: "s" + i, "aria-hidden": "true" }), n))));
}

function graficas(x, segundos) {
  const serie = x.serie || [], largo = Math.max(segundos, serie.length);
  return h("div", { class: "hp-graficas" },
    grafica("Visitas por segundo", serie, largo, [["contestadas", "Contestadas"], ["errores", "Con error"]], ""),
    grafica("Tiempo de respuesta", serie, largo, [["mitad", "La mitad tarda menos de"], ["casi_todas", "El 95 % tarda menos de"]], " ms"),
    grafica("Escritorio", serie, largo, [["cpu", "Procesador"], ["ram", "Memoria"]], " %", 100));
}
const tabla = (x) => h("details", { "data-k": "tabla" }, h("summary", {}, "Ver los datos en una tabla"), cuadro(["Segundo", "A la vez", "Contestadas", "Errores", "Mitad", "95 %", "Procesador", "Memoria"],
  (x.serie || []).map((p) => [p.t + 1, p.a_la_vez, p.contestadas, p.errores, num(p.mitad, " ms"), num(p.casi_todas, " ms"), num(p.cpu, " %"), num(p.ram, " %")])));
const TOTALES = [["bien", "bien"], ["redirigidas", "redirecciones (no se siguen)"], ["error_peticion", "con error 4xx"], ["error_web", "con error 5xx"], ["cortadas", "sin respuesta"], ["tarde", "sin contestar a tiempo"]];
const totales = (t = {}) => h("p", { class: "tenue" }, "Visitas: " + (TOTALES.filter(([k]) => t[k]).map(([k, n]) => `${num(t[k])} ${n}`).join(", ") || "todavía ninguna") + ".");

const resultado = (p) => h("div", { class: "hp-resultado" },
  h("h3", {}, `${p.nombre_nivel}, puerto ${p.puerto}${p.ruta !== "/" ? ", " + p.ruta : ""}`), h("p", { class: "tenue" }, cuando(p.cuando)),
  p.aviso && h("p", { class: "nota" }, p.aviso), h("p", { class: "nota guia" }, p.resumen), p.comparacion && h("p", {}, h("strong", {}, p.comparacion)),
  totales(p.totales), graficas(p, p.segundos), tabla(p));

async function abrir(e) {
  let d;
  try { d = await api("hora-punta/" + e.id); } catch (err) { return avisar(err.message, true); }
  let reloj = 0, pedida = d.en_curso ? d.pruebas.length : -1, visto = null, cerrado = false;
  const zona = h("div"), historia = h("div"), estado = h("p", { class: "hp-estado", role: "status" });
  const parar = boton("parar", "Parar la prueba", "parar", async () => { parar.disabled = true; try { await api(`hora-punta/${e.id}/parar`, "POST"); await mirar(); } catch (err) { avisar(err.message, true); } });
  const f = formulario([
    ["nivel", "Prueba", { opciones: d.niveles.map((n) => [n.id, `${n.nombre}: hasta ${n.visitas} a la vez, ${n.segundos} s`]), value: "tranquilo" }],
    [["puerto", "Puerto", { opciones: d.puertos.map((p) => [String(p), String(p)]), value: String(d.pruebas[0]?.puerto || 8000) }],
      ["ruta", "Ruta", { value: d.pruebas[0]?.ruta || "/", maxlength: 100, pattern: "/[A-Za-z0-9._~?=&\\/\\-]*", autocapitalize: "none", spellcheck: "false" }]],
  ], "Empezar", async (v) => {
    pedida = d.pruebas.length;
    await api("hora-punta/" + e.id, "POST", { nivel: v.nivel, puerto: +v.puerto, ruta: v.ruta });
    visto = null; await mirar(); parar.focus();
  });
  const lista = () => historia.replaceChildren(d.pruebas.length ? h("details", { open: true }, h("summary", {}, `Últimas pruebas (${d.pruebas.length})`), h("ul", { class: "hp-lista" }, d.pruebas.map((p) => h("li", {},
    h("button", { type: "button", class: "suave", onclick: () => { visto = p; pintar(); zona.scrollIntoView({ block: "nearest" }); } }, `${cuando(p.cuando)} · ${p.nombre_nivel} · ${p.aguanta == null ? "sin dato" : "aguanta " + p.aguanta}`))))) : "");
  const pintar = () => {
    const v = d.en_curso, abierta = zona.querySelector("details")?.open;
    estado.classList.toggle("oida", !v && !d.motivo);
    f.hidden = !!v || !!d.motivo; parar.hidden = !v; if (!v) parar.disabled = false;
    if (v) {
      const u = v.serie.at(-1);
      estado.textContent = v.aviso || "Probando…";
      zona.replaceChildren(h("p", { class: "hp-cifras" }, [["A la vez", num(u?.a_la_vez)], ["Por segundo", num(u && u.contestadas + u.errores)], ["La mitad", num(u?.mitad, " ms")], ["95 %", num(u?.casi_todas, " ms")], ["Errores", num(u?.errores)]].map(([n, x]) => h("span", {}, h("strong", {}, x), h("small", { class: "tenue" }, n)))),
        graficas(v, d.niveles.find((n) => n.id === v.nivel)?.segundos || 60), totales(v.totales));
    } else {
      // Solo cambia al terminar: así el lector de pantalla lo dice una vez.
      const p = visto || d.pruebas[0], dicho = d.motivo || (pedida >= 0 && !visto && p ? p.resumen : "");
      if (estado.textContent !== dicho) estado.textContent = dicho;
      zona.replaceChildren(p ? resultado(p) : h("p", { class: "tenue" }, "Todavía no se ha hecho ninguna prueba."));
    }
    const t = zona.querySelector("details"); if (t) t.open = !!abierta;
  };
  const mirar = async () => {
    clearTimeout(reloj);
    if (cerrado) return;
    const antes = !!d.en_curso;
    try { d = await api("hora-punta/" + e.id); } catch (err) { estado.textContent = err.message; reloj = setTimeout(mirar, 3000); return; }
    pintar(); if (antes || !d.en_curso) lista();
    if (d.en_curso) reloj = setTimeout(mirar, 1000);
  };
  const x = dialogo(`Hora punta · ${e.nombre}`,
    h("p", { class: "tenue" }, (d.propio ? "El portal visita la web de tu escritorio" : `El portal visita la web del escritorio de ${d.persona}`) + " como si entrara mucha gente, poco a poco y con tope, y mide qué aguanta. La web tiene que escuchar en todas las direcciones (0.0.0.0)."),
    f, parar, estado, zona, historia,
    h("div", { class: "fila pie" }, alMenos("docente") && h("button", { type: "button", class: "suave", onclick: verClase }, "Resultados de la clase"), h("button", { type: "button", onclick: () => x.close() }, "Cerrar")));
  x.classList.add("hp");
  x.addEventListener("close", (ev) => { if (ev.target === x) { cerrado = true; clearTimeout(reloj); } });
  pintar(); lista();
  if (d.en_curso) reloj = setTimeout(mirar, 1000);
}

async function verClase() {
  let l;
  try { l = await api("hora-punta"); } catch (err) { return avisar(err.message, true); }
  const x = dialogo("Hora punta · resultados de la clase", h("p", { class: "tenue" }, "La última prueba de cada escritorio."),
    l.length ? cuadro(["Persona", "Escritorio", "Prueba", "Aguanta", "Resultado"], l.map((p) => [p.persona, p.nombre, h("span", {}, p.nombre_nivel, h("small", { class: "tenue debajo" }, cuando(p.cuando))), p.aguanta == null ? "–" : String(p.aguanta), p.resumen]))
      : h("p", {}, "Nadie ha hecho todavía ninguna prueba."),
    h("div", { class: "fila pie" }, h("button", { type: "button", onclick: () => x.close() }, "Cerrar")));
  x.classList.add("hp");
}

ganchos.opciones.push((e) => e.estado === "listo" && !e.limitado ? [["Hora punta", () => abrir(e)]] : []);

// Administración: en «Servidor», los topes. Solo se pueden bajar.
ganchos.servidor.push(() => h("div", { class: "caja" }, h("h2", {}, "Hora punta"), h("p", { class: "tenue" }, "Las visitas de mentira a las webs de los escritorios tienen topes fijos. Aquí se pueden bajar."),
  h("button", { type: "button", class: "suave", "data-k": "hp-topes", onclick: async () => {
    let t;
    try { t = await api("hora-punta/topes"); } catch (err) { return avisar(err.message, true); }
    const campo = (k, n, min, max) => [k, n, { type: "number", min, max, value: String(t[k]) }];
    const x = dialogo("Topes de «Hora punta»", formulario([campo("visitas", "Visitas a la vez (de 1 a 50)", 1, 50), campo("por_segundo", "Visitas por segundo (de 1 a 200)", 1, 200), campo("segundos", "Segundos por prueba (de 3 a 60)", 3, 60)], "Guardar",
      async (v) => { await api("hora-punta/topes", "POST", { visitas: +v.visitas, por_segundo: +v.por_segundo, segundos: +v.segundos }); x.close(); avisar("Guardado."); },
      h("button", { type: "button", class: "suave", onclick: () => x.close() }, "Cancelar")));
  } }, "Cambiar los topes")));
