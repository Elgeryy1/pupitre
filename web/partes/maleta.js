// Maleta forense, dentro de «Prácticas»: la tarjeta de quien investiga y el seguimiento del docente.
import { api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, dialogo, h, intentar, menuDe, pintar, vacio, consultar } from "../nucleo.js";
import { campos, destinatarios, envio, equipo, leer } from "./despliegues.js";
import { cuantos } from "./tarea.js";
import { senal } from "./practica.js";

let lista = [], mias = [], detalle = null, casos = null, recargar = () => {};
// Lo que se está escribiendo no se pierde al volver a pintar.
const borradores = new Map();
const MONTAJE = { listo: "Montado", montando: "Montando", pendiente: "Pendiente", error: "No se ha podido" };

export async function cargarMaletas(docente, id, volver) {
  recargar = volver;
  const suyas = await api("maletas/mias");
  mias = suyas;
  if (!docente) return;
  lista = await api("maletas");
  detalle = id && lista.some((x) => x.id === id) ? await api("maletas/" + encodeURIComponent(id)) : null;
}
export const estadoMaletas = () => [lista, mias, detalle].map((x) => JSON.stringify(x, (k, v) => k === "ahora" ? 0 : v));
export const esMaleta = (id) => lista.some((x) => x.id === id);
// Cuánto tardar en volver a preguntar, si hay algo moviéndose.
export const esperaMaletas = () => mias.some((x) => x.ocupado || x.montaje === "montando") || detalle?.personas.some((x) => x.montaje === "montando") ? 1200
  : mias.some((x) => x.montaje === "pendiente") || detalle ? 6000 : 0;

const orden = async (id, que, d, bien) => { const r = await intentar(() => api(`maletas/${id}/${que}`, "POST", d || {}), bien); await recargar(); return r; };
const escribe = (clave, e, valor = "") => { e.value = borradores.has(clave) ? borradores.get(clave) : valor; e.dataset.k = clave; e.addEventListener("input", () => borradores.set(clave, e.value)); return e; };
const dura = (s) => s < 60 ? "menos de un minuto" : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`;
const CUSTODIA = { intacta: ["si", "Intacta"], cambiada: ["no", "Cambiada"], falta: ["no", "Ya no está"] };
const sello = (s) => { const [c, t] = CUSTODIA[s.ahora] || ["duda", "Sin comprobar"]; return h("li", {}, h("span", { class: "senal-pp " + c, "aria-hidden": "true" }, c === "si" ? "✓" : "✗"), h("span", { class: "hueco" }, h("strong", {}, s.ruta), h("code", { class: "resumen-mf" }, s.sha),
  h("span", { class: "tenue" }, `${t} · sellada ${cuando(s.cuando)} · comprobada ${cuando(s.comprobada)}`), !s.original && h("span", { class: "pista" }, "Se selló cuando ya no era el archivo que se montó."))); };

function pregunta(x, p) {
  const id = `mf-${x.id}-${p.id}`, cerrada = p.bien === true || p.quedan <= 0 || !!x.solucion;
  if (cerrada) borradores.delete(id);
  const entrada = escribe(id, h("input", { id, maxlength: 80, placeholder: p.ayuda, autocomplete: "off", autocapitalize: "none", spellcheck: "false", disabled: cerrada }), p.respuesta || "");
  const enviar = async (ev) => {
    ev.preventDefault();
    const r = await intentar(() => api(`maletas/${x.id}/responder`, "POST", { pregunta: p.id, respuesta: entrada.value }));
    if (r) { borradores.delete(id); avisar(r.bien ? "Bien." : `No es eso. ${cuantos(r.quedan, "intento más", "intentos más")}.`, !r.bien); }
    await recargar();
  };
  return h("li", {}, h("form", { class: "pregunta-mf", onsubmit: enviar }, h("label", { for: id }, p.texto), h("div", { class: "fila" }, p.bien != null && senal(p.bien, p.bien ? "Bien" : "Mal"), entrada,
    !cerrada && h("button", { "data-k": "r" + id }, "Responder")), h("span", { class: "tenue" }, p.bien ? "Correcta." : p.quedan <= 0 ? "Sin más intentos." : `${cuantos(p.quedan, "intento", "intentos")}.`)));
}

/** La tarjeta del alumnado; nada si ese reparto no es una maleta. */
export function tarjetaMaleta(id) {
  const x = mias.find((y) => y.id === id);
  if (!x) return null;
  const parada = x.escritorio_estado !== "listo", clave = "mf-" + x.id;
  const estado = x.montaje === "listo" ? "El caso está en /srv/maleta, dentro de tu escritorio." : x.montaje === "error" ? x.aviso
    : parada ? "Inicia tu escritorio y se montará solo." : "Montando el caso en tu escritorio…";
  const ruta = escribe(clave + "-ruta", h("input", { id: clave + "-ruta", maxlength: 160, placeholder: "var/log/auth.log", autocapitalize: "none", spellcheck: "false", required: true }));
  const sha = escribe(clave + "-sha", h("input", { id: clave + "-sha", maxlength: 160, placeholder: "64 letras y números", autocapitalize: "none", spellcheck: "false", required: true }));
  const texto = escribe(clave + "-fin", h("textarea", { id: clave + "-fin", rows: 5, maxlength: 2000, disabled: !!x.solucion }), x.conclusiones || "");
  const sellar = async (ev) => { ev.preventDefault(); if (await orden(x.id, "sellar", { ruta: ruta.value, sha: sha.value })) { borradores.delete(clave + "-ruta"); borradores.delete(clave + "-sha"); } };
  return h("article", { class: "caja practica maleta-mf" }, h("div", {}, h("h3", {}, x.titulo), h("span", { class: "tenue" }, "Maleta forense" + (x.de ? " · " + x.de : ""))),
    h("details", { open: !x.empezada, "data-k": "en" + clave }, h("summary", {}, "El encargo"), h("p", { class: "escrito" }, x.enunciado)),
    h("p", { class: "nota" + (x.montaje === "error" ? " mal" : " guia"), role: "status" }, estado),
    x.pistas.map((t) => h("p", { class: "nota" }, h("strong", {}, "Pista: "), t)),
    !x.empezada && !x.solucion && h("div", { class: "fila" }, h("button", { "data-k": "em" + clave, disabled: x.montaje !== "listo", onclick: () => orden(x.id, "empezar") }, "Empezar"), h("span", { class: "tenue" }, "Desde ese momento cuenta el tiempo.")),
    x.empezada && !x.solucion && h("section", {}, h("h4", {}, "Cadena de custodia"), h("p", { class: "tenue" }, "Sella cada prueba con su resumen SHA-256: si alguien la cambia después, el resumen ya no coincide y se nota."),
      h("form", { class: "sellar-mf", onsubmit: sellar }, h("label", { for: clave + "-ruta" }, "Archivo, desde /srv/maleta"), ruta, h("label", { for: clave + "-sha" }, "Lo que escribe sha256sum"), sha,
        h("div", { class: "fila" }, h("button", { "data-k": "se" + clave, disabled: x.ocupado || x.montaje !== "listo" }, x.ocupado ? "Mirando…" : "Sellar"), x.sellos.length > 0 && h("button", { type: "button", class: "suave", "data-k": "cu" + clave, disabled: x.ocupado || x.montaje !== "listo", onclick: () => orden(x.id, "custodia") }, "Comprobar custodia"))),
      x.aviso_sello && h("p", { class: "nota mal", role: "alert" }, x.aviso_sello), x.sellos.length > 0 && h("ul", { class: "criterios" }, x.sellos.map(sello))),
    x.preguntas.length > 0 && h("section", {}, h("h4", {}, "Preguntas"), h("ol", { class: "preguntas-mf" }, x.preguntas.map((p) => pregunta(x, p)))),
    x.empezada && h("section", {}, h("label", { for: clave + "-fin" }, "Conclusiones para tu docente: qué pasó, cómo lo sabes y qué harías para que no se repita"), texto,
      !x.solucion && h("div", { class: "fila" }, h("button", { class: "suave", "data-k": "co" + clave, onclick: async () => { if (await orden(x.id, "conclusiones", { texto: texto.value }, "Guardadas.")) borradores.delete(clave + "-fin"); } }, "Guardar conclusiones"))),
    x.solucion && h("section", { class: "nota guia" }, h("h4", {}, "La solución"), h("ol", {}, x.solucion.map((s) => h("li", {}, h("strong", {}, s.texto + " " + s.respuesta), h("p", {}, s.como))))));
}

// ---- Docente
async function nueva() {
  casos ||= await consultar(() => api("maletas/casos"));
  if (!casos) return;
  const plantillas = datos.plantillas.filter((p) => p.estado === "lista" && p.activa && !(p.so || "").startsWith("win")).map((p) => [p.id, p.nombre]), mios = (datos.despliegues || []).filter((d) => !d.borrando);
  const para = destinatarios(), caso = campo(["caso", "Caso", { opciones: casos.map((c) => [c.id, c.titulo]) }]), que = h("p", { class: "tenue" }, casos[0].que), donde = campo(["despliegue", "¿Dónde la hacen?", { opciones: [["", "En escritorios nuevos, uno por persona"], ...mios.map((d) => [d.id, `En los del despliegue «${d.nombre}»`])] }]);
  const nuevos = h("div", {}, h("h3", {}, "¿Para quién?"), para.nodo, h("h3", {}, "Escritorio de cada persona (Debian o Ubuntu)"), campo(["plantilla", "Plantilla", { opciones: plantillas }]), campos([...equipo({ red: "aislada" }), ["encender", "Iniciar los escritorios al terminar", { type: "checkbox", checked: true }]], "mf"));
  caso.querySelector("select").addEventListener("change", (e) => { que.textContent = casos.find((c) => c.id === e.target.value).que; });
  donde.querySelector("select").addEventListener("change", (e) => { nuevos.hidden = !!e.target.value; for (const c of nuevos.querySelectorAll("input,select")) c.disabled = !!e.target.value; });
  envio("Nueva maleta forense", [h("p", {}, "Un incidente inventado que cada persona investiga en su escritorio, con sus propios nombres, horas y direcciones."), caso, que, donde, nuevos], "Repartir", async () => {
    const v = donde.querySelector("select").value;
    const r = await api("maletas", "POST", v ? { caso: caso.querySelector("select").value, despliegue: v } : { ...leer(nuevos), caso: caso.querySelector("select").value, para: para.leer() });
    for (const f of r.fallos || []) avisar(typeof f === "string" ? f : `${f.nombre}: ${f.error}`, true);
    location.hash = "practicas/" + r.id;
  }, "ancho");
}
export const botonMaleta = () => h("button", { class: "suave", onclick: nueva }, "Maleta forense");
export function seccionMaletas() {
  if (!lista.length) return null;
  const t = cuadro(["Caso", "Empezadas", "Terminadas", ""], lista.map((x) => [h("div", {}, h("a", { href: "#practicas/" + x.id }, h("strong", {}, x.titulo)), h("div", { class: "tenue" }, `${x.para || "Sin escritorios"} · ${cuando(x.creado)}`)),
    `${x.empezadas} de ${x.personas}`, `${x.terminadas} de ${x.personas}`, h("td", { class: "fin" }, h("a", { class: "boton suave", href: "#practicas/" + x.id }, "Abrir"))]));
  t.classList.add("lista-pp");
  return [h("h2", { class: "titulo-pp" }, "Maletas forenses"), t];
}

function darPista(id, persona, antes, quien) {
  const t = h("textarea", { id: "mf-pista", rows: 3, maxlength: 300 }); t.value = antes || "";
  envio("Pista para " + quien, [h("label", { for: "mf-pista" }, "Pista. Vacía la quita."), t], "Guardar", async () => { await api(`maletas/${id}/pista`, "POST", { persona, texto: t.value }); avisar("Pista guardada."); await recargar(); });
}

function verPersona(t, p) {
  const d = dialogo(`${p.nombre}: ${t.titulo}`,
    p.aviso && h("p", { class: "nota" }, p.aviso),
    !p.solucion ? h("p", { class: "tenue" }, "Todavía no tiene el caso.") : h("ul", { class: "bloques" }, t.preguntas.map((q) => { const r = p.respuestas[q.id], s = p.solucion.find((z) => z.id === q.id); return h("li", {}, senal(r ? r.bien : null), h("strong", {}, q.texto),
      h("span", { class: "tenue" }, r ? cuantos(r.usados, "intento", "intentos") : "Sin responder"), h("div", { class: "ojo" }, r && h("div", { class: "escrito" }, "Ha puesto: " + r.texto), h("div", {}, `Es: ${s.respuesta}. ${s.como}`))); })),
    p.sellos?.length > 0 && [h("h3", {}, "Pruebas selladas"), h("ul", { class: "criterios" }, p.sellos.map(sello))],
    p.conclusiones && [h("h3", {}, "Conclusiones"), h("p", { class: "escrito" }, p.conclusiones)],
    h("div", { class: "fila pie" }, p.solucion && h("button", { class: "suave", onclick: () => { d.close(); darPista(t.id, p.persona, p.pista, p.nombre); } }, "Dar una pista"),
      p.escritorio && h("a", { class: "boton suave", href: "/consola?id=" + p.escritorio, target: "_blank", rel: "noopener" }, "Abrir su escritorio"),
      p.solucion && h("button", { class: "suave", onclick: () => { d.close(); confirmar("Volver a montar el caso", "Se reescribe /srv/maleta en su escritorio y se quitan sus sellos. Sus respuestas se quedan.", "Volver a montar", () => orden(t.id, "montar", { persona: p.persona }, "Se monta en cuanto esté en marcha.")); } }, "Volver a montar"),
      h("button", { onclick: () => d.close() }, "Cerrar")));
  d.classList.add("ancho");
}

export function detalleMaleta(id) {
  const t = detalle, vuelve = h("a", { class: "boton suave", href: "#practicas" }, "Todas las prácticas");
  if (!t || t.id !== id) return [cinta("Maleta forense", ""), h("p", { class: "cargando" }, "Cargando…")];
  const eliminar = () => confirmar(`Eliminar «${t.titulo}»`, "Se borran las respuestas, los sellos y las conclusiones de todo el mundo. Los escritorios se quedan.", "Eliminar", async () => { if (await intentar(() => api("repartos/" + t.id, "DELETE"), "Eliminada.")) location.hash = "practicas"; });
  const solucion = () => t.solucion ? orden(t.id, "solucion", { visible: false }, "Solución oculta.")
    : confirmar("Enseñar la solución", "Cada persona verá la suya explicada y ya no podrá responder ni cambiar sus conclusiones.", "Enseñar", () => orden(t.id, "solucion", { visible: true }, "Ya la ven."));
  const tiempo = (p) => p.empezada ? dura((p.terminada || t.ahora) - p.empezada) + (p.terminada ? "" : " (en ello)") : "–";
  return [cinta(t.titulo, t.para ? `Maleta forense repartida en «${t.para}»` : "Sus escritorios ya no existen"),
    h("div", { class: "util" }, vuelve, h("span", { class: "hueco" }), h("button", { class: "suave", "data-k": "mfp", onclick: () => darPista(t.id, null, t.pista, "toda la clase") }, "Pista para la clase"),
      h("button", { class: "suave", "data-k": "mfc", onclick: () => orden(t.id, "comprobar", {}, "Comprobando las pruebas selladas.") }, "Comprobar custodia"), boton("practicas", t.solucion ? "Ocultar la solución" : "Enseñar la solución", null, solucion, { "data-k": "mfs" }),
      menuDe("mf" + t.id, [["Volver a montar a todos", () => confirmar("Volver a montar a todos", "Se reescribe /srv/maleta en cada escritorio y se quitan los sellos.", "Volver a montar", () => orden(t.id, "montar", {}, "Se monta en los que estén en marcha."))], ["Eliminar la maleta", eliminar, true]])),
    t.pista && h("p", { class: "nota guia" }, "Pista para la clase: " + t.pista),
    !t.personas.length ? vacio("Nadie todavía", "Cuando tengan su escritorio en marcha, aquí verás cómo van.") : h("div", { class: "tabla clase-pp" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "persona" }, "Persona"), h("th", {}, "Caso"), (t.preguntas || []).map((q, i) => h("th", { class: "c", title: q.texto, "aria-label": q.texto }, i + 1)), ["Tiempo", "Pruebas", ""].map((x) => h("th", {}, x)))),
      h("tbody", {}, t.personas.map((p) => h("tr", {}, h("td", { class: "persona" }, h("strong", {}, p.nombre), h("div", { class: "tenue" }, p.grupo)), h("td", {}, h("span", { class: "chapa " + (p.montaje === "montando" ? "paso" : p.montaje === "error" ? "error" : p.montaje === "listo" ? "listo" : "") }, MONTAJE[p.montaje]), p.aviso && h("div", { class: "tenue" }, p.aviso)),
        (t.preguntas || []).map((q) => { const r = p.respuestas?.[q.id]; return h("td", { class: "c" }, r ? senal(r.bien) : h("span", { class: "tenue" }, "–")); }), h("td", { class: "num" }, tiempo(p)),
        h("td", {}, p.sellos?.length ? cuantos(p.sellos.length, "sellada", "selladas") : "–", p.sellos?.some((s) => s.ahora !== "intacta") && h("div", { class: "pista" }, "Alguna ha cambiado")),
        h("td", { class: "fin" }, h("button", { class: "suave corta", "data-k": "mfv" + p.persona, "aria-label": "Ver a " + p.nombre, onclick: () => verPersona(t, p) }, "Ver"))))))),
  ];
}
