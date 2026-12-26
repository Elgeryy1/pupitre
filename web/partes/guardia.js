// Empresa de guardia: los guiones y los turnos de quien da clase, y la bandeja del alumnado.
import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, dialogo, ganchos, h, intentar, menuDe, pintar, vacio, yo, consultar } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { envio } from "./despliegues.js";
import { unCampo, unicos } from "./practicas.js";
import { parte, reloj, semaforo, turno } from "./guardia-vista.js";

let portada = null, mias = null, detalle = null, tipos = null, espera;
const ruta = () => location.hash.slice(1).split("/"), aqui = () => ruta()[0] === "guardia", idActual = () => aqui() ? ruta()[1] : null;
const borradores = new Map();

async function cargar() {
  clearTimeout(espera);
  if (!yo || !aqui()) return;
  const id = idActual(), antes = JSON.stringify([portada, mias, detalle]);
  try {
    if (!alMenos("docente")) mias = await api("guardia/mias");
    else if (id) { const d = await api("guardia/turnos/" + encodeURIComponent(id)); if (idActual() !== id) return; detalle = d; }
    else [portada, mias] = [await api("guardia"), await api("guardia/mias")];
  } catch (e) { if (id && idActual() === id) detalle = { id, error: e.message }; }
  if (JSON.stringify([portada, mias, detalle]) !== antes) pintar(true);
  const vivo = (x) => x.estado !== "terminado";
  if (mias?.some(vivo) || (detalle && !detalle.error && (vivo(detalle) || detalle.limpiar))) espera = setTimeout(cargar, 3000);
}
ganchos.datos.push(cargar);
addEventListener("hashchange", () => { detalle = null; cargar(); });
const hacer = async (f, bien) => { const r = await intentar(f, bien); await cargar(); return r; };
const atender = (t, m, d, clave) => hacer(async () => { const r = await api(`guardia/turnos/${t.id}/incidencias/${m.id}`, "POST", d); borradores.delete(clave); return r; });

// ---- Editor
const area = (nombre, etiqueta, valor, filas, max, mas = {}) => {
  const c = campo([nombre, etiqueta, { filas }]), t = c.querySelector("textarea");
  t.value = valor || ""; t.required = false; t.maxLength = max; Object.entries(mas).forEach(([k, v]) => t.setAttribute(k, v)); return c;
};
const codigo = (nombre, etiqueta, valor) => area(nombre, etiqueta, valor, 4, 8000, { spellcheck: "false", class: "codigo-gd" });
const quitar = (lista, caja, texto) => h("button", { type: "button", class: "suave", "aria-label": texto, onclick: () => { lista.splice(lista.findIndex((z) => z.caja === caja()), 1); caja().remove(); } }, "Quitar");

// Qué se mira: el tipo y sus campos, los mismos que en las prácticas.
function mira(x = {}) {
  const c = x.comprobacion || { tipo: "servicio" }, suyos = h("div", {}), t = campo(["tipo", "Qué se mira", { opciones: tipos.map((y) => [y.tipo, y.titulo]), value: c.tipo }]), select = t.querySelector("select");
  const tipo = () => tipos.find((y) => y.tipo === select.value);
  const poner = (v) => { suyos.replaceChildren(...tipo().campos.map((f) => unCampo(f, v))); unicos(suyos); };
  select.addEventListener("change", () => poner({})); const nodo = unicos(h("div", {}, t, suyos)); poner(c);
  return { nodo, leer: () => {
    const d = { tipo: select.value };
    for (const f of tipo().campos) { const i = suyos.querySelector(`[name="${f.nombre}"]`); d[f.nombre] = f.clase === "si" ? i.checked : f.clase === "entero" ? (i.value === "" ? null : +i.value) : i.value; }
    return { tiempo: x.tiempo || 8, comprobacion: d };
  } };
}

function servicio(lista, x = {}) {
  const m = mira(x), nombre = campo(["nombre", "Nombre que verá el alumnado", { maxlength: 40, value: x.nombre || "" }]);
  const yoCaja = unicos(h("fieldset", { class: "caja" }, h("legend", {}, "Servicio"), nombre, m.nodo)); yoCaja.append(quitar(lista, () => yoCaja, "Quitar este servicio"));
  return { caja: yoCaja, leer: () => ({ id: x.id, nombre: nombre.querySelector("input").value, ...m.leer() }) };
}

function suceso(lista, x = {}) {
  const chequeos = [], donde = h("div", {});
  const otro = (c) => { const m = mira(c), caja = h("div", { class: "chequeo-gd" }, m.nodo); const y = { caja, leer: m.leer }; caja.append(quitar(chequeos, () => caja, "Quitar esta comprobación")); chequeos.push(y); donde.append(caja); };
  const numero = (n, e, v) => campo([n, e, { type: "number", min: 0, max: 240, value: String(v) }]);
  const arriba = [h("div", { class: "dos" }, numero("minuto", "En qué minuto pasa", x.minuto ?? 0), numero("plazo", "Plazo en minutos (0: sin plazo)", x.plazo ?? 15)),
    h("div", { class: "dos" }, campo(["de", "Escribe", { opciones: [["jefe", "El jefe o la jefa"], ["cliente", "Un cliente"]], value: x.de || "jefe" }]), campo(["prioridad", "Prioridad", { opciones: [["alta", "Alta"], ["media", "Media"], ["baja", "Baja"]], value: x.prioridad || "media" }])),
    h("div", { class: "dos" }, campo(["quien", "Firma", { maxlength: 40, required: false, value: x.quien || "" }]), campo(["asunto", "Asunto", { maxlength: 80, value: x.asunto || "" }])),
    area("texto", "Mensaje (vacío solo si es una avería sin aviso)", x.texto, 3, 600)];
  const averia = h("details", { class: "mas" }, h("summary", {}, "Avería que se provoca dentro del equipo"),
    h("p", { class: "tenue" }, "Cuatro guiones de sh que se ejecutan como administración. «Ver si está puesta» sale con 0 si lo está y con 3 si no. Vacíos: no hay avería."),
    codigo("puesta", "Ver si está puesta", x.averia?.puesta), codigo("romper", "Romper", x.averia?.romper), codigo("arreglar", "Arreglar (la solución)", x.averia?.arreglar), codigo("limpiar", "Limpiar al final", x.averia?.limpiar));
  const caja = unicos(h("fieldset", { class: "caja" }, h("legend", {}, "Suceso"), arriba, h("h4", {}, "Cómo se sabe que está resuelto"), h("p", { class: "tenue" }, "Sin comprobaciones, vale lo que conteste y marque."), donde,
    h("button", { type: "button", class: "suave", onclick: () => otro() }, "Añadir comprobación"), averia));
  caja.append(quitar(lista, () => caja, "Quitar este suceso"));
  (x.resuelta || []).forEach(otro);
  const v = (n) => caja.querySelector(`:scope [name="${n}"]`).value;
  return { caja, leer: () => {
    const a = Object.fromEntries(["puesta", "romper", "arreglar", "limpiar"].map((n) => [n, v(n)]));
    return { id: x.id, minuto: +v("minuto"), plazo: +v("plazo"), de: v("de"), prioridad: v("prioridad"), quien: v("quien"), asunto: v("asunto"), texto: v("texto"), resuelta: chequeos.map((c) => c.leer()), averia: Object.values(a).some((t) => t.trim()) ? a : null };
  } };
}

async function editar(id, desde) {
  const x = await consultar(async () => { tipos ||= await api("practicas/tipos"); return id ? api("guardia/guiones/" + id) : { servicios: [{}], sucesos: [{}], ...desde }; });
  if (!x) return;
  const listas = [[], []], nodos = [h("div", {}), h("div", {})];
  const poner = (n, f, y) => { const c = f(listas[n], y); listas[n].push(c); nodos[n].append(c.caja); return c; };
  const anadir = (n, f, texto) => h("button", { type: "button", class: "suave", onclick: () => { const c = poner(n, f); c.caja.scrollIntoView({ block: "center" }); c.caja.querySelector("input,select").focus(); } }, icono("mas"), texto);
  const arriba = h("div", {}, h("div", { class: "dos" }, campo(["titulo", "Título", { maxlength: 60, value: x.titulo || "" }]), campo(["empresa", "Empresa (inventada)", { maxlength: 60, value: x.empresa || "" }])), area("descripcion", "Qué es la empresa y qué hay en el equipo", x.descripcion, 3, 600));
  const prepara = h("details", { class: "mas" }, h("summary", {}, "Montar la empresa en el equipo"), h("p", { class: "tenue" }, "Opcional. Si montas algo, di también cómo se quita. Solo Linux."),
    codigo("montaje", "Guion que la monta", x.montaje), codigo("desmontaje", "Guion que la quita", x.desmontaje));
  x.servicios.forEach((y) => poner(0, servicio, y)); x.sucesos.forEach((y) => poner(1, suceso, y));
  const v = (n) => (arriba.querySelector(`[name="${n}"]`) || prepara.querySelector(`[name="${n}"]`)).value;
  envio(id ? "Editar guion" : "Nuevo guion", [h("p", { class: "nota" }, "Los guiones se ejecutan como administración en los escritorios del alumnado. Lee los que no hayas escrito."), arriba, prepara,
    h("h3", {}, "Servicios que se vigilan"), nodos[0], anadir(0, servicio, "Añadir servicio"), h("h3", {}, "Lo que va pasando"), nodos[1], anadir(1, suceso, "Añadir suceso")], "Guardar", async () => {
    const d = { titulo: v("titulo"), empresa: v("empresa"), descripcion: v("descripcion"), montaje: v("montaje"), desmontaje: v("desmontaje"), servicios: listas[0].map((c) => c.leer()), sucesos: listas[1].map((c) => c.leer()) };
    await api("guardia/guiones" + (id ? "/" + id : ""), "POST", d); avisar(id ? "Guardado. Los turnos ya lanzados no cambian." : "Guion creado."); cargar();
  }, "ancho");
}

async function ejemplos() {
  const l = await consultar(() => api("guardia/ejemplos")); if (!l) return;
  const d = dialogo("Guiones de ejemplo", h("ul", { class: "bloques-gd" }, l.map((x) => h("li", {}, h("strong", {}, `${x.empresa}: ${x.titulo}`), h("p", { class: "tenue" }, x.descripcion),
    h("button", { class: "suave", onclick: () => { d.close(); editar(null, x); } }, "Verlo y guardarlo")))),
  h("p", { class: "tenue" }, "Para Linux, sin internet. Usan systemd y python3."), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar")));
}

function lanzar(g) {
  if (!portada.destinos.length) return avisar("Antes hace falta un despliegue o una práctica repartida con sus escritorios.", true);
  const donde = campo(["donde", "¿En qué escritorios?", { opciones: portada.destinos.map((d, i) => [String(i), `${d.practica ? `Práctica «${d.practica}»: ` : ""}${d.nombre}, ${d.escritorio}`]) }]);
  const dura = campo(["minutos", "Duración en minutos", { type: "number", min: 5, max: 240, value: String(Math.min(240, Math.max(5, (g.minutos || 0) + 15))) }]);
  envio(`Lanzar «${g.titulo}»`, [donde, dura, h("p", { class: "nota guia" }, "El turno empieza ahora. Solo se mira y se rompe en los escritorios encendidos; si alguno está parado, lo suyo pasa cuando se inicie.")], "Empezar el turno", async () => {
    const d = portada.destinos[+donde.querySelector("select").value];
    const r = await api(`guardia/guiones/${g.id}/lanzar`, "POST", { despliegue: d.despliegue, pieza: d.pieza, minutos: +dura.querySelector("input").value });
    location.hash = "guardia/" + r.id;
  });
}

// ---- El turno, para quien da clase
const orden = (que, d) => api(`guardia/turnos/${detalle.id}/${que}`, "POST", d);
async function persona(q) {
  const x = await consultar(() => api(`guardia/turnos/${detalle.id}/personas/${q.persona}`)); if (!x) return;
  const nota = campo(["nota", "Nota, de 0 a 10", { type: "number", min: 0, max: 10, step: "any", required: false, value: x.nota == null ? "" : String(x.nota) }]), com = area("comentario", "Comentario para " + q.nombre, x.comentario, 3, 2000);
  envio(q.nombre, [x.aviso && h("p", { class: "nota" }, x.aviso), parte({ ...x, nota: null, comentario: "" }), nota, com, h("p", { class: "tenue" }, "La nota y el comentario se ven en cuanto el turno termina."),
    q.escritorio && h("a", { class: "boton suave", href: "/consola?id=" + q.escritorio, target: "_blank", rel: "noopener" }, "Abrir su escritorio")], "Guardar nota", async () => {
    const n = nota.querySelector("input").value;
    await orden("nota", { persona: q.persona, nota: n === "" ? null : +n, comentario: com.querySelector("textarea").value }); avisar("Guardada."); cargar();
  }, "ancho");
}

const vigilado = () => h("p", { class: "nota guia" }, "El vigilante es una ayuda, no una prueba infalible: el alumnado administra su escritorio y puede engañarlo. La nota la pones tú.");

function verTurno() {
  const t = detalle, vuelve = h("a", { class: "boton suave", href: "#guardia" }, "Todos los turnos");
  if (!t) return [cinta("Guardia", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (t.error) return [cinta("Guardia", ""), vacio(t.error, "", vuelve)];
  const sigue = t.estado !== "terminado";
  return [cinta(t.titulo, `${t.empresa} · ${t.para || "Sus escritorios ya no existen"}`),
    h("div", { class: "util" }, vuelve, h("span", { class: "chapa " + (t.estado === "curso" ? "listo" : "") }, reloj(t)), h("span", { class: "hueco" }),
      t.estado === "curso" && h("button", { class: "suave", "data-k": "pausa", onclick: () => hacer(() => orden("pausar"), "En pausa.") }, "Pausar"),
      t.estado === "pausado" && h("button", { "data-k": "pausa", onclick: () => hacer(() => orden("seguir"), "Sigue.") }, "Seguir"),
      sigue && h("button", { class: "suave", onclick: () => confirmar("Terminar el turno", "Ya no llegará nada más ni se podrá contestar. Los escritorios no se tocan.", "Terminar", () => hacer(() => orden("terminar"), "Terminado.")) }, "Terminar"),
      !sigue && h("button", { class: "suave", disabled: !!t.limpiar, onclick: () => confirmar("Limpiar los escritorios", "Se quitan las averías y los archivos de la empresa en los escritorios encendidos.", "Limpiar", () => hacer(() => orden("limpiar"), "Limpiando.")) }, t.limpiar ? "Limpieza pedida" : "Limpiar"),
      menuDe("gd" + t.id, [["Eliminar el turno", () => confirmar("Eliminar el turno", "Se borran sus mensajes, respuestas y notas. Los escritorios se quedan como estén: limpia antes si quieres quitar las averías.", "Eliminar", async () => { if (await intentar(() => api("guardia/turnos/" + t.id, "DELETE"), "Eliminado.")) location.hash = "guardia"; }), true]])),
    vigilado(),
    h("details", { class: "caja mas", "data-k": "sucesos", open: true }, h("summary", {}, "Lo que va pasando"), h("ul", { class: "criterios" }, t.sucesos.map((s) => h("li", {}, h("span", { class: "tenue" }, `min ${s.minuto}`),
      h("span", { class: "hueco" }, s.asunto, s.averia && h("span", { class: "tenue" }, " (avería)")), s.pasado ? h("span", { class: "chapa" }, "Ha pasado") : t.estado === "curso" && h("button", { class: "suave corta", "data-k": "a" + s.id, "aria-label": "Adelantar " + s.asunto, onclick: () => hacer(() => orden("adelantar", { suceso: s.id }), "Adelantado.") }, "Adelantar"))))),
    t.personas.length ? h("div", { class: "tabla clase-gd" }, h("table", {}, h("thead", {}, h("tr", {}, ["Persona", "Servicios", "Resueltas", "Nota", ""].map((x) => h("th", {}, x)))), h("tbody", {}, t.personas.map((q) => h("tr", {},
      h("td", {}, h("strong", {}, q.nombre), h("div", { class: "tenue" }, q.grupo), q.aviso && h("div", { class: "tenue" }, q.aviso)),
      h("td", {}, h("ul", { class: "criterios" }, q.servicios.map(semaforo))), h("td", {}, `${q.resueltas} de ${q.recibidas}`), h("td", {}, q.nota == null ? "–" : q.nota.toLocaleString("es-ES")),
      h("td", { class: "fin" }, h("button", { class: "suave corta", "data-k": "p" + q.persona, "aria-label": "Ver el parte de " + q.nombre, onclick: () => persona(q) }, "Ver parte")))))))
      : h("p", { class: "tenue" }, "Nadie de ese despliegue tiene todavía su escritorio.")];
}

const ESTADOS = { curso: "En marcha", pausado: "En pausa", terminado: "Terminado" };
function verDocente() {
  if (idActual()) return verTurno();
  const cabeza = cinta("Empresa de guardia", "Incidencias con prisa y servicios que vigilar");
  if (!portada) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  const { guiones: g, turnos: t } = portada, crear = boton("mas", "Nuevo guion", null, () => editar());
  const suyos = mias?.length > 0 && [h("h2", {}, "Para ti"), h("div", { class: "rejilla guardia" }, mias.map((x) => turno(x, borradores, atender)))];
  if (!g.length && !t.length) return [cabeza, suyos, vacio("Pon a la clase de guardia", "Tú escribes qué pasa y cuándo. A cada alumno le llegan los mensajes y las averías a su escritorio, y decide qué atiende antes.", h("div", { class: "fila centro" }, crear, h("button", { class: "suave", onclick: ejemplos }, "Empezar con un ejemplo")))];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "hueco" }), h("button", { class: "suave", onclick: ejemplos }, "Ejemplos"), crear), suyos,
    t.length > 0 && [h("h2", {}, "Turnos"), cuadro(["Turno", "Situación", "Personas", ""], t.map((x) => [h("div", {}, h("a", { href: "#guardia/" + x.id }, h("strong", {}, x.titulo)), h("div", { class: "tenue" }, `${x.empresa} · ${x.para || "Sin escritorios"} · ${cuando(x.creado)}`)),
      h("span", { class: "chapa " + (x.estado === "curso" ? "listo" : "") }, ESTADOS[x.estado]), x.personas, h("td", { class: "fin" }, h("a", { class: "boton suave", href: "#guardia/" + x.id }, "Abrir"))]))],
    g.length > 0 && [h("h2", {}, "Guiones"), cuadro(["Guion", "Contiene", ""], g.map((x) => [h("div", {}, h("button", { class: "enlace", onclick: () => editar(x.id) }, x.titulo), h("div", { class: "tenue" }, x.empresa + (x.autor === yo.id ? "" : ` · De ${x.autor_nombre || "nadie"}`))),
      `${x.servicios} servicios, ${x.sucesos} sucesos`, h("td", { class: "fin" }, h("div", { class: "fila" }, h("button", { onclick: () => lanzar(x) }, "Lanzar"), menuDe("gg" + x.id, [["Editar", () => editar(x.id)],
        ["Eliminar", () => confirmar(`Eliminar «${x.titulo}»`, "Los turnos ya lanzados se quedan.", "Eliminar", () => hacer(() => api("guardia/guiones/" + x.id, "DELETE"), "Eliminado.")), true]])))]))]];
}

function verAlumnado() {
  const cabeza = cinta("Guardia", "Eres quien lleva la informática");
  if (!mias) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  return [cabeza, mias.length ? h("div", { class: "rejilla guardia" }, mias.map((x) => [turno(x, borradores, atender), x.escritorio && x.estado !== "terminado" && h("a", { class: "boton", href: "/consola?id=" + x.escritorio }, "Abrir el escritorio de " + x.empresa)])) : vacio("No tienes ninguna guardia", "Cuando tu docente empiece un turno, saldrá aquí y al lado de tu escritorio.")];
}
ganchos.vistas.push({ id: "guardia", titulo: "Guardia", ver: () => alMenos("docente") ? verDocente() : verAlumnado(), icono: "campana", rol: "alumno", seccion: "", orden: 7 });
