import { colorDe, icono, portada } from "../dibujos.js";
import { arbol, conArbol, cuanto } from "./arbol.js";
import { donde, otroEquipo } from "./copias-fuera.js";
import { verAlmacenes } from "./almacenes.js";
import { enviado, ROLES, alMenos, api, avisar, boton, cinta, compartir, confirmar, cuadro, cuando, datos, dialogo, ganchos, gb, guarda, h, intentar, junta, menuDe, pedir, pintar, plazo, refrescar, vacio, yo, esMinima, rams, consultar } from "../nucleo.js";
import { cambiado, loQuePasa, loQueSeBorra, visto } from "./efecto.js";
import { borrados } from "./despliegues-borrados.js";
import { estadoDiscos } from "./cuidar-discos.js";
import { campoPlantilla } from "./redes-centro.js";
// Papelera, puntos de recuperación, plantillas, espacio y copias de seguridad.

const peso = (b) => b >= 2 ** 30 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.ceil(b / 2 ** 20).toLocaleString("es-ES") + " MB";
const varios = (n, uno, muchos) => `${n} ${n === 1 ? uno : muchos}`;
const falta = (t) => { const s = t - Date.now() / 1000; return s < 5400 ? "En menos de 1 hora" : s < 129600 ? `En ${Math.round(s / 3600)} horas` : `En ${Math.round(s / 86400)} días`; };
const barra = (v, max, texto) => h("progress", { class: "uso", max: Math.max(max, 1), value: v, "aria-label": texto });
const aqui = () => location.hash.slice(1).split("/")[0];

// Lo que pide cada vista al servidor: se enseña lo último que se sabe y se renueva con cada refresco del panel.
const sabido = new Map();
function traer(ruta) {
  if (!sabido.has(ruta)) { sabido.set(ruta, { hora: 0, dato: null, mal: "" }); renovar(ruta); }
  return sabido.get(ruta);
}
async function renovar(ruta) {
  const x = sabido.get(ruta);
  if (!x || x.pidiendo) return;
  x.pidiendo = true;
  let dato = x.dato, mal = "";
  try { dato = await api(ruta); } catch (e) { mal = e.message; }
  const cambia = mal !== x.mal || JSON.stringify(dato) !== JSON.stringify(x.dato);
  Object.assign(x, { dato, mal, hora: Date.now(), pidiendo: false });
  if (cambia && datos && VISTAS[ruta] === aqui()) pintar(true);
}
const VISTAS = { papelera: "papelera", "despliegues-borrados": "papelera", almacenaje: "almacenamiento", almacenes: "almacenamiento", copias: "copias", "copias/escritorios": "copias" };
const alEntrar = (ruta) => () => { if (sabido.has(ruta)) renovar(ruta); };
ganchos.datos.push(() => {
  for (const [ruta, vista] of Object.entries(VISTAS)) if (vista === aqui() && sabido.has(ruta) && Date.now() - sabido.get(ruta).hora > (ruta === "almacenaje" || ruta === "almacenes" && sabido.get(ruta).dato?.traslado?.fase !== "moviendo" ? 10000 : 2500)) renovar(ruta);
});
const hacer = (f, bien) => intentar(async () => { const r = await f(); for (const x of sabido.values()) x.hora = 0; return r; }, bien);
const esperando = (x) => [x.mal ? h("p", { class: "nota mal" }, x.mal) : h("p", { class: "cargando" }, "Cargando…")];

// Papelera
function verPapelera() {
  const x = traer("papelera"), y = traer("despliegues-borrados"), l = x.dato, dd = y.dato || [], cabeza = cinta("Papelera", "Lo que eliminas se queda aquí un tiempo, por si acaso");
  if (!l) return [cabeza, esperando(x)];
  const aviso = datos.papelera.horas ? `Cada cosa se borra sola cuando pasa ${plazo(datos.papelera.horas)}. Mientras tanto ocupa disco.${l.some((p) => p.caduca >= 4e9) ? " Lo tirado por no usarse no se borra solo." : ""}` : "Ahora mismo lo que se elimina se borra al momento, sin pasar por aquí.";
  const ajustes = alMenos("gestor") && boton("ajustes", "Ajustes", "suave", ajustar);
  const enteros = borrados(dd, { hacer, confirmar, falta, peso, filas: l }), dentro = new Set(dd.flatMap((b) => b.papelera)), sueltos = l.filter((p) => !dentro.has(p.id));
  if (!l.length && !dd.length) return [cabeza, vacio("La papelera está vacía", aviso, ajustes && h("div", { class: "fila centro" }, ajustes))];
  const total = l.reduce((n, p) => n + p.ocupado, 0), quedan = l.filter((p) => !p.borrando);
  const restaurar = (p) => hacer(() => api(`papelera/${p.id}/restaurar`, "POST"), p.tipo === "plantilla" && p.arrastra ? `«${p.nombre}» y sus escritorios vuelven a estar disponibles.` : `«${p.nombre}» vuelve a estar disponible.`);
  const cosas = quedan.filter((p) => !dentro.has(p.id)).length + dd.length;
  const quitar = (p) => confirmar(`Borrar «${p.nombre}» del todo`, p.arrastra ? `Se borra para siempre junto con ${varios(p.arrastra, "escritorio que la usa", "escritorios que la usan")}.` : "Se borra para siempre, con todos sus archivos.", "Borrar del todo", () => hacer(() => api("papelera/" + p.id, "DELETE")));
  return [cabeza, h("div", { class: "util con-texto" }, h("p", { class: "tenue" }, `${varios(sueltos.length + dd.length, "elemento", "elementos")}, ${peso(total)}. ${aviso}`), ajustes,
    cosas > 0 && h("button", { class: "peligro", onclick: () => confirmar("Vaciar la papelera", `Se ${cosas === 1 ? "borra para siempre 1 elemento" : `borran para siempre ${cosas} elementos`} con todos sus archivos.`, "Vaciar", async () => {
      for (const b of dd) await hacer(() => api("despliegues-borrados/" + b.id, "DELETE"));
      const r = await hacer(() => api("papelera/vaciar", "POST", { ids: quedan.map((p) => p.id) })); r?.fallos.forEach((t) => avisar(t, true));
    }) }, "Vaciar papelera")),
  ...enteros, sueltos.length > 0 && cuadro(["Qué", "Eliminado", "Ocupa", "Se borra", ""], sueltos.map((p) => [
    h("div", { class: "cosa" }, icono(p.tipo === "plantilla" ? "plantillas" : "escritorios"), h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, p.tipo === "plantilla" ? "Plantilla" + (p.arrastra ? ` con ${varios(p.arrastra, "escritorio", "escritorios")}` : "") : [p.dueno_nombre, p.grupo].filter(Boolean).join(" · "), p.con && ` · con la plantilla «${p.con}»`))),
    h("div", { class: "junto" }, cuando(p.cuando), h("div", { class: "tenue" }, "Por " + p.quien_nombre)), h("span", { class: "junto" }, p.ocupado ? peso(p.ocupado) : "–"), p.borrando ? h("span", { class: "chapa paso" }, "Borrando") : h("span", { class: "junto" }, p.caduca >= 4e9 ? "No se borra solo" : falta(p.caduca)),
    h("td", { class: "fin" }, !p.borrando && h("div", { class: "fila" }, h("button", { class: "suave", "data-k": "rp" + p.id, onclick: () => restaurar(p) }, "Recuperar"), h("button", { class: "peligro", onclick: () => quitar(p) }, "Borrar del todo")))]))].filter(Boolean);
}

// Ajustes de la papelera, los puntos y el tamaño de los discos
const PLAZOS = [0, 24, 72, 168, 336, 720, 2160, 4380, 8760];
const plazos = (v) => [...new Set([...PLAZOS, v ?? 168])].sort((a, b) => a - b).map((x) => [String(x), x ? plazo(x)[0].toUpperCase() + plazo(x).slice(1) : "Nada: se borra al momento"]);
async function ajustar() {
  const a = await consultar(() => api("almacenaje/ajustes")); if (!a) return;
  const admin = yo.rol === "admin", cats = admin ? datos.categorias.length > 1 ? datos.categorias : [] : datos.categorias;
  pedir("Ajustes de almacenamiento", null, [
    ...(admin ? [["horas", "Cuánto se guarda lo eliminado", { opciones: plazos(a.horas), value: String(a.horas), ayuda: "También se guarda ese tiempo lo que había antes de restaurar un escritorio." }]] : []),
    ...cats.map((c) => ["cat-" + c.id, admin ? `En ${c.nombre}` : "Cuánto se guarda lo eliminado", { opciones: [["", `Lo general (${a.horas ? plazo(a.horas) : "nada"})`], ...plazos(a.categorias[c.id])], value: a.categorias[c.id] == null ? "" : String(a.categorias[c.id]) }]),
    ...(admin ? [["auto", "Puntos de recuperación automáticos", { opciones: [["", "No"], ["dia", "Cada día"], ["semana", "Cada semana"]], value: a.puntos.auto }],
      [["maximo", "Puntos por escritorio", { type: "number", min: 0, max: 20, value: a.puntos.maximo }], ["disco", "Disco máximo, en GB", { type: "number", min: 20, max: 2048, value: a.disco_maximo }]]] : []),
  ], "Guardar", (d) => api("almacenaje/ajustes", "POST", {
    categorias: Object.fromEntries(cats.map((c) => [c.id, d["cat-" + c.id] === "" ? null : +d["cat-" + c.id]])),
    ...(admin ? { horas: +d.horas, puntos: { auto: d.auto, maximo: +d.maximo }, disco_maximo: +d.disco } : {}),
  }).then(() => { for (const x of sabido.values()) x.hora = 0; avisar("Ajustes guardados."); }));
}

// Disco y puntos de recuperación de un escritorio
const CADA = { "": "no", dia: "cada día", semana: "cada semana" };
function disco(id) {
  let cerrado = false;
  const d = dialogo("Puntos de recuperación", h("button", { class: "cerrar", "aria-label": "Cerrar", onclick: () => d.close() }, icono("cierra")), panelDisco(id, () => !cerrado));
  d.addEventListener("close", () => { cerrado = true; });
}
// Lo de dentro, para el diálogo y para la página del escritorio. Se refresca solo mientras «sigue» diga que se está viendo.
export function panelDisco(id, sigue) {
  const caja = h("div", {}, h("p", { class: "cargando" }, "Cargando…")), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  let reloj = 0, antes = "", nombre = "";
  const orden = async (f) => { error.hidden = true; try { const r = await f(); await cargar(); refrescar(); return r; } catch (e) { error.textContent = e.message; error.hidden = false; } };
  async function cargar() {
    clearTimeout(reloj);
    let x; try { x = await api("discos/" + id); } catch (e) { if (sigue()) caja.replaceChildren(h("p", { class: "nota mal" }, e.message)); return; }
    if (!sigue()) return;
    const paso = !["listo", "apagado", "error"].includes(x.estado);
    reloj = setTimeout(cargar, paso ? 1000 : 5000);
    const huella = JSON.stringify(x);
    if (huella === antes) return;
    antes = huella; mostrar(x, paso);
  }
  function mostrar(x, paso) {
    const e = datos.escritorios.find((y) => y.id === id) || {};
    const foco = document.activeElement?.closest?.("[data-k]")?.dataset.k, listo = x.estado === "listo", mano = x.puntos.filter((p) => p.tipo === "mano").length, lleno = mano >= x.maximo;
    const nuevo = h("form", { class: "punto-nuevo", onsubmit: (ev) => {
      ev.preventDefault(); const poner = () => orden(async () => { await api(`discos/${id}/puntos`, "POST", { nombre: nombre.trim(), parar: listo }); enviado(nuevo); nombre = ""; });
      listo ? confirmar("Guardar un punto", `El escritorio se para un momento para copiar ${x.segundo ? "sus dos discos" : "su disco"} y vuelve a iniciarse solo. Guarda antes lo que tengas abierto.`, "Parar y guardar", poner) : poner();
    } }, h("input", { "aria-label": "Nombre del punto", placeholder: "Por ejemplo, antes de la práctica 3", maxlength: 60, required: true, "data-k": "punto", "data-libre": true, value: nombre, oninput: (ev) => { nombre = ev.target.value; }, disabled: paso || lleno }), h("button", { type: "submit", disabled: paso || lleno }, "Guardar punto"));
    // El segundo disco: null, el punto no lo guarda; 0, entonces no lo había.
    const lleva = (p) => p.segundo ? `con el segundo disco (${p.segundo} GB)` : x.segundo ? (p.segundo === 0 ? "sin segundo disco" : "no incluye el segundo disco") : null;
    const delSegundo = (p) => p.segundo == null ? (x.segundo ? "Este punto no guarda el segundo disco: ese no vuelve, se queda como está ahora. " : "")
      : p.segundo ? (x.segundo ? `Vuelven los dos discos, tal como estaban a la vez. ` : `Vuelve también el segundo disco de ${p.segundo} GB que tenía entonces. `)
        : x.segundo ? "Entonces no tenía segundo disco: el de ahora se quita. " : "";
    const volver = (p) => confirmar(`Volver a «${p.nombre}»`, "El disco vuelve a estar como entonces. " + delSegundo(p) + (guarda(datos.escritorios.find((e) => e.id === id)?.categoria) ? "Lo que hay ahora se guarda en esta lista, por si te arrepientes." : "Lo que hay ahora se pierde."), "Volver a este punto", () => orden(() => api(`discos/${id}/puntos/${p.id}/volver`, "POST")));
    caja.replaceChildren(...[
      h("p", { class: "tenue" }, "Una copia del disco tal como está. Si algo se estropea, vuelves a ella."),
      paso && h("p", { class: "nota" }, { copiando: "Copiando el disco…", restaurando: "Restaurando…" }[x.estado] || "El escritorio está ocupado. Espera un momento."), !paso && x.aviso && h("p", { class: "nota" }, x.aviso),
      e.sin_puntos ? h("p", { class: "nota guia" }, "Tu docente no permite guardar puntos en este escritorio.") : nuevo,
      e.sin_restaurar && x.puntos.length > 0 && h("p", { class: "nota guia" }, "Tu docente no permite restaurar este escritorio: no puedes volver a un punto."),
      !e.sin_puntos && h("p", { class: "tenue" }, lleno ? `Ya hay ${mano} de ${x.maximo}. Borra alguno para guardar otro.` : `${mano} de ${x.maximo} guardados a mano.`),
      ...(x.puntos.length ? [h("ul", { class: "puntos" }, x.puntos.map((p) => h("li", {}, h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, [cuando(p.creado), peso(p.ocupado), lleva(p), p.caduca && "se borra " + falta(p.caduca).toLowerCase()].filter(Boolean).join(" · "))),
        h("button", { class: "suave", disabled: paso || e.sin_restaurar, onclick: () => volver(p) }, "Volver"), p.mio && h("button", { class: "peligro cuadro", "aria-label": `Borrar «${p.nombre}»`, title: "Borrar", disabled: paso, onclick: () => confirmar(`Borrar «${p.nombre}»`, "Este punto se borra para siempre. El escritorio no cambia.", "Borrar", () => orden(() => api(`discos/${id}/puntos/${p.id}`, "DELETE"))) }, icono("papelera")))))] : []),
      !e.sin_puntos && h("label", { for: "cada" }, "Guardar puntos automáticos"), !e.sin_puntos && h("select", { id: "cada", "data-k": "cada", onchange: (ev) => orden(() => api(`discos/${id}/automaticos`, "POST", { cada: ev.target.value === "general" ? null : ev.target.value })) },
        [["general", `Lo general (${CADA[x.auto_general]})`], ["", "No"], ["dia", "Cada día"], ["semana", "Cada semana"]].map(([v, t]) => h("option", { value: v, selected: v === (x.auto ?? "general") }, t))), !e.sin_puntos && h("p", { class: "tenue" }, "Se guardan con el escritorio parado y solo si se ha usado. Se conservan los tres últimos."),
      h("h3", { class: "aparte" }, "Tamaño del disco"), h("p", { class: "tenue" }, `Ocupa ${peso(x.ocupado)} en el servidor. Tamaño: ${peso(x.capacidad)}.`), barra(x.ocupado, x.capacidad, "Disco ocupado"),
      !e.limitado && h("div", { class: "fila tam" }, alMenos("docente") && h("button", { class: "suave", disabled: paso, onclick: () => ampliar(x) }, "Ampliar"), h("button", { class: "suave", disabled: !listo, title: listo ? null : "Inicia el escritorio para poder hacerlo", onclick: async (ev) => {
        ev.target.disabled = true; const r = await orden(() => api(`discos/${id}/liberar`, "POST")); if (r) avisar(r.liberado > 2 ** 20 ? `Se han recuperado ${peso(r.liberado)}.` : "No había espacio que recuperar."); ev.target.disabled = false;
      } }, "Liberar espacio borrado")),
    ].filter(Boolean));
    if (foco) caja.querySelector(`[data-k="${foco}"]`)?.focus();
  }
  function ampliar(x) {
    if (x.estado === "listo") { error.textContent = "Para el escritorio antes de ampliar su disco."; error.hidden = false; return; }
    const hoy = Math.round(x.capacidad / 2 ** 30), l = [30, 40, 50, 60, 80, 100, 150, 200, 300, 500, 1000, 2000].filter((g) => g > hoy && g <= x.disco_maximo);
    if (x.disco_maximo > hoy && !l.includes(x.disco_maximo)) l.push(x.disco_maximo);
    if (!l.length) { error.textContent = `Ya tiene el máximo permitido, ${x.disco_maximo} GB.`; error.hidden = false; return; }
    pedir("Ampliar el disco", `Ahora es de ${hoy} GB. Se puede ampliar, pero no reducir. El escritorio usará el espacio nuevo la próxima vez que se inicie.`, [["gib", "Tamaño nuevo", { opciones: l.map((g) => [String(g), g + " GB"]) }]], "Ampliar", async (v) => { await api(`discos/${id}/ampliar`, "POST", { gib: +v.gib }); avisar("Disco ampliado."); cargar(); });
  }
  cargar();
  return [error, caja];
}
const publicar = (e) => confirmar("Publicar versión nueva", "El escritorio se para y su contenido pasa a ser la plantilla. Los escritorios nuevos la usarán ya; los que existen siguen igual hasta que se restauren. Antes, cierra sesión en webs y borra lo personal: todo se copia.", "Publicar",
  () => intentar(() => api(`discos/${e.id}/publicar`, "POST"), "Publicando. Tardará un momento."));
const plantillaDe = (e) => datos.plantillas.find((p) => p.id === e.plantilla), anticuado = (e) => { const p = plantillaDe(e); return !!p && p.version > e.version && !e.edita; };
ganchos.opciones.push((e) => [!e.limitado && e.estado === "listo" && e.edita && datos.plantillas.some((p) => p.id === e.edita && p.mia) && ["Publicar en la plantilla", () => publicar(e)], ["Puntos de recuperación", () => disco(e.id)]].filter(Boolean));
ganchos.chapas.push((e) => anticuado(e) ? [h("span", { class: "chapa novedad", role: "img", "aria-label": "Plantilla actualizada", title: "Su plantilla tiene una versión nueva. Restáuralo para usarla." }, icono("nueva"))] : []);
ganchos.informacion.push((e) => {
  const donde = h("div", { class: "fila disco-info" });
  api("discos/" + e.id).then((x) => donde.append(h("span", { class: "ficha" }, icono("disco"), `${peso(x.ocupado)} de ${peso(x.capacidad)}`), h("button", { class: "suave", onclick: () => { donde.closest("dialog").close(); disco(e.id); } }, x.puntos.length ? varios(x.puntos.length, "punto de recuperación", "puntos de recuperación") : "Puntos de recuperación"))).catch(() => {});
  return [donde, anticuado(e) && h("p", { class: "nota guia nueva-version" }, "Su plantilla tiene una versión nueva. Para usarla, restaura el escritorio.")];
});

// Plantillas
const conDetalle = async (p, f) => { try { f(await api(`plantillas/${p.id}/detalle`)); } catch (e) { avisar(e.message, true); } };
const pideEquipo = (p) => [["ram", "Memoria", { opciones: rams(p.id).map((r) => [String(r), gb(r)]), value: esMinima(p.id) ? "512" : "2048" }], ["cpu", "Procesadores", { opciones: datos.cpus.map((c) => [String(c), String(c)]), value: "2" }]];
const deNumeros = (d) => ({ ram: +d.ram, cpu: +d.cpu });
async function subirPortada(p, archivo) {
  if (!archivo?.size) throw new Error("Elige una imagen.");
  if (archivo.size > 5 * 2 ** 20) throw new Error("La imagen puede ocupar hasta 5 MB.");
  const r = await fetch(`/api/plantillas/${p.id}/portada`, { method: "PUT", body: archivo }).catch(() => { throw new Error("No hay conexión con el portal."); });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se ha podido subir.");
}
const tablaUso = (p, l) => cuadro(["Escritorio", "De", "Versión"], l.map((e) => [e.nombre, e.dueno_nombre + (e.grupo ? ` · ${e.grupo}` : ""), e.version < p.version ? h("span", { class: "junto" }, `${e.version} (anterior)`) : String(e.version)]));
const verUso = (p) => conDetalle(p, (x) => {
  const d = dialogo(`Quién usa «${p.nombre}»`, h("p", { class: "tenue" }, `Versión ${p.version}. Ocupa ${peso(x.ocupado)}${x.iguales.length ? `, que comparte con ${x.iguales.map((t) => `«${t}»`).join(", ")}` : ""}.${x.dueno_nombre ? ` Es de ${x.dueno_nombre}.` : ""}`),
    conArbol(p.id, (a) => [arbol(p.nombre, a), ...cuanto(a)]),
    h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
});
const borrarPlantilla = (p) => conDetalle(p, async (x) => {
  const n = x.escritorios.length, dd = x.despliegues.length, no = x.otros > 0 || x.despliegues_otros > 0, fin = x.horas ? `Va a la papelera y se puede recuperar durante ${plazo(x.horas)}.` : "Se borra para siempre.";
  const orden = `plantillas/${p.id}/borrar`, e = no ? null : await loQueSeBorra(orden);
  const eliminar = async () => {
    d.close();
    try { await api(visto(orden, e), "POST", { arrastrar: n, despliegues: dd }); avisar(x.horas ? "Está en la papelera." : "Plantilla eliminada."); for (const s of sabido.values()) s.hora = 0; await refrescar(); }
    catch (mal) { avisar(mal.message, true); if (cambiado(mal)) borrarPlantilla(p); }
  };
  const d = dialogo(`Eliminar «${p.nombre}»`, no ? h("p", {}, `La ${x.otros > 0 ? `usan ${varios(x.otros, "escritorio", "escritorios")} de personas que no gestionas` : `necesitan ${varios(x.despliegues_otros, "despliegue", "despliegues")} de otras personas`}, así que no se puede eliminar. Si no quieres que se use más, ocúltala.`)
    : [loQuePasa(e), !e && h("p", {}, n ? `También se ${n === 1 ? "elimina 1 escritorio que depende de ella" : `eliminan ${n} escritorios que dependen de ella`}, con los archivos de cada persona:` : "No la usa ningún escritorio."), n > 0 && h("div", { class: "corredera", tabindex: "0", role: "group", "aria-label": "Lista" }, tablaUso(p, x.escritorios)),
      !e && dd > 0 && h("p", { class: "nota mal" }, `${dd === 1 ? "La necesita el despliegue" : "La necesitan los despliegues"} ${x.despliegues.map((t) => `«${t}»`).join(", ")}: sin ella no ${dd === 1 ? "podrá" : "podrán"} dar escritorios a quien llegue después.`), !e && h("p", {}, fin)],
  !no && x.sueltos > 0 && h("p", { class: "tenue" }, `${x.sueltos === 1 ? "1 escritorio suelto se queda como está" : `${x.sueltos} escritorios sueltos se quedan como están`}. Cuando la plantilla se borre del todo ya no se podrá restaurar.`),
  conArbol(p.id, cuanto),
  h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, no ? "Cerrar" : "Cancelar"), !no && h("button", { class: "fuerte", onclick: eliminar }, n ? `Eliminar la plantilla y ${varios(n, "escritorio", "escritorios")}` : "Eliminar")));
});
function menuPlantilla(p) {
  const editar = () => { const red = campoPlantilla(p); pedir("Nombre y descripción", null, [["nombre", "Nombre", { maxlength: 40, value: p.nombre }], ["detalle", "Descripción", { maxlength: 140, value: p.detalle, required: false }], ...red.campos], "Guardar", (d) => api(`plantillas/${p.id}/editar`, "POST", red.envio(d))); };
  const l = p.mia ? [
    ["Cambiar el contenido", () => pedir(`Cambiar «${p.nombre}»`, "Se crea un escritorio con esta plantilla. Instala o quita lo que quieras y después elige «Publicar».", [pideEquipo(p)], "Abrir en un escritorio", async (d) => { await api(`plantillas/${p.id}/abrir`, "POST", deNumeros(d)); avisar("Lo tienes en «Escritorios»."); })],
    ["Nombre y descripción", editar], [p.portada ? "Cambiar la portada" : "Poner una portada", () => pedir("Portada", "Se recorta a formato panorámico.", [["imagen", "Imagen", { type: "file", accept: "image/png,image/jpeg,image/webp,image/gif", ayuda: "PNG, JPG, WEBP o GIF, hasta 5 MB." }]], "Usar esta imagen", (d) => subirPortada(p, d.imagen))],
    p.portada && ["Quitar la portada", () => intentar(() => api(`plantillas/${p.id}/portada`, "DELETE"))], [p.activa ? "Ocultar" : "Mostrar", () => intentar(() => api(`plantillas/${p.id}/editar`, "POST", { activa: !p.activa }), p.activa ? "Oculta: ya no se puede elegir para escritorios nuevos." : "Ya se puede volver a elegir.")], ["Ver quién la usa", () => verUso(p)]] : [];
  l.push(["Duplicar", () => pedir("Duplicar plantilla", "La copia es tuya y puedes cambiarla sin tocar esta. No ocupa más disco hasta que la cambies.", [["nombre", "Nombre", { maxlength: 40, value: `Copia de ${p.nombre}`.slice(0, 40) }]], "Duplicar", (d) => api(`plantillas/${p.id}/duplicar`, "POST", d))]);
  if (p.mia && !p.fabrica && !p.usos) l.push(["Convertir en escritorio", () => pedir(`Convertir «${p.nombre}»`, "Deja de ser una plantilla y pasa a ser un escritorio tuyo con todo su contenido.", [pideEquipo(p)], "Convertir", async (d) => { await api(`plantillas/${p.id}/convertir`, "POST", deNumeros(d)); avisar("Lo tienes en «Escritorios»."); })]);
  const otros = datos.personas.filter((q) => ROLES.indexOf(q.rol) >= 1 && q.id !== p.dueno);
  if (p.mia && alMenos("gestor") && otros.length) l.push(["Cambiar de dueño", () => pedir("Cambiar de dueño", "Quien elijas podrá cambiarla, compartirla y eliminarla.", [["dueno", "Dueño nuevo", { opciones: otros.map((q) => [String(q.id), `${q.nombre} (${q.usuario})`]) }]], "Cambiar", (d) => api(`plantillas/${p.id}/dueno`, "POST", { dueno: +d.dueno }))]);
  l.push(...junta("plantilla", p));
  if (p.mia && !p.fabrica) l.push(["Eliminar", () => borrarPlantilla(p), 1]);
  return menuDe("t" + p.id, l);
}
function verPlantillas() {
  const l = datos.plantillas.filter((p) => p.activa || p.mia);
  return [cinta("Plantillas", "Puntos de partida para nuevos escritorios"), h("p", { class: "nota guia" }, "Para crear una, inicia un escritorio, instala lo que necesites y elige «Guardar como plantilla» en su menú."), ...junta("plantillas"),
    h("div", { class: "rejilla" }, l.map((p) => {
      const lista = p.estado === "lista", obra = datos.escritorios.find((e) => e.edita === p.id && e.dueno === yo.id && e.estado !== "desechando" && (e.sin_publicar || e.estado === "guardando")), de = datos.personas.find((q) => q.id === p.dueno);
      return h("article", { class: `tarjeta franja c${colorDe(p.id)}${p.activa ? "" : " oculta"}`, "data-id": p.id }, h("div", { class: "visor" }, p.portada ? h("img", { src: `/api/plantillas/${encodeURIComponent(p.id)}/portada?v=${p.portada}`, alt: "" }) : portada(p.id, colorDe(p.id)), h("div", { class: "velo" }),
        h("div", { class: "rotulo" }, h("h3", {}, p.nombre), h("span", {}, p.usos === 1 ? "La usa 1 escritorio" : `La usan ${p.usos} escritorios`)), h("span", { class: "pestana" }, icono("plantillas"))),
      h("div", { class: "esquina" }, !lista ? h("span", { class: "chapa paso" }, "Guardando") : !p.activa ? h("span", { class: "chapa" }, "Oculta") : p.fabrica && h("span", { class: "chapa" }, "De fábrica"), p.version > 1 && h("span", { class: "chapa" }, "Versión " + p.version), lista && menuPlantilla(p)),
      obra && h("p", { class: "nota guia" }, obra.estado === "guardando" ? "Publicando la versión nueva…" : `Tienes cambios sin publicar en «${obra.nombre}».` + (obra.estado === "listo" ? "" : " Inícialo para publicarlos.")),
      h("div", { class: "mando" }, h("span", { class: "tenue" }, p.detalle || "Sin descripción", de && de.id !== yo.id && h("span", { class: "de" }, "De " + de.nombre)),
        obra ? obra.estado === "listo" && h("button", { onclick: () => publicar(obra) }, "Publicar")
          : p.mia && lista && boton("compartir", "Compartir", "suave", () => conDetalle(p, (x) => compartir(`Compartir «${p.nombre}»`, x.compartido, (lista) => api(`plantillas/${p.id}/compartir`, "POST", { lista }))), { "data-k": "c" + p.id })));
    }))];
}

// Espacio
let reparto = "escritorio";
function verEspacio() {
  const x = traer("almacenaje"), r = x.dato, cabeza = cinta("Almacenamiento", "Lo que ocupa cada escritorio en el servidor");
  if (!r) return [cabeza, esperando(x)];
  const { total, libre } = r.disco, admin = yo.rol === "admin", almacenes = admin && traer("almacenes").dato, suma = (l, f) => l.reduce((n, e) => n + f(e), 0), todo = (e) => e.ocupado + e.en_puntos;
  const juntar = (clave, nombre) => { const m = new Map(); for (const e of r.escritorios) { const k = clave(e), y = m.get(k) || { nombre: nombre(e), n: 0, ocupado: 0, en_puntos: 0 }; y.n++; y.ocupado += e.ocupado; y.en_puntos += e.en_puntos; m.set(k, y); } return [...m.values()].map((y) => ({ ...y, sub: varios(y.n, "escritorio", "escritorios") })); };
  const filas = { escritorio: () => r.escritorios.map((e) => ({ ...e, sub: e.dueno_nombre + (e.grupo ? ` · ${e.grupo}` : "") })), persona: () => juntar((e) => e.dueno, (e) => e.dueno_nombre), grupo: () => juntar((e) => e.categoria + "/" + e.grupo, (e) => e.grupo || "Sin grupo"),
    entrega: () => (r.entregas || []).map((x) => ({ ...x, en_puntos: 0 })), categoria: () => juntar((e) => e.categoria, (e) => datos.categorias.find((c) => c.id === e.categoria)?.nombre || e.categoria), plantilla: () => r.plantillas.map((t) => ({ ...t, en_puntos: 0, sub: t.estado === "papelera" ? "En la papelera" : t.estado === "convertida" ? "Convertida en escritorio" : t.comparte ? "Comparte disco con otra" : "" })) }[reparto]().sort((a, b) => todo(b) - todo(a));
  const mayor = Math.max(1, ...filas.map(todo)), opciones = { escritorio: "Escritorios", persona: "Personas", grupo: "Grupos", ...(datos.categorias.length > 1 ? { categoria: "Categorías" } : {}), ...(r.plantillas.length ? { plantilla: "Plantillas" } : {}), ...(r.entregas?.length ? { entrega: "Entregas" } : {}) };
  const cifra = (t, v, sub) => h("div", { class: "caja cifra" }, h("span", { class: "tenue" }, t), h("strong", {}, v), h("span", { class: "tenue" }, sub));
  const papelera = suma(r.escritorios.filter((e) => e.papelera), todo) + suma(r.plantillas.filter((t) => t.estado === "papelera"), (t) => t.ocupado);
  return [cabeza, h("div", { class: "cifras" }, h("div", { class: "caja cifra ancha" }, h("span", { class: "tenue" }, "Disco del servidor"), h("strong", {}, `${peso(libre)} libres`), barra(total - libre, total, "Disco del servidor en uso"), h("span", { class: "tenue" }, `${peso(total - libre)} usados de ${peso(total)}` + (admin ? `. Pupitre ocupa ${peso(r.pupitre)}` : ""))),
    cifra("Escritorios", peso(suma(r.escritorios, (e) => e.ocupado)), varios(r.escritorios.length, "disco", "discos")), cifra("Puntos de recuperación", peso(suma(r.escritorios, (e) => e.en_puntos)), varios(suma(r.escritorios, (e) => e.puntos), "punto", "puntos")),
    cifra("Plantillas", peso(suma(r.plantillas, (t) => t.ocupado) + (r.versiones || 0)), r.versiones ? `${peso(r.versiones)} en versiones anteriores que aún se usan` : varios(r.plantillas.length, "plantilla", "plantillas")), r.entregas?.length > 0 && cifra("Máquinas entregadas", peso(suma(r.entregas, (x) => x.ocupado)), varios(r.entregas.length, "máquina", "máquinas")), papelera > 0 && cifra("En la papelera", peso(papelera), "Incluido en lo anterior")),
  verAlmacenes(almacenes, { peso, barra, hacer }),
  h("div", { class: "util" }, h("div", { class: "reparto", role: "group", "aria-label": "Repartir por" }, Object.entries(opciones).map(([k, t]) => h("button", { class: "suave", "aria-pressed": String(k === reparto), "data-k": "r" + k, onclick: () => { reparto = k; pintar(true); } }, t))), h("span", { class: "hueco" }),
    alMenos("gestor") && boton("ajustes", "Ajustes", "suave", ajustar), admin && boton("buscar", "Buscar discos sueltos", "suave", huerfanos)),
  filas.length ? cuadro([{ escritorio: "Escritorio", persona: "Persona", grupo: "Grupo", categoria: "Categoría", plantilla: "Plantilla", entrega: "Entrega" }[reparto], "Disco", ...(["plantilla", "entrega"].includes(reparto) ? [] : ["Puntos"]), "Total", ...(reparto === "escritorio" ? [""] : [])], filas.map((f) => [
    h("div", {}, h("strong", {}, f.nombre), " ", f.papelera && h("span", { class: "chapa" }, "En la papelera"), h("div", { class: "tenue" }, f.sub)), h("span", { class: "junto" }, (f.ocupado ? peso(f.ocupado) : "–") + (reparto === "escritorio" ? ` de ${peso(f.capacidad)}` : "")), ...(["plantilla", "entrega"].includes(reparto) ? [] : [f.en_puntos ? peso(f.en_puntos) : "–"]),
    h("div", { class: "medido" }, h("span", { class: "junto" }, todo(f) ? peso(todo(f)) : "–"), barra(todo(f), mayor, "Comparado con el que más ocupa")), ...(reparto === "escritorio" ? [h("td", { class: "fin" }, !f.papelera && h("button", { class: "suave", onclick: () => disco(f.id) }, "Gestionar"))] : [])])) : vacio("Todavía no hay nada", "Cuando haya escritorios verás aquí lo que ocupa cada uno."), admin && estadoDiscos()];
}
async function huerfanos() {
  const l = await consultar(() => api("almacenaje/huerfanos")); if (!l) return;
  if (!l.length) return avisar("No hay discos sueltos.");
  const marcas = l.map((v) => [h("input", { type: "checkbox" }), v]), elegidos = () => marcas.filter(([i]) => i.checked).map(([, v]) => v);
  const d = dialogo("Discos sueltos", h("p", {}, "Están en el almacén del portal, pero ningún escritorio, plantilla ni punto los usa. Suelen quedar de una versión anterior o de una prueba. Bórralos solo si sabes que no hacen falta."),
    h("div", { class: "corredera", tabindex: "0", role: "group", "aria-label": "Lista" }, marcas.map(([i, v]) => h("label", { class: "casilla suelto" }, i, h("span", {}, h("code", {}, v.volumen), h("span", { class: "tenue" }, " " + peso(v.ocupado)))))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"), h("button", { class: "fuerte", onclick: () => {
      const q = elegidos(); if (!q.length) return avisar("Marca los que quieras borrar.", true);
      confirmar("Borrar discos sueltos", `Se ${q.length === 1 ? "borra para siempre 1 disco" : `borran para siempre ${q.length} discos`} (${peso(q.reduce((n, v) => n + v.ocupado, 0))}).`, "Borrar", async () => {
        const r = await hacer(() => api("almacenaje/huerfanos", "POST", { volumenes: q.map((v) => v.volumen) })); if (!r) return;
        d.close(); avisar(varios(r.hechos, "disco borrado.", "discos borrados.")); if (r.quedan.length) avisar("Siguen en uso por otros discos: " + r.quedan.join(", "), true);
      });
    } }, "Borrar los marcados")));
}

// Copias de seguridad. El asistente para sacarlas del servidor está en copias-fuera.js
const DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
// Solo el portal que sabe cifrar manda «cifrado»: con el otro, estas casillas no salen.
function casillasCifrado(r) {
  if (!("cifrado" in r)) return [];
  const frase = (nombre, etiqueta, ayuda) => [nombre, etiqueta, { type: "password", required: false, minlength: 12, maxlength: 200, autocomplete: "new-password", ayuda }];
  return [["cifrar", "Cifrar las copias", { type: "checkbox", checked: r.cifrado, ayuda: "Apunta la frase fuera de este servidor. Sin ella no se pueden recuperar las copias en un servidor nuevo, y nadie puede sacarla." }],
    [frase("frase", r.cifrado ? "Frase nueva" : "Frase", r.cifrado ? "Déjala vacía para seguir con la de ahora." : "De 12 a 200 caracteres."), frase("repetida", "Repite la frase")]];
}
// Devuelve lo que hay que añadir a los ajustes: nada si no cambia, la frase nueva o false para dejar de cifrar.
function cambioCifrado(r, d) {
  if (!("cifrado" in r)) return {};
  if (!d.cifrar) return r.cifrado ? { cifrado: false } : {};
  if ((d.frase || "") !== (d.repetida || "")) throw new Error("Las dos frases no coinciden.");
  if (!d.frase && !r.cifrado) throw new Error("Escribe la frase con la que cifrar las copias.");
  return d.frase ? { cifrado: d.frase } : {};
}
function ajustarCopias(r) {
  const a = r.ajustes;
  pedir("Copias de seguridad", null, [["activa", "Hacer copias automáticas", { type: "checkbox", checked: a.activa }], [["cada", "Cada cuánto", { opciones: [["dia", "Cada día"], ["semana", "Cada semana"]], value: a.cada }], ["dia", "Si es cada semana, el", { opciones: DIAS.map((t, n) => [String(n), t]), value: String(a.dia) }]],
    [["hora", "Hora", { type: "time", value: a.hora }], ["conservar", "Copias que se conservan", { type: "number", min: 1, max: 60, value: a.conservar }]],
    ["carpeta", "Carpeta del servidor", { value: a.carpeta, required: false, placeholder: r.por_defecto, spellcheck: "false", ayuda: "Para cambiarla es más fácil «Guardarlas en otro equipo». Vacío usa la carpeta de siempre." }], ...casillasCifrado(r)],
  "Guardar", async (d) => api("copias/ajustes", "POST", { activa: d.activa, cada: d.cada, dia: +d.dia, hora: d.hora, conservar: +d.conservar, carpeta: d.carpeta, ...cambioCifrado(r, d) }).then(() => { sabido.get("copias").hora = 0; avisar("Ajustes guardados."); }));
}
function verSaltados(c) {
  const d = dialogo("Lo que falta en esta copia", h("p", { class: "tenue" }, "Estos discos no se pudieron copiar bien y se han dejado fuera. El resto de la copia sirve."), h("div", { class: "corredera", tabindex: "0", role: "group", "aria-label": "Lista" }, cuadro(["Disco", "Por qué"], c.saltados.map((s) => [s.nombre, s.motivo]))), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
}
function recuperar(c) {
  const l = [...c.escritorios].sort((a, b) => `${a.dueno_nombre} ${a.nombre}`.localeCompare(`${b.dueno_nombre} ${b.nombre}`, "es"));
  pedir("Recuperar un escritorio", `Vuelve a como estaba el ${cuando(c.cuando)}. Si todavía existe, lo que hay ahora ${c.escritorios.some((e) => e.ahora && !guarda(e.categoria)) ? "se pierde si en su categoría no se guarda lo eliminado" : "se guarda como punto de recuperación"}. Si tiene un segundo disco, ese se queda como está.`, [["escritorio", "Escritorio", { opciones: l.map((e) => [e.id, `${e.dueno_nombre || "?"}: ${e.nombre}${!e.ahora ? " (ya no existe)" : e.ahora === "papelera" ? " (en la papelera)" : ""}`]) }]], "Recuperar",
    async (d) => { await api(`copias/${c.id}/recuperar`, "POST", d); sabido.get("copias").hora = 0; });
}
// Solo el portal en Rust sabe contestar esto: con el de Python no se enseña nada.
function porEscritorio() {
  const x = traer("copias/escritorios"), l = x.dato?.escritorios;
  if (!l?.length) return null;
  const sin = l.filter((e) => !e.copia).length;
  return h("details", { class: "caja", "data-k": "por-escritorio" }, h("summary", {}, icono("copia"), sin ? `Última copia de cada escritorio: ${varios(sin, "escritorio sin copia", "escritorios sin copia")}` : "Última copia de cada escritorio"),
    h("p", { class: "tenue" }, "La copia más reciente que tiene su disco de ahora y no ha fallado al comprobarla. Lo hecho después no está en ella."),
    cuadro(["Escritorio", "De", "Última copia buena"], l.map((e) => [e.nombre, e.dueno_nombre, !e.copia ? "Ninguna" : h("span", { class: "junto" }, cuando(e.cuando) + (e.comprobada ? "" : " · sin comprobar"))])));
}
function verCopias() {
  const x = traer("copias"), r = x.dato, cabeza = cinta("Copias de seguridad", "Cuentas, ajustes, plantillas y discos, para poder rehacerlo todo");
  if (!r) return [cabeza, esperando(x)];
  const a = r.ajustes, t = r.trabajo, u = r.ultima, av = r.aviso, ocupado = !!t;
  const estado = (c) => c.mal ? h("span", { class: "chapa error" }, "No se puede leer") : c.comprobada?.mal ? h("span", { class: "chapa error" }, "Dañada") : c.saltados.length ? h("button", { class: "chapa paso pulsable", onclick: () => verSaltados(c) }, c.saltados.length === 1 ? "Falta 1 disco" : `Faltan ${c.saltados.length} discos`) : h("span", { class: "chapa listo" }, c.comprobada ? "Comprobada" : "Completa");
  return [cabeza, r.mal && h("p", { class: "nota mal" }, r.mal), u && !u.ok && h("p", { class: "nota mal" }, `La copia del ${cuando(u.cuando)} no se completó. ${u.texto}`), av && !t && (!u || u.ok || av.cuando !== u.cuando) && Date.now() / 1000 - av.cuando < 3600 && av.texto !== u?.texto && h("p", { class: "nota " + (av.ok ? "guia" : "mal") }, av.texto),
    r.sitio && donde(r.sitio) && h("p", { class: "nota " + (["mismo", "memoria"].includes(r.sitio.donde) ? "mal" : "guia") }, donde(r.sitio)),
    t && h("div", { class: "caja trabajo", role: "status" }, h("div", { class: "entre" }, h("div", {}, h("strong", {}, t.que), h("div", { class: "tenue" }, t.texto)), h("button", { class: "suave", onclick: () => hacer(() => api("copias/parar", "POST")) }, "Detener")), t.total > 0 ? barra(Math.min(t.hecho, t.total), t.total, "Avance") : h("progress", { class: "uso", "aria-label": "En marcha" })),
    h("div", { class: "util con-texto" }, h("p", { class: "tenue" }, a.activa ? `Se hace sola ${a.cada === "dia" ? "cada día" : `cada ${DIAS[a.dia]}`} a las ${a.hora}. Se conservan ${varios(a.conservar, "copia", "copias")}.` : "Las copias automáticas están desactivadas.", !r.mal && ` Quedan ${peso(r.libre)} en la carpeta de copias.`),
      boton("disco", "Guardarlas en otro equipo", "suave", () => otroEquipo(r)), boton("ajustes", "Ajustes", "suave", () => ajustarCopias(r)), boton("copia", "Hacer una copia ahora", null, () => hacer(() => api("copias", "POST")), { disabled: ocupado || !!r.mal })),
    r.copias.length ? cuadro(["Fecha", "Contiene", "Tamaño", "Estado", ""], r.copias.map((c) => [h("div", { class: "junto" }, h("strong", {}, c.cuando ? cuando(c.cuando) : c.id), c.quien && h("div", { class: "tenue" }, c.quien === "El portal" ? "Automática" : `Pedida por ${c.quien}`), c.cifrada && h("div", { class: "tenue" }, "Cifrada")),
      c.mal ? c.mal : h("div", { class: "junto" }, varios(c.discos, "disco", "discos"), c.vivos > 0 && h("div", { class: "tenue" }, `${varios(c.vivos, "copiado", "copiados")} en marcha`)), c.mal ? "–" : h("div", { class: "junto" }, peso(c.bytes), c.propios < c.bytes && h("div", { class: "tenue" }, `${peso(c.propios)} solo suyos`)), estado(c),
      h("td", { class: "fin" }, h("div", { class: "fila" }, !c.mal && h("button", { class: "suave", disabled: ocupado || !c.escritorios.length, onclick: () => recuperar(c) }, "Recuperar un escritorio"),
        menuDe("k" + c.id, [!c.mal && !ocupado && ["Comprobar que está bien", () => hacer(() => api(`copias/${c.id}/comprobar`, "POST"))], !c.mal && c.saltados.length > 0 && ["Ver lo que falta", () => verSaltados(c)],
          !ocupado && ["Eliminar", () => confirmar("Eliminar la copia", `Se borra para siempre la copia${c.cuando ? ` del ${cuando(c.cuando)}` : ""}. Las demás no cambian.`, "Eliminar", () => hacer(() => api("copias/" + c.id, "DELETE"))), 1]])))])) : !r.mal && vacio("Todavía no hay copias", "Haz una ahora o activa las automáticas en Ajustes. Los escritorios pueden seguir en marcha."),
    r.copias.length > 0 && porEscritorio(),
    r.ruta && h("details", { class: "caja rehacer", "data-k": "rehacer" }, h("summary", {}, icono("info"), "Cómo rehacer el portal entero"), h("p", {}, "En un servidor con Pupitre recién instalado y parado, abre una terminal en la carpeta del portal y ejecuta:"), h("p", {}, h("code", { class: "orden" }, `${r.copias[0]?.cifrada ? "pupitre copias" : "python -m vdi.copias"} restaurar ${r.ruta}/${r.copias[0]?.id || "copia-…"}`)),
      r.copias[0]?.cifrada && h("p", {}, "Está cifrada: te pedirá la frase."),
      h("p", { class: "tenue" }, "Comprueba la copia antes de empezar y no toca un portal que ya tenga cuentas. Al terminar, inicia el portal: todos los escritorios estarán parados."))];
}
ganchos.encima.push(() => datos?.copias?.aviso && aqui() !== "copias" ? [h("p", { class: "nota mal arriba" }, datos.copias.aviso, " ", h("a", { href: "#copias" }, "Ver copias"))] : []);

ganchos.vistas.push({ id: "plantillas", titulo: "Plantillas", ver: verPlantillas, icono: "plantillas", rol: "docente", seccion: "Docencia", orden: 20 },
  // El alumnado solo la ve cuando tiene algo dentro.
  { id: "papelera", titulo: "Papelera", ver: verPapelera, icono: "papelera", get rol() { return datos?.papelera?.n ? "alumno" : "docente"; }, seccion: "", orden: 80, al_entrar: alEntrar("papelera") },
  { id: "almacenamiento", titulo: "Almacenamiento", ver: verEspacio, icono: "disco", rol: "docente", seccion: "Gestión", orden: 60, al_entrar: () => { alEntrar("almacenaje")(); alEntrar("almacenes")(); } },
  { id: "copias", titulo: "Copias de seguridad", ver: verCopias, icono: "copia", rol: "admin", seccion: "Gestión", orden: 70, al_entrar: alEntrar("copias") });
