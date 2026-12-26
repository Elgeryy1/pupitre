import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, descargar, dialogo, enviado, ganchos, h, intentar, menuDe, pedir, pintar, redondo, refrescar, vacio } from "../nucleo.js";
import { abrir as irA } from "../app.js";
import { ambitos, elegirAmbito } from "./aula.js";
import { corta, cuantos, vencida } from "./tarea.js";

const peso = (b) => b >= 2 ** 30 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.max(1, Math.ceil(b / 2 ** 20)).toLocaleString("es-ES") + " MB";
const aLocal = (t) => { const d = new Date(t * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const dia = (t) => new Date(t * 1000).toLocaleDateString("es-ES", { day: "numeric", month: "long", year: "numeric" });
const segundos = (v) => v ? new Date(v).getTime() / 1000 : null;
const COMO = { a_tiempo: ["Entregada", "listo"], tarde: ["Fuera de plazo", "paso"], reabierta: ["Entregada otra vez", "listo"], al_acabar: ["Guardada al acabar el plazo", "listo"], tras_plazo: ["Guardada después del plazo", "paso"] };
const chapaDe = (x) => h("span", { class: "chapa " + COMO[x.como][1] }, COMO[x.como][0]);
const PRONTO = 7 * 86400;

// Recibo: lo mismo para quien entrega y para su docente
const HUELLA = "La huella es un número (SHA-256) que sale de leer enteros los discos guardados. Si cambia un solo dato, sale otra distinta. Sirve para demostrar que lo guardado es lo que se entregó; no demuestra quién hizo el trabajo.";
function recibo(x) {
  const l = [["Entrega", x.titulo], ["De", `${x.nombre} (${x.usuario})${x.grupo ? `, ${x.grupo}` : ""}`], ["Escritorio", `${x.escritorio_nombre}, de la plantilla «${x.plantilla}»`], [x.por === "limite" ? "Fin del plazo" : "Hora de entrega", new Date(x.solicitada * 1000).toLocaleString("es-ES", { dateStyle: "long", timeStyle: "medium" })],
    ["Congelada", new Date(x.congelada * 1000).toLocaleString("es-ES", { dateStyle: "long", timeStyle: "medium" })], x.limite && ["Plazo", corta(x.limite)], ["Estado", COMO[x.como][0] + (x.por === "limite" ? ". No la entregó: la guardó Pupitre" : "")], x.forzada && ["Aviso", "El escritorio no se apagaba y se cortó. Puede faltar lo último que no se había guardado."],
    x.numero > 1 && ["Número de entrega", `${x.numero}. Sustituye a las anteriores`], ["Tamaño", peso(x.bytes)], x.tpm && ["No incluye", "El chip de seguridad (TPM) de la máquina"], x.borrada ? ["Borrada", `El ${dia(x.borrada)}. Queda este recibo`] : ["Se guarda", `Al menos hasta el ${dia(x.se_borra)}`]].filter(Boolean);
  const texto = [["Recibo", x.id], ...l, ["Huella", x.huella], ...x.huellas.map((y) => [`SHA-256 del ${y.que}`, y.huella])].map(([k, v]) => `${k}: ${v}`).join("\r\n") + `\r\n\r\n${HUELLA}\r\nLa huella de la entrega es la de la lista «nombre huella» de sus discos (disco, disco2, nvram), una por línea.\r\n`;
  const d = dialogo("Recibo de la entrega", h("dl", { class: "recibo" }, l.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))), h("div", {}, h("dt", {}, "Huella"), h("dd", {}, h("code", {}, x.huella)))), h("p", { class: "tenue" }, HUELLA),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => descargar(`recibo-${x.id}.txt`, "\ufeff" + texto, "text/plain;charset=utf-8") }, "Descargar"), h("button", { onclick: () => d.close() }, "Cerrar")));
}

// Alumnado
function entregar(q) {
  let e = q.escritorios[0];
  const tpm = h("p", { class: "nota" }), mirar = () => { tpm.hidden = !e.tpm; };
  tpm.textContent = "Este equipo tiene chip de seguridad (TPM), que no se puede copiar. Si has cifrado el disco con BitLocker, quita el cifrado antes de entregar o tu docente no podrá abrirlo."; mirar();
  const marcha = !["apagado", "error"].includes(e.estado), b = h("button", { onclick: async () => {
    b.disabled = true; try { await api(`entregas/${q.id}/entregar`, "POST", { escritorio: e.id }); d.close(); avisar("Guardando tu máquina. Puedes esperar aquí."); refrescar(); } catch (x) { error.textContent = x.message; error.hidden = false; b.disabled = false; }
  } }, "Entregar"), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const d = dialogo("Entregar mi máquina", q.escritorios.length > 1 ? h("div", {}, h("label", { for: "e-cual" }, "Escritorio"), h("select", { id: "e-cual", onchange: (ev) => { e = q.escritorios.find((y) => y.id === ev.target.value); mirar(); } }, q.escritorios.map((y) => h("option", { value: y.id }, y.nombre)))) : h("p", {}, "Vas a entregar «", h("strong", {}, e.nombre), "» entero, tal como está ahora."),
    h("ol", { class: "pasos-entrega" }, h("li", {}, h("strong", {}, "Guarda tu trabajo. "), "Lo que tengas abierto sin guardar no se entrega."), h("li", {}, "Pupitre apaga el escritorio, para que no quede nada a medio escribir, y hace una copia."), h("li", {}, marcha ? "Lo vuelve a encender y puedes seguir. " : "Después puedes seguir usándolo. ", "Lo que cambies ya no afecta a lo entregado.")), h("p", { class: "tenue" }, "Tu docente podrá ver todo lo que haya dentro. Cierra antes tus cuentas del navegador si no quieres que las vea."),
    tpm, q.entrega && h("p", { class: "nota" }, `Ya entregaste el ${cuando(q.entrega.congelada)}. Se conserva solo la última: esta sustituye a la anterior.`), !q.repetir && !q.entrega && h("p", { class: "nota" }, "Solo puedes entregar una vez."), vencida(q) && !q.entrega?.reabierta && h("p", { class: "nota" }, "El plazo ya ha terminado: constará como fuera de plazo."),
    error, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), b));
}
function mia(q) {
  // Alguno de los suyos puede no admitir entregas: no se ofrece, y si no queda ninguno se dice.
  const valen = q.escritorios.filter((y) => !datos.escritorios.find((z) => z.id === y.id)?.limitado);
  const x = q.entrega, falta = q.limite && !vencida(q) && !x ? (q.limite - Date.now() / 1000) / 3600 : null, [e, c] = q.en_curso ? ["Guardando", "paso"] : x ? COMO[x.como] : q.pega ? ["Plazo terminado", "error"] : ["Por entregar", "paso"];
  return h("article", { class: "caja tarea", "data-id": q.id }, h("div", { class: "entre" }, h("h3", {}, q.titulo), h("span", { class: "chapa " + c }, e)), q.detalle && h("p", {}, q.detalle), q.limite && h("p", { class: falta != null && falta < 24 ? "apura" : "tenue" }, (vencida(q) ? "El plazo terminó el " : "Hasta el ") + corta(q.limite)),
    q.recoger && !x && !vencida(q) && h("p", { class: "tenue" }, "Si no entregas, al acabar el plazo se guarda tu escritorio como esté."), q.aviso && h("p", { class: "nota mal" }, q.aviso),
    x && h("p", { class: "tenue" }, x.por === "limite" ? `No entregaste: Pupitre guardó «${x.escritorio_nombre}» al acabar el plazo.` : `Entregaste «${x.escritorio_nombre}» el ${cuando(x.congelada)}. Es lo que verá tu docente, aunque sigas cambiando tu escritorio.`),
    x?.comentario && h("blockquote", { class: "comentario" }, h("p", {}, x.comentario), h("footer", { class: "tenue" }, [q.de, x.devuelta && cuando(x.devuelta)].filter(Boolean).join(", "))), x?.reabierta && h("p", { class: "nota" }, "Puedes volver a entregar."),
    !q.pega && !q.escritorios.length && h("p", { class: "nota" }, "No tienes ningún escritorio para entregar."),
    !q.pega && q.escritorios.length > 0 && !valen.length && h("p", { class: "nota" }, "Con tu escritorio no se puede entregar. Avisa a tu docente."),
    h("div", { class: "fila" }, !q.pega && valen.length > 0 && h("button", { class: x && !x.reabierta ? "suave" : null, disabled: q.en_curso, onclick: () => entregar({ ...q, escritorios: valen }) }, q.en_curso ? "Guardando tu máquina…" : x ? "Volver a entregar" : "Entregar mi máquina"), x && h("button", { class: "suave", onclick: () => recibo(x) }, "Ver recibo")));
}
const verMias = () => [cinta("Entregas", "Entrega tu escritorio entero para que lo revise tu docente"), datos.entregas.length ? h("div", { class: "rejilla" }, datos.entregas.map(mia)) : vacio("No tienes entregas", "Cuando tu docente te pida que entregues tu máquina, aparecerá aquí.")];

// Docente
let detalle = null;
const idActual = () => { const [v, id] = location.hash.slice(1).split("/"); return v === "entregas" ? id : null; };
async function cargar() {
  const id = idActual();
  if (!id || !alMenos("docente")) { detalle = null; return; }
  let d; try { d = await api("entregas/" + id); } catch (e) { if (detalle && !detalle.error) return; d = { id, error: e.message }; }
  if (idActual() === id && JSON.stringify(d) !== JSON.stringify(detalle)) { detalle = d; pintar(true); }
}
ganchos.datos.push(() => { if (idActual()) cargar(); });
addEventListener("hashchange", () => { detalle = null; cargar(); });

const plazoYMas = (q = {}) => {
  const limite = campo(["limite", "Fecha límite (opcional)", { type: "datetime-local", required: false, value: q.limite ? aLocal(q.limite) : "" }]), casilla = (n, t, sub) => h("label", { class: "casilla opcion" }, h("input", { type: "checkbox", name: n, checked: n === "repetir" ? q.repetir ?? true : q[n] }), h("span", {}, t, h("span", { class: "tenue" }, sub)));
  const con = h("div", { hidden: !q.limite }, casilla("tardias", "Admitir entregas tardías", "Constan como fuera de plazo."), casilla("recoger", "Guardar la máquina de quien no entregue", "Al acabar el plazo se copia su escritorio como esté, y consta que no lo entregó. Si está apagado, no puede encenderlo hasta que se guarde."));
  limite.querySelector("input").addEventListener("input", (ev) => { con.hidden = !ev.target.value; if (con.hidden) con.querySelectorAll("input").forEach((i) => { i.checked = false; }); });
  return [limite, con, casilla("repetir", "Pueden volver a entregar antes del plazo", "Se conserva solo la última.")];
};
function formar(titulo, cuerpo, texto, enviar) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, texto), f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true; const v = Object.fromEntries(new FormData(f)); f.querySelectorAll("input[type=checkbox]").forEach((i) => { v[i.name] = i.checked; });
    try { await enviar(v); enviado(f); d.close(); refrescar(); cargar(); } catch (e) { error.textContent = e.message; error.hidden = false; } b.disabled = false;
  } }, cuerpo, error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), b));
  const d = dialogo(titulo, f);
}
export function pedirMaquina(ambito) {
  const l = ambitos(); let a = l.some(([v]) => v === ambito) ? ambito : l[0]?.[0];
  if (!a) return avisar("Prepara antes una clase o un despliegue.", true);
  formar("Pedir que entreguen su máquina", [campo(["titulo", "Título", { maxlength: 60, placeholder: "Por ejemplo, Servidor web" }]), campo(["detalle", "Instrucciones", { maxlength: 500, required: false }]), h("label", {}, "Para"), elegirAmbito(a, (v) => { a = v; }), ...plazoYMas()], "Pedir", async (v) => {
    const i = a.indexOf(":"), r = await api("entregas", "POST", { titulo: v.titulo, detalle: v.detalle, ambito: { tipo: a.slice(0, i), valor: a.slice(i + 1) }, limite: segundos(v.limite), tardias: v.tardias, recoger: v.recoger, repetir: v.repetir });
    avisar(r.cabe ? `Pedida. Si entregan todos ahora, ocupará unos ${peso(r.bytes)}.` : `Pedida, pero no hay sitio para guardar la clase entera (unos ${peso(r.bytes)}). Avisa a quien administra el servidor.`, !r.cabe); location.hash = "entregas/" + r.id;
  });
}
const cambiar = (q) => formar("Cambiar la entrega", [campo(["titulo", "Título", { maxlength: 60, value: q.titulo }]), campo(["detalle", "Instrucciones", { maxlength: 500, required: false, value: q.detalle }]), ...plazoYMas(q)], "Guardar", (v) =>
  api(`entregas/${q.id}/editar`, "POST", { titulo: v.titulo, detalle: v.detalle, limite: v.limite === (q.limite ? aLocal(q.limite) : "") ? q.limite : segundos(v.limite), tardias: v.tardias, recoger: v.recoger, repetir: v.repetir }));
const conservar = (q) => intentar(async () => { await api(`entregas/${q.id}/editar`, "POST", { conservar: true }); await cargar(); }, `Se guardarán ${datos.entregas_dias} días más.`);
const abrirCopia = (x, red) => intentar(async () => { await api(`entregas/maquinas/${x.id}/abrir`, "POST", red ? { red } : {}); await cargar(); }, "Preparando tu copia. Tardará un momento.");
const devolver = (x) => pedir("Devolver a " + x.nombre, "Lo verá en «Entregas» y recibirá un aviso.", [["comentario", "Comentario", { filas: 4 }], ["reabrir", "Puede volver a entregar, aunque haya acabado el plazo", { type: "checkbox", checked: false }]], "Devolver", async (v) => { await api(`entregas/maquinas/${x.id}/devolver`, "POST", v); avisar("Devuelta."); cargar(); });
async function comprobar(x) {
  avisar("Leyendo los discos. Puede tardar un minuto.");
  const r = await intentar(() => api(`entregas/maquinas/${x.id}/comprobar`, "POST")); if (r) avisar(r.igual ? "La huella coincide: es lo que entregó." : "La huella NO coincide: lo guardado ha cambiado. Avisa a quien administra el servidor.", !r.igual);
}
function mandos(x) {
  const c = x.copia, estado = c && datos.escritorios.find((e) => e.id === c.id);
  if (x.borrada) return [redondo("info", "Recibo de " + x.nombre, () => recibo(x))];
  return [c ? c.estado === "listo" && estado ? h("button", { onclick: () => irA(estado) }, "Ver") : h("button", { class: "espera", disabled: true }, ["error", "apagado"].includes(c.estado) ? "No ha arrancado" : "Preparando…") : h("button", { class: "suave", onclick: () => abrirCopia(x) }, "Abrir"),
    menuDe("m" + x.id, [c ? ["Cerrar mi copia", () => intentar(async () => { await api("escritorios/" + c.id, "DELETE"); await cargar(); }, "Copia cerrada.")] : ["Abrir con internet", () => confirmar("Abrir con internet", "Lo que haya dentro podrá conectarse a internet, y no sabes qué ha instalado. Úsalo solo si lo necesitas para revisar.", "Abrir con internet", () => abrirCopia(x, "internet"))],
      ["Devolver con un comentario", () => devolver(x)], ["Ver recibo", () => recibo(x)], ["Comprobar que no ha cambiado", () => comprobar(x)],
      ["Borrar esta máquina", () => confirmar(`Borrar la máquina de ${x.nombre}`, "Se borra para siempre lo que entregó. Queda el recibo.", "Borrar", () => intentar(async () => { await api("entregas/maquinas/" + x.id, "DELETE"); await cargar(); }, "Máquina borrada.")), 1]])];
}
function verUna() {
  const q = detalle, vuelve = h("a", { class: "boton suave", href: "#entregas" }, "Todas las entregas");
  if (!q) return [cinta("Entrega", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (q.error) return [cinta("Entrega", ""), h("div", { class: "caja vacio" }, h("h2", {}, q.error), vuelve)];
  const hay = q.personas.filter((x) => x.entrega), vivas = hay.filter((x) => !x.entrega.borrada), fin = Math.min(...vivas.map((x) => x.entrega.se_borra));
  return [cinta(q.titulo, q.detalle || "Máquinas entregadas"), h("div", { class: "util" }, vuelve, q.limite && h("span", { class: "chapa " + (vencida(q) ? "error" : "paso") }, (vencida(q) ? "Terminó: " : "Hasta: ") + corta(q.limite)), h("span", { class: "tenue" }, `${hay.length} de ${q.personas.length} entregadas. Ocupan ${peso(vivas.reduce((n, x) => n + x.entrega.ocupado, 0))}`), h("span", { class: "hueco" }),
    menuDe("q" + q.id, [["Cambiar plazo o instrucciones", () => cambiar(q)], vivas.length && ["Guardarlas más tiempo", () => conservar(q)], ["Eliminar la entrega", () => confirmar(`Eliminar «${q.titulo}»`, vivas.length ? `Se borran para siempre ${cuantos(vivas.length, "máquina entregada", "máquinas entregadas")} y sus recibos. Los escritorios del alumnado no cambian.` : "No hay ninguna máquina guardada.", "Eliminar", async () => { if (await intentar(() => api(`entregas/${q.id}?maquinas=1`, "DELETE"), "Entrega eliminada.")) location.hash = "entregas"; }), 1]])),
  vivas.length > 0 && h("p", { class: "nota guia" }, `«Abrir» te prepara una copia aparte, sin red, que se borra al pararla. Lo entregado no cambia. Se guarda al menos hasta el ${dia(fin)}.`),
  q.personas.length ? cuadro(["Persona", "Entrega", "Cuándo", "Ocupa", ""], q.personas.map(({ entrega: x, ...p }) => [h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, p.sigue ? p.grupo : "Ya no está en el grupo")),
    h("div", {}, p.en_curso ? h("span", { class: "chapa paso" }, "Guardando") : x ? chapaDe(x) : h("span", { class: "chapa" + (vencida(q) ? " error" : "") }, "Sin entregar"), " ", x?.borrada && h("span", { class: "chapa" }, "Borrada"), x?.reabierta ? h("div", { class: "tenue" }, "Reabierta: puede volver a entregar") : x?.devuelta && h("div", { class: "tenue" }, "Devuelta el " + cuando(x.devuelta)),
      x?.por === "limite" && h("div", { class: "tenue" }, "No pulsó entregar"), x?.forzada && h("div", { class: "tenue" }, "No se apagaba y se cortó"), p.aviso && h("div", { class: "tenue aviso" }, p.aviso)),
    x ? h("div", {}, cuando(x.por === "limite" ? x.congelada : x.solicitada), x.numero > 1 && h("div", { class: "tenue" }, `Entrega número ${x.numero}`)) : "–", x && !x.borrada ? h("span", { class: "junto" }, peso(x.ocupado)) : "–", h("td", { class: "fin" }, x && h("div", { class: "fila" }, mandos(x)))])) : vacio("No hay nadie", "Ese grupo o despliegue está vacío.")];
}
function verTodas() {
  if (idActual()) return verUna();
  const l = datos.entregas, cabeza = cinta("Entregas", "Recibe el escritorio entero de cada persona, tal como lo dejó"), crear = boton("mas", "Pedir una entrega", null, () => pedirMaquina());
  const tiempo = alMenos("admin") && boton("ajustes", "Ajustes", "suave", () => pedir("Cuánto se guardan", "Se cuenta desde el final del plazo o desde la entrega, lo que sea más tarde. Se avisa una semana antes de borrarlas.", [["dias", "Días", { type: "number", min: 7, max: 1095, value: datos.entregas_dias }]], "Guardar", (d) => api("entregas/ajustes", "POST", { dias: +d.dias })));
  if (!l.length) return [cabeza, tiempo && h("div", { class: "util" }, h("span", { class: "hueco" }), tiempo), vacio("Recoge la máquina, no solo los archivos", "Cada persona pulsa «Entregar mi máquina» y su escritorio queda congelado. Tú abres una copia y ves lo que había, aunque después lo haya cambiado.", crear)];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "tenue" }, `Se guardan ${datos.entregas_dias} días`), h("span", { class: "hueco" }), tiempo, crear),
    cuadro(["Entrega", "Entregadas", "Plazo", "Ocupa", ""], l.map((q) => [h("div", {}, h("a", { href: "#entregas/" + q.id }, h("strong", {}, q.titulo)), h("div", { class: "tenue" }, q.para)),
      h("div", { class: "avance" }, h("progress", { max: Math.max(1, q.personas), value: q.entregadas, "aria-label": "Entregadas" }), `${q.entregadas} de ${q.personas}`, q.en_curso > 0 && h("span", { class: "chapa paso" }, "Guardando"), q.tarde > 0 && h("span", { class: "chapa paso" }, `${q.tarde} tarde`)),
      q.limite ? h("span", { class: vencida(q) ? "tenue" : "" }, (vencida(q) ? "Terminó " : "") + corta(q.limite)) : h("span", { class: "tenue" }, "Sin plazo"), q.bytes ? h("span", { class: "junto" }, peso(q.bytes)) : "–", h("td", { class: "fin" }, h("a", { class: "boton suave", href: "#entregas/" + q.id }, "Ver"))]))];
}
ganchos.encima.push(() => !alMenos("docente") ? [] : (datos.entregas || []).filter((q) => q.vivas && q.se_borra < Date.now() / 1000 + PRONTO).slice(0, 3).map((q) => h("div", { class: "nota arriba con-texto fila", role: "status" }, h("p", { class: "sin-margen" }, `Las máquinas entregadas en «${q.titulo}» se empezarán a borrar el ${dia(q.se_borra)}.`), h("button", { class: "suave", onclick: () => conservar(q) }, "Guardarlas más tiempo"))));
ganchos.opciones.push((e) => alMenos("docente") ? [] : datos.entregas.filter((q) => !q.pega && !q.en_curso && !q.entrega && !e.limitado && q.escritorios.some((x) => x.id === e.id)).slice(0, 2).map((q) => [`Entregar en «${q.titulo}»`, () => entregar({ ...q, escritorios: q.escritorios.filter((x) => x.id === e.id) })]));
ganchos.chapas.push((e) => e.entrega ? [h("span", { class: "chapa", title: "Copia de una máquina entregada. Lo entregado no cambia." }, "Entrega")] : []);
ganchos.vistas.push({ id: "entregas", titulo: "Entregas", ver: () => alMenos("docente") ? verTodas() : verMias(), icono: "entregas", rol: "alumno", seccion: "", orden: 6 });
