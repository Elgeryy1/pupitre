import { icono, portada } from "./dibujos.js";
import { ROL, alMenos, api, app, avisar, boton, cinta, conectar, confirmar, credenciales, cuando, datos, dialogo, equipo, fijar, formulario, ganchos, gb, guarda, h, iniciales, injertar, intentar, junta, llano, logo, menuDe, nombreGrupo, nuevaClave, numeros, oculto, pedir, pintar, plazo, ponerPolitica, puerta, quitarDialogos, redondo, refrescar, repetida, salir, sesion, senas, sueltosDe, volver, yo, avisoAparte, porQue, cargarCentro, pestana, avisados, verAvisos, olvidarRastro } from "./nucleo.js";
import { arrancarDeCero } from "./partes/suspender.js";
import "./partes/indice.js";
import { avisoDesuso } from "./partes/desuso.js";
import { avisoApagado, nuevoEscritorio, puedeCrear } from "./partes/equipos.js";
let huella = "", pintado = 0, reloj = 0, enMenu = "";
let apretado = false, eligiendo = 0;       // con el botón del ratón (o el dedo) apoyado, y hasta cuándo se espera a quien abre un desplegable
let vista = localStorage.getItem("vista") === "tabla" ? "tabla" : "tarjetas", texto = "", orden = ["", 1];
const PAGINA = 60;                         // tarjetas que se pintan de una vez; el resto, al acercarse al final
let tope = PAGINA;
const filtros = new Set(), marcados = new Set();
let marcando = false;                      // con casillas, para dar la misma orden a varios
const fotos = new Map();

// Para las partes que pintan escritorios a su manera (el aula, los despliegues)
export { ESTADOS, QUIETO, VIVO, abrir, chapa, clase, color, datosDe, hacer, imagen, opciones, tarjeta };

// Puerta de entrada
async function iniciar() {
  porAbrir = null;
  clearTimeout(reloj); fijar({ datos: null }); huella = "";
  quitarDialogos();
  let r;
  await cargarCentro();
  try { r = await api("yo"); } catch (e) { app.replaceChildren(h("p", { class: "cargando" }, e.message + " Reintentando…")); reloj = setTimeout(iniciar, 3000); return; }
  fijar({ yo: r.persona }); ponerPolitica(r.politica); if (yo && !yo.suplente) sesion.recordar(yo.usuario);
  if (!yo) olvidarRastro();                  // caducada o cerrada en otra pestaña: aquí no queda nada de quien estaba
  if (!r.configurado) {
    return puerta("Primer acceso", "Crea la cuenta de administración. El código de instalación está guardado en el servidor.", formulario([
      ["codigo", "Código de instalación", { secreto: true, autocomplete: "off", inputmode: "numeric", placeholder: "0000-0000-0000-0000" }],
      ["nombre", "Tu nombre", { autocomplete: "name", maxlength: 60 }], ["usuario", "Usuario", { autocomplete: "username", maxlength: 32, autocapitalize: "none" }],
      ["clave", "Contraseña", nuevaClave()], ["otra", "Repite la contraseña", { type: "password", autocomplete: "new-password" }],
    ], "Crear cuenta y entrar", async (d) => { repetida(d, "clave", "otra"); await api("configurar", "POST", d); await iniciar(); }));
  }
  for (const f of ganchos.puerta) if (await f(r)) return;
  if (r.otra) {
    const seguir = async () => { sesion.poner(r.otra.marca); await iniciar(); };
    if (sesion.quien === r.otra.usuario) return seguir();         // la misma persona de siempre, que llega desde Moodle o ha entrado en otra pestaña
    if (sessionStorage.getItem("proveedor")) { sessionStorage.removeItem("proveedor"); return seguir(); }       // vuelve de entrar con Google o similar
    return puerta("¿Eres tú?", `En este navegador hay abierta una sesión de ${r.otra.nombre} (${r.otra.usuario}) que no se abrió desde esta página. Si no eres tú, no sigas con ella.`,
      formulario([], `Seguir como ${r.otra.nombre}`, seguir), h("div", { class: "entrada-mas" }, h("button", { type: "button", class: "enlace", onclick: async () => { sesion.poner(r.otra.marca); await api("salir", "POST").catch(() => {}); sesion.poner("-"); iniciar(); } }, "Entrar con mi cuenta")));
  }
  if (!yo) {
    const mas = h("div", { class: "entrada-mas" });
    Promise.all(ganchos.entrada.map((f) => f().catch(() => null))).then((l) => mas.append(...l.flat(3).filter(Boolean)));
    return puerta("Entrar", null, formulario([["usuario", "Usuario", { autocomplete: "username", autocapitalize: "none" }], ["clave", "Contraseña", { type: "password", autocomplete: "current-password" }]],
      "Entrar", async (d) => { await api("entrar", "POST", d); await iniciar(); }), mas);
  }
  if (yo.cambiar) {
    return puerta("Elige tu contraseña", `Hola, ${yo.nombre}. ${yo.motivo || "La que te han dado es temporal."}`, formulario(camposClave(yo.motivo ? "Contraseña actual" : "Contraseña temporal"), "Guardar y continuar", cambiarClave));
  }
  const ir = /^#ir\/consola\/([\w-]{1,40})$/.exec(location.hash); if (ir) return location.replace("/consola?id=" + ir[1]);
  await refrescar();
}
const camposClave = (t) => [["actual", t, { type: "password", autocomplete: "current-password" }], ["nueva", "Contraseña nueva", nuevaClave()], ["otra", "Repite la contraseña nueva", { type: "password", autocomplete: "new-password" }]];
async function cambiarClave(d) { repetida(d, "nueva", "otra"); await api("clave", "POST", d); avisar("Contraseña cambiada."); await iniciar(); }

// Escritorios
const ESTADOS = { creando: ["Preparando", "paso"], apagado: ["Parado", ""], arrancando: ["Arrancando", "paso"], listo: ["En marcha", "listo"], apagando: ["Parando", "paso"], restaurando: ["Restaurando", "paso"], guardando: ["Guardando plantilla", "paso"], copiando: ["Copiando disco", "paso"], desechando: ["Eliminando", "paso"], borrando: ["Eliminando", "paso"], error: ["Error", "error"], suspendiendo: ["Suspendiendo", "paso"], suspendido: ["Suspendido", ""] };
const VIVO = ["listo", "arrancando"], QUIETO = ["apagado", "error"];
const hacer = (e, que, bien) => { if (que !== "encender" && porAbrir?.id === e.id) porAbrir = null; return intentar(() => api(`escritorios/${e.id}/${que}`, "POST"), bien); };
const abrir = (e) => { porAbrir = null; const f = junta("principal", e)[0]; if (f) f(); else location.href = "/consola?id=" + encodeURIComponent(e.id); };
// «Iniciar y abrir»: la consola ya espera a que arranque. Un programa aparte se abre cuando el escritorio está en marcha
// y ya responde.
// Solo queda pendiente lo último que se pidió, y se olvida si la persona para, abre otro, cambia de sección o sale.
let porAbrir = null;
async function iniciarYAbrir(e) {
  const p = porAbrir = { id: e.id };
  if (!await hacer(e, "encender") || porAbrir !== p) { if (porAbrir === p) porAbrir = null; return; }       // el porqué ya se ha avisado
  if (!junta("principal", e).length) return abrir(e);
  p.hasta = Date.now() + 180000; abrirPendiente(); pintar(true);
}
function abrirPendiente() {
  const p = porAbrir; if (!p?.hasta) return;
  const e = datos.escritorios.find((x) => x.id === p.id);
  const falta = e?.estado === "listo" && junta("mando", e)[0]?.espera;          // en marcha, pero aún no responde
  if (e && !e.no_abre && (e.estado === "arrancando" || falta) && Date.now() < p.hasta) return;
  porAbrir = null;
  if (!e) return;
  if (e.estado === "listo" && !e.no_abre && !falta) return abrir(e);
  avisar(`«${e.nombre}» no se ha abierto: ${e.no_abre || e.aviso || (e.estado === "arrancando" || falta ? "tarda demasiado. Ábrelo cuando esté en marcha." : "se ha parado antes de estar en marcha.")}`, true);
}
ganchos.datos.push(abrirPendiente);
ganchos.salir.push(() => { porAbrir = null; });
const ajena = (e) => e.dueno !== yo.id;
// Lo tuyo, siempre en turquesa. Cada grupo, su propio color en todas las vistas.
const color = (e) => { if (e.dueno === yo.id) return 0; const g = [...new Set(datos.escritorios.filter(ajena).map((x) => x.grupo))].sort(); return 1 + g.indexOf(e.grupo) % 5; };
const chapa = (e) => h("span", { class: "chapa " + ESTADOS[e.estado][1] }, ESTADOS[e.estado][0]);
// En marcha: pantalla en directo. Parado: cómo se dejó. Sin captura: su portada.
function imagen(e) {
  if (e.portada && e.estado !== "listo") return h("div", { class: "lienzo" }, h("img", { src: `/api/equipos/${e.id}/portada?v=${e.portada}`, alt: "" }));
  const f = fotos.get(e.id), vale = f && (VIVO.includes(e.estado) || QUIETO.includes(e.estado) || e.estado === "suspendido");
  return h("div", { class: "lienzo" + (e.estado === "listo" ? "" : " dormido"), "data-foto": e.id }, vale ? h("img", { src: f.url, alt: "" }) : portada(e.id, color(e)));
}
function opciones(e) {
  const vivo = VIVO.includes(e.estado), quieto = QUIETO.includes(e.estado), docente = alMenos("docente"), l = [];
  if (e.estado === "listo") l.push(["Reiniciar", () => hacer(e, "reiniciar")], ["Forzar reinicio", () => confirmar("Forzar el reinicio", "Es como pulsar el botón de reinicio del ordenador. Se puede perder lo que no esté guardado.", "Forzar", () => hacer(e, "reset"))]);
  if (vivo || e.estado === "apagando") l.push(["Forzar parada", () => confirmar("Forzar la parada", "Se corta la corriente al escritorio. Se puede perder lo que no esté guardado.", "Forzar", () => hacer(e, "forzar"))]);
  if (docente && e.estado === "listo" && !e.limitado) l.push(["Guardar como plantilla", () => pedir("Guardar como plantilla", "El escritorio se parará y su contenido completo servirá de punto de partida para otros. Antes, cierra sesión en webs y borra lo personal: todo se copia." + (e.disco2_gb ? " Su segundo disco no se guarda." : ""),
    [["nombre", "Nombre de la plantilla", { maxlength: 40 }], ["detalle", "Descripción", { maxlength: 140, required: false }]], "Guardar plantilla", (d) => api("plantillas", "POST", { ...d, escritorio: e.id }))]);
  if ((vivo || quieto) && !e.sin_restaurar && !e.propio) l.push(["Restaurar", () => confirmar(`Restaurar «${e.nombre}»`, `El escritorio${ajena(e) ? ` de ${e.dueno_nombre}` : ""} vuelve al estado de la plantilla. ` + (e.suelto ? `Ahora está suelto: volverá a depender de «${e.plantilla_nombre}». Se pierde lo que le diferencia de ella. ` : "") + (e.disco2_gb ? "El segundo disco se queda como está. " : "") + (guarda(e.categoria) ? `Lo que hay ahora se guarda ${plazo(guarda(e.categoria))} en sus puntos de recuperación.` : "Se borran para siempre todos sus archivos y programas."), guarda(e.categoria) ? "Restaurar" : "Borrar y restaurar", () => hacer(e, "restaurar")), 1]);
  l.push(...junta("opciones", e));
  if ((docente || e.creador === yo.id) && (vivo || quieto || e.estado === "suspendido")) l.push(["Eliminar", () => confirmar(`Eliminar «${e.nombre}»`, (e.estado === "suspendido" ? "Lo que quedó abierto sin guardar se pierde. " : "") + (guarda(e.categoria) ? `El escritorio de ${e.dueno_nombre} va a la papelera con todos sus archivos. Se puede recuperar durante ${plazo(guarda(e.categoria))}.` : `Se borra para siempre el escritorio de ${e.dueno_nombre} con todos sus archivos.`), "Eliminar", () => intentar(() => api("escritorios/" + e.id, "DELETE"))), 1]);
  return menuDe(e.id, l);
}
// Otros visores: menú pequeño pegado al botón «Abrir».
// Cada una dice si ya responde (e.abre) y, si no, por qué (e.abre_mal).
function otraForma(e, [t, f, v], n, l) {
  const como = e.abre?.[v], mal = e.abre_mal?.[v], dicho = l.slice(0, n).some((x) => e.abre_mal?.[x[2]] === mal);
  return h("button", { "data-k": `v${e.id}-${n}`, "aria-disabled": como === "espera" ? "true" : null, onclick: (ev) => {
    if (como === "espera") return avisar("Aún se está preparando. Se activa solo en cuanto responda.");
    ev.currentTarget.closest("details").open = false; f();
  } }, h("span", {}, t, como === "espera" && " · preparando…", como === "no" && " · no responde"), mal && !dicho && h("small", {}, mal));
}
const otras = (e) => { const l = junta("abrir", e); return l.length ? [h("details", { class: "menu otras", "data-k": "v" + e.id }, h("summary", { class: "boton", "aria-label": "Más formas de abrir", title: "Más formas de abrir" }, icono("baja")), h("div", { role: "group", "aria-label": "Más formas de abrir" }, l.map((x, n) => otraForma(e, x, n, l))))] : []; };
// «Abrir», o «Preparando…» mientras no responde ninguna forma.
// En la tabla no cabe decir con qué: queda en el nombre del botón.
function principal(e, corto) {
  const m = junta("mando", e)[0], como = m?.texto || "Abrir";
  return m?.espera ? h("button", { class: "espera", "aria-disabled": "true", "data-k": "a" + e.id }, "Preparando…") : boton("abrir", corto ? "Abrir" : como, null, () => abrir(e), { "data-k": "a" + e.id, "aria-label": corto ? como : null, title: corto ? como : null });
}
const explica = (e, clase) => { const n = junta("mando", e)[0]?.nota; return n && h("p", { class: clase }, n); };
const noAbrir = (e) => h("button", { class: "suave", title: "Se abrirá en cuanto arranque. Púlsalo para que no se abra solo.", "data-k": "n" + e.id, onclick: () => { porAbrir = null; pintar(true); } }, "No abrir solo");
function mandos(e, corto) {
  if (e.no_abre) return [h("button", { class: "espera", disabled: true }, "Ahora no se puede abrir")];
  // Si no se pudo recuperar, lo dice su aviso: se puede reintentar o arrancar de cero.
  if (e.estado === "suspendido") return [e.aviso && h("button", { class: "suave", "data-k": "n" + e.id, onclick: () => arrancarDeCero(e) }, "Arrancar normal"), boton("iniciar", "Reanudar", "iniciar", () => hacer(e, "encender"), { "data-k": "e" + e.id })].filter(Boolean);
  if (QUIETO.includes(e.estado)) return [boton("iniciar", "Iniciar", "iniciar", () => hacer(e, "encender"), { "data-k": "e" + e.id }), !ajena(e) && boton("abrir", "Iniciar y abrir", null, () => iniciarYAbrir(e), { "data-k": "y" + e.id })].filter(Boolean);
  if (e.estado === "listo") return [boton("parar", "Parar", "parar", () => hacer(e, "apagar"), { "data-k": "p" + e.id }), principal(e, corto), porAbrir?.id === e.id && junta("mando", e)[0]?.espera && noAbrir(e), ...otras(e)].filter(Boolean);
  if (e.estado === "arrancando") return [boton("parar", "Parar", "parar", () => hacer(e, "apagar"), { "data-k": "p" + e.id }), porAbrir?.id === e.id ? noAbrir(e) : h("button", { class: "espera", disabled: true }, "Arrancando…")];
  return [h("button", { class: "espera", disabled: true }, ESTADOS[e.estado][0] + "…")];
}
function datosDe(e) {
  const dato = (k, v) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v)), pieza = (i, x) => h("span", { class: "ficha" }, icono(i), x);
  return [h("dl", {}, dato("De", e.dueno_nombre + (e.grupo ? ` · ${e.grupo}` : "")), dato("Plantilla", e.plantilla_nombre + (e.suelto ? " (suelto: ya no depende de ella)" : "")), dato("Creado", cuando(e.creado)), dato("Último acceso", cuando(e.visto))),
    h("div", { class: "fila" }, pieza("cpu", `${e.cpu} CPU`), pieza("ram", gb(e.ram)), pieza("red", e.red === "internet" ? "Con internet, sin red local" : "Sin red"))];
}
function informacion(e) {
  const d = dialogo("Información", h("button", { class: "cerrar", "aria-label": "Cerrar", onclick: () => d.close() }, icono("cierra")), h("div", { class: "caja franja c" + color(e) }, h("div", { class: "entre" }, h("h3", {}, e.nombre), chapa(e)), datosDe(e), junta("informacion", e)));
}
function tarjeta(e) {
  const m = mandos(e), t1 = ajena(e) ? e.dueno_nombre : e.nombre, t2 = ajena(e) ? e.nombre : e.plantilla_nombre;
  return h("article", { class: "tarjeta franja c" + color(e), "data-id": e.id },
    h("div", { class: "visor" }, imagen(e), h("div", { class: "velo" }), marcando ? h("label", { class: "marca-caja" }, casilla(e)) : VIVO.includes(e.estado) && !e.no_abre && h("button", { class: "toca", "aria-label": `Abrir ${e.nombre} de ${e.dueno_nombre}`, onclick: () => abrir(e) }),
      h("span", { class: "pestana" }, icono(ajena(e) || yo.rol === "alumno" ? "clase" : "escritorios")), h("div", { class: "rotulo" }, h("h3", {}, t1), h("span", {}, t1 === t2 ? `${gb(e.ram)} · ${e.cpu} CPU` : t2))),
    h("div", { class: "esquina" }, chapa(e), junta("chapas", e), redondo("info", "Información", () => informacion(e)), opciones(e)),
    e.no_abre && h("p", { class: "nota" }, e.no_abre), e.motivo_parada && h("p", { class: "nota" }, porQue(e.motivo_parada)), avisoAparte(e) && h("p", { class: "nota" + (e.estado === "error" ? " mal" : "") }, e.aviso), avisoApagado(e), avisoDesuso(e), explica(e, "nota"), h("div", { class: "mando" + (m.length < 2 ? " solo" : "") }, m));
}
const casilla = (e) => h("input", { type: "checkbox", "data-k": "c" + e.id, "aria-label": `Marcar ${e.nombre} de ${e.dueno_nombre}`, checked: marcados.has(e.id), onchange: (ev) => { ev.target.checked ? marcados.add(e.id) : marcados.delete(e.id); pintar(true); } });
const COLUMNAS = [["Nombre", (e) => ajena(e) ? e.dueno_nombre : e.nombre], ["Plantilla", (e) => e.plantilla_nombre], ["Estado", (e) => ESTADOS[e.estado][0]], ["Último acceso", (e) => e.visto || 0]];
function tabla(es) {
  const f = COLUMNAS.find(([n]) => n === orden[0])?.[1], l = f ? [...es].sort((a, b) => orden[1] * (typeof f(a) === "number" ? f(a) - f(b) : f(a).localeCompare(f(b), "es"))) : es;
  return h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, marcando && h("th", {}, "Marcar"), h("th", {}, oculto("Pantalla")), COLUMNAS.map(([n]) => h("th", { "aria-sort": n === orden[0] ? (orden[1] > 0 ? "ascending" : "descending") : null }, h("button", { class: "orden", "data-k": "o" + n, onclick: () => { orden = [n, n === orden[0] ? -orden[1] : 1]; pintar(true); } }, n, icono("ordena")))), h("th", {}, "Acciones"), h("th", {}, oculto("Información y más opciones")))),
    h("tbody", {}, l.map((e) => h("tr", { "data-id": e.id }, marcando && h("td", {}, casilla(e)), h("td", {}, h("div", { class: "mini c" + color(e) }, imagen(e))), h("td", {}, h("strong", {}, ajena(e) ? e.dueno_nombre : e.nombre), ajena(e) && h("div", { class: "tenue" }, e.nombre)), h("td", {}, e.plantilla_nombre), h("td", {}, chapa(e), junta("chapas", e), e.no_abre && h("div", { class: "tenue" }, e.no_abre), e.motivo_parada && h("div", { class: "tenue" }, porQue(e.motivo_parada)), avisoAparte(e) && h("div", { class: "tenue" }, e.aviso), avisoApagado(e), avisoDesuso(e), explica(e, "tenue explica")), h("td", { class: "tenue" }, cuando(e.visto)), h("td", {}, h("div", { class: "fila" }, mandos(e, true))), h("td", { class: "fin" }, h("div", { class: "fila" }, redondo("info", "Información", () => informacion(e)), opciones(e))))))),
    h("div", { class: "tenue cuenta" }, l.length === 1 ? "1 fila" : `${l.length} filas`));
}
const pinta = (es) => vista === "tabla" ? tabla(es) : h("div", { class: "rejilla" }, es.map(tarjeta));

const plantillas = () => datos.plantillas.filter((p) => p.estado === "lista" && p.activa).map((p) => [p.id, p.nombre]);
function clase() {
  pedir("Preparar una clase", "Crea una cuenta y un escritorio para cada persona. Si repites un nombre del mismo grupo, no se duplica.",
    [["grupo", "Grupo", { maxlength: 30, placeholder: "Por ejemplo, SMX 1A" }], ["lista", "Alumnado, un nombre por línea", { filas: 7 }], ["plantilla", "Plantilla", { opciones: plantillas() }], ...equipo(), ...junta("campos", "clase"), ["encender", "Iniciar los escritorios ahora", { type: "checkbox" }]],
    "Preparar clase", async (d) => { const r = await api("clase", "POST", { ...numeros(d), nombres: d.lista.split("\n").map((x) => x.trim()).filter(Boolean) }); setTimeout(() => credenciales(r.personas, r.fallos), 50); });
}
const HECHO = { encender: "iniciando", apagar: "parando", restaurar: "restaurándose" };
const grupo = async (g, categoria, accion) => { if (accion !== "encender") porAbrir = null; const r = await intentar(() => api("grupo", "POST", { grupo: g, categoria, accion })); if (r) { avisar(r.hechos ? `${r.hechos} ${r.hechos > 1 ? "escritorios" : "escritorio"} ${HECHO[accion]}.` : "No había nada que hacer."); if (r.fallos.length) avisar("No se ha podido con: " + r.fallos.join(" "), true); } };
// Uno de usar y tirar se borra al pararse: hay que decirlo antes, con su nombre.
function alParar(es) {
  const t = es.filter((e) => e.temporal);
  return (t.length < es.length ? "Los archivos guardados se conservan. Lo que esté a medias sin guardar se puede perder. " : "") + (t.length ? `Se borran para siempre, con todo lo que tienen, por ser de usar y tirar: ${t.slice(0, 5).map((e) => `«${e.nombre}»`).join(", ")}${t.length > 5 ? ` y ${t.length - 5} más` : ""}.` : "");
}
const pararTodos = (es) => confirmar("Parar todos los escritorios", `Se ${es.length > 1 ? `van a parar ${es.length} escritorios` : "va a parar 1 escritorio"}. ${alParar(es)}`, "Parar", () => { porAbrir = null; return aVarios(es, "Parando", (e) => api(`escritorios/${e.id}/apagar`, "POST")); });
// La misma orden a varios, de cuatro en cuatro. Al final dice con cuáles no se ha podido.
async function aVarios(es, que, orden) {
  const nombres = new Map(es.map((e) => [e.id, `«${e.nombre}»` + (ajena(e) ? ` de ${e.dueno_nombre}` : "")])), mal = [];
  let n = 0;
  for (let i = 0; i < es.length && yo; i += 4) await Promise.all(es.slice(i, i + 4).map((e) => orden(e).then(() => { n++; }, (x) => mal.push(`${nombres.get(e.id)}: ${x.message}`))));
  if (!yo) return;                         // se ha cerrado la sesión a mitad: ya se está pidiendo entrar otra vez
  if (n) avisar(`${que} ${n} ${n > 1 ? "escritorios" : "escritorio"}.`);
  if (mal.length) avisar("No se ha podido con: " + mal.join(" "), true);
  await refrescar();
}
const dejarDeMarcar = () => { marcando = false; marcados.clear(); pintar(true); };
// «l»: lo que deja ver el filtro. Lo marcado que no se ve no recibe órdenes.
function barraMarcados(l) {
  const es = l.filter((e) => marcados.has(e.id)), parados = es.filter((e) => QUIETO.includes(e.estado) && !e.no_abre), vivos = es.filter((e) => VIVO.includes(e.estado));
  const quitables = es.filter((e) => (alMenos("docente") || e.creador === yo.id) && [...VIVO, ...QUIETO].includes(e.estado));
  const manda = (lista, que, orden) => { if (que !== "Iniciando" && lista.some((e) => e.id === porAbrir?.id)) porAbrir = null; dejarDeMarcar(); return aVarios(lista, que, orden); };
  const eliminar = () => {
    const fijo = quitables.filter((e) => !guarda(e.categoria)), otros = quitables.length - 10, uno = quitables.length === 1;
    const d = dialogo(uno ? "Eliminar 1 escritorio" : `Eliminar ${quitables.length} escritorios`, h("ul", {}, quitables.slice(0, 10).map((e) => h("li", {}, `«${e.nombre}» de ${e.dueno_nombre}`)), otros > 0 && h("li", {}, `y ${otros} más`)),
      quitables.length > fijo.length && h("p", {}, `${fijo.length ? `${quitables.length - fijo.length} de ellos van` : uno ? "Va" : "Van"} a la papelera con todos sus archivos. Se pueden recuperar durante ${plazo(Math.min(...quitables.map((e) => guarda(e.categoria)).filter(Boolean)))}.`),
      fijo.length > 0 && h("p", { class: "nota mal" }, `${fijo.length === quitables.length ? "Se borran" : `Otros ${fijo.length} se borran`} para siempre, con todos sus archivos.`),
      h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { class: "fuerte", onclick: () => { d.close(); manda(quitables, "Eliminando", (e) => api("escritorios/" + e.id, "DELETE")); } }, "Eliminar")));
  };
  // Cambiar el equipo de varios de una vez: lo hace el servidor, uno a uno y con los permisos de cada uno.
  const editar = () => {
    const ids = es.map((e) => e.id), igual = ["", "No cambiar"];
    pedir(ids.length > 1 ? `Editar ${ids.length} escritorios` : "Editar 1 escritorio", "Solo se cambia lo que elijas. Para cambiar el equipo, el escritorio tiene que estar parado.",
      [["ram", "Memoria", { opciones: [igual, ...datos.rams.map((r) => [String(r), gb(r)])] }], ["cpu", "Procesadores", { opciones: [igual, ...datos.cpus.map((c) => [String(c), String(c)])] }],
        ["red", "Red", { opciones: [igual, ["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]] }]],
      "Cambiar", async (v) => {
        const x = Object.fromEntries(Object.entries(v).filter(([, y]) => y).map(([k, y]) => [k, k === "red" ? y : +y]));
        if (!Object.keys(x).length) throw new Error("Elige qué cambiar.");
        const r = await api("grupo", "POST", { accion: "marcados", orden: "editar", ids, ...x });
        dejarDeMarcar();
        if (r.hechos) avisar(`${r.hechos} ${r.hechos > 1 ? "escritorios cambiados" : "escritorio cambiado"}.`);
        if (r.fallos.length) avisar("No se ha podido con: " + r.fallos.join(" "), true);
        await refrescar();
      });
  };
  return h("div", { class: "marcados", role: "group", "aria-label": "Escritorios marcados" }, h("strong", { role: "status" }, es.length === 1 ? "1 marcado" : `${es.length} marcados`),
    es.length < l.length ? h("button", { class: "suave", "data-k": "todos", onclick: () => { for (const e of l) marcados.add(e.id); pintar(true); } }, `Marcar los ${l.length}`) : h("button", { class: "suave", "data-k": "todos", onclick: () => { marcados.clear(); pintar(true); } }, "Desmarcar"), h("span", { class: "hueco" }),
    parados.length > 0 && boton("iniciar", `Iniciar ${parados.length}`, "iniciar", () => manda(parados, "Iniciando", (e) => api(`escritorios/${e.id}/encender`, "POST"))),
    vivos.length > 0 && boton("parar", `Parar ${vivos.length}`, "parar", () => confirmar(vivos.length > 1 ? `Parar ${vivos.length} escritorios` : "Parar 1 escritorio", alParar(vivos), "Parar", () => manda(vivos, "Parando", (e) => api(`escritorios/${e.id}/apagar`, "POST")))),
    es.length > 0 && boton("menu", "Editar", "suave", editar),
    quitables.length > 0 && boton("papelera", `Eliminar ${quitables.length}`, "peligro", eliminar), h("button", { class: "suave", "data-k": "dejar", onclick: dejarDeMarcar }, "Dejar de marcar"));
}
const porGrupo = (l) => { const g = new Map(); for (const e of l) { const k = e.categoria + "/" + e.grupo; g.set(k, [...(g.get(k) || []), e]); } return [...g]; };
const FILTROS = { mio: ["Tipo", "Personales", "escritorios", (e) => e.dueno === yo.id], clase: ["Tipo", "De clase", "clase", (e) => e.dueno !== yo.id], vivo: ["Estado", "En marcha", "iniciar", (e) => VIVO.includes(e.estado)], quieto: ["Estado", "Parados", "parar", (e) => !VIVO.includes(e.estado)] };
const pasa = (e) => ["Tipo", "Estado"].every((s) => { const a = [...filtros].filter((f) => FILTROS[f][0] === s); return !a.length || a.some((f) => FILTROS[f][3](e)); });
function menuFiltros(todos) {
  const grupo1 = (s) => [h("strong", {}, s), Object.entries(FILTROS).filter(([, f]) => f[0] === s).map(([k, [, t, i, f]]) => h("label", {}, h("input", { type: "checkbox", "data-k": "f" + k, checked: filtros.has(k), onchange: (ev) => { ev.target.checked ? filtros.add(k) : filtros.delete(k); pintar(true); } }), icono(i), h("span", {}, t), h("small", {}, String(todos.filter(f).length))))];
  return h("details", { class: "menu filtros", "data-k": "filtros" }, h("summary", { class: "boton suave" }, icono("filtro"), "Filtros", filtros.size > 0 && h("small", { class: "cuantos" }, String(filtros.size)), icono("baja")), h("div", {}, alMenos("docente") && grupo1("Tipo"), grupo1("Estado")));
}

function verEscritorios() {
  const admin = alMenos("docente"), todos = datos.escritorios, busca = llano(texto.trim()), r = datos.recursos;
  const l = todos.filter((e) => pasa(e) && llano([e.nombre, e.dueno_nombre, e.grupo, e.plantilla_nombre].join(" ")).includes(busca));
  // Primero lo propio y luego los grupos: se pintan los «tope» primeros de ese orden.
  const grupos = porGrupo(l.filter(ajena)), enOrden = [...l.filter((e) => !ajena(e)), ...grupos.flatMap(([, es]) => es)], cabe = new Set(enOrden.slice(0, tope));
  const mios = enOrden.filter((e) => !ajena(e) && cabe.has(e)), faltan = l.length - cabe.size, parables = todos.filter((e) => e.dueno === yo.id && VIVO.includes(e.estado)), otra = vista === "tabla" ? "tarjetas" : "tabla";
  const cabeza = cinta("Escritorios", admin ? "Crea y abre escritorios virtuales al instante" : "Lo que guardas sigue ahí cuando los paras. Tu docente puede ver tu pantalla.");
  const altas = [admin && boton("clase", "Preparar una clase", "suave", clase), junta("altas"), puedeCrear() && boton("mas", "Nuevo escritorio", null, nuevoEscritorio)];
  if (!todos.length) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, admin ? "Crea tu primer escritorio" : "Aún no tienes escritorios"), h("p", { class: "tenue" }, admin ? "Estará listo en unos segundos y se abre aquí mismo, en el navegador." : "Pídele uno a tu docente. Aparecerá aquí."), h("div", { class: "fila centro" }, altas))];
  return [cabeza, h("div", { class: "util" },
    h("button", { class: "suave cuadro", "aria-label": "Ver como " + otra, title: "Ver como " + otra, "data-k": "vista", onclick: () => { vista = otra; localStorage.setItem("vista", vista); pintar(true); } }, icono(otra)),
    !marcando && todos.length > 1 && h("button", { class: "suave cuadro", "aria-label": "Marcar varios", title: "Marcar varios", "data-k": "marcar", onclick: () => { marcando = true; pintar(true); } }, icono("hecho")),
    h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": "Buscar escritorios", placeholder: "Buscar", "data-k": "busca", value: texto, oninput: (ev) => { texto = ev.target.value; tope = PAGINA; pintar(true); } }), !texto && h("kbd", { "aria-hidden": "true" }, "/")),
    menuFiltros(todos), h("span", { class: "hueco" }), parables.length > 0 && boton("parar", "Parar los míos", "parar", () => pararTodos(parables)), altas),
  admin && r.ram_uso / r.ram_max > 0.85 && h("p", { class: "nota" }, "Queda poca memoria. Para los escritorios que no se usen y podrás iniciar otros."),
  admin && r.disco_libre < 30 * 2 ** 30 && h("p", { class: "nota mal" }, `Solo quedan ${Math.floor(r.disco_libre / 2 ** 30)} GB de disco en el servidor.`),
  !l.length && h("div", { class: "caja vacio" }, h("h2", {}, "Nada coincide"), h("p", { class: "tenue" }, "Prueba con otro nombre o quita el filtro."), h("button", { class: "suave", onclick: () => { texto = ""; filtros.clear(); pintar(true); } }, "Quitar filtros")),
  mios.length > 0 && pinta(mios),
  grupos.map(([g, todosEs]) => [g, todosEs.filter((e) => cabe.has(e))]).filter(([, es]) => es.length).map(([, es]) => {
    const { grupo: g, categoria: c } = es[0], suyos = todos.filter((e) => e.grupo === g && e.categoria === c && e.dueno !== yo.id), nombre = g && nombreGrupo({ nombre: g, categoria: c });
    return h("section", { class: `grupo c${color(es[0])}`, "data-id": c + "/" + g }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, nombre || "Sin grupo"), h("span", { class: "tenue" }, `${suyos.filter((e) => e.estado === "listo").length} de ${suyos.length} en marcha`)),
      g && boton("iniciar", "Iniciar todos", "suave", () => grupo(g, c, "encender")), g && boton("parar", "Parar todos", "suave", () => grupo(g, c, "apagar")),
      g && h("button", { class: "peligro", onclick: () => confirmar(`Restaurar todo ${nombre}`, `Los ${suyos.length} escritorios del grupo vuelven a la plantilla.${sueltosDe(suyos)} ` + (guarda(c) ? `Lo que hay ahora en cada uno se guarda ${plazo(guarda(c))} en sus puntos de recuperación.` : "Se borran para siempre los archivos del alumnado."), guarda(c) ? "Restaurar todos" : "Borrar y restaurar", () => grupo(g, c, "restaurar")) }, "Restaurar todos")), pinta(es));
  }), faltan > 0 && h("div", { class: "fila centro mas" }, h("button", { class: "suave", "data-k": "mas", onclick: mostrarMas }, `Mostrar más (quedan ${faltan})`)), marcando && barraMarcados(l)];
}
// La lista de escritorios, buscando ya ese nombre.
export function verEn(t) { texto = t; filtros.clear(); tope = PAGINA; if (location.hash.length > 1) location.hash = ""; else pintar(true); }
const mostrarMas = () => { tope += PAGINA; pintar(true); };
const vigia = new IntersectionObserver((l) => { if (l.some((x) => x.isIntersecting)) mostrarMas(); }, { rootMargin: "300px" });

// Página y refresco
ganchos.vistas.push({ id: "", titulo: "Escritorios", ver: verEscritorios, icono: "escritorios", rol: "alumno", seccion: "", orden: 0 });
const SECCIONES = ["", "Docencia", "Gestión", "Cuenta"];
const vistas = () => ganchos.vistas.filter((v) => alMenos(v.rol) && (!v.si || v.si())).sort((a, b) => SECCIONES.indexOf(a.seccion) - SECCIONES.indexOf(b.seccion) || a.orden - b.orden);
const vistaActual = () => { const l = vistas(); return l.find((v) => v.id === location.hash.slice(1).split("/")[0]) || l[0]; };
const rutaActual = () => vistaActual().id;
function miCuenta() {
  const d = dialogo("Mi cuenta", h("p", {}, h("strong", {}, yo.nombre), ` (${yo.usuario}) · ${ROL[yo.rol]}${yo.grupo ? " · " + yo.grupo : ""}`),
    h("button", { class: "suave", onclick: () => { d.close(); pedir("Cambiar contraseña", null, camposClave("Contraseña actual"), "Cambiar", cambiarClave); } }, "Cambiar contraseña"), avisados().length > 0 && h("button", { class: "suave", onclick: () => { d.close(); verAvisos(); } }, `Últimos avisos (${avisados().length})`), junta("cuenta"),
    h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
}
function repintar(forzar) {
  const v = vistaActual(), ruta = v.id, nueva = JSON.stringify([location.hash, datos, yo]);
  if (!forzar && nueva === huella && Date.now() - pintado < 20000) return;      // sin cambios basta con poner al día los «hace 3 min»
  // No quitarle de las manos lo que está pulsando o eligiendo: se pinta en la siguiente vuelta.
  if (!forzar && (apretado || Date.now() < eligiendo || document.activeElement?.matches?.("main textarea, main input[type=date], main input[type=time], main input[type=datetime-local]"))) return;
  huella = nueva; pintado = Date.now(); eligiendo = 0;
  const abiertos = [...app.querySelectorAll("details[open]")].map((d) => d.dataset.k), enfocado = document.activeElement, senal = senas(enfocado), activo = enfocado?.closest?.("[data-k]"), foco = activo?.dataset.k, cursor = activo?.selectionStart, r = datos.recursos;
  document.title = (alMenos("docente") && datos.ayudas?.length ? `(${datos.ayudas.length}) ` : "") + pestana(v.titulo);
  const lado = h("div", { class: "lado" }, h("button", { class: "salto", "data-k": "salto", onclick: () => document.getElementById("contenido").focus() }, "Ir al contenido"), h("div", { class: "entre" }, logo(), h("button", { class: "limpio", "aria-label": "Plegar el menú", title: "Plegar el menú", "data-k": "pliega", onclick: () => { const c = app.querySelector(".marco").classList.toggle("corto"); localStorage.setItem("corto", c ? "1" : ""); } }, icono("pliega"))),
    h("nav", { "aria-label": "Secciones" }, SECCIONES.map((s) => { const l = vistas().filter((x) => x.seccion === s && !x.oculta); return l.length > 0 && [s && h("div", { class: "seccion" }, s), l.map((x) => h("a", { href: "#" + x.id, title: x.titulo, "aria-current": x.id === ruta ? "page" : null }, icono(x.icono), h("span", {}, x.titulo)))]; })),
    h("div", { class: "pie-lado" }, r && h("div", { class: "medida" }, h("div", {}, h("span", {}, "Memoria"), h("span", {}, `${gb(r.ram_uso)} de ${gb(r.ram_max)}`)), h("progress", { max: r.ram_max, value: r.ram_uso, "aria-label": "Memoria en uso" })),
      h("div", { class: "yo" }, h("button", { class: "limpio cuenta-yo", title: "Mi cuenta", onclick: miCuenta }, h("span", { class: "avatar" }, iniciales(yo.nombre)), h("span", {}, h("strong", {}, yo.nombre), h("small", {}, yo.rol === "alumno" && yo.grupo || ROL[yo.rol]))),
        h("button", { class: "limpio", "aria-label": "Cambiar entre claro y oscuro", title: "Claro u oscuro", "data-k": "tema", onclick: () => ponerTema(document.documentElement.dataset.tema === "oscuro" ? "claro" : "oscuro") }, icono("luna")),
        h("button", { class: "limpio", "aria-label": "Salir", title: "Salir", onclick: salir }, icono("salir")))));
  const cuerpo = h("main", { class: "pag", id: "contenido", tabindex: "-1", "data-id": ruta + location.hash }, junta("encima"), v.ver());      // otra vista es otra página: no se mezcla
  // El marco se conserva: si se cambiara, se saldría de la pantalla completa.
  const marco = app.querySelector(".marco");
  if (marco) injertar(marco, [lado, cuerpo]); else app.replaceChildren(h("div", { class: "marco" + (localStorage.getItem("corto") ? " corto" : "") }, lado, cuerpo));
  if (enMenu !== ruta || !marco) { enMenu = ruta; const a = app.querySelector("nav [aria-current]"), n = a?.parentElement; if (a) for (const x of [n, n.closest(".lado")]) { const c = x.getBoundingClientRect(), y = a.getBoundingClientRect(); if (y.left < c.left || y.right > c.right) x.scrollLeft += y.left - c.left - 40; if (y.top < c.top || y.bottom > c.bottom) x.scrollTop += y.top - c.top - 80; } }
  vigia.disconnect(); const mas = app.querySelector("[data-k=mas]"); if (mas) vigia.observe(mas);
  for (const k of abiertos) { const d = app.querySelector(`details[data-k="${k}"]`); if (d) d.open = true; }
  // Si lo enfocado sigue en la página (quizá en otro sitio), se le devuelve; si se ha cambiado por otro, al de su misma clave.
  if (enfocado?.isConnected) { if (document.activeElement !== enfocado) enfocado.focus({ preventScroll: true }); }
  else if (foco) { const d = app.querySelector(`[data-k="${foco}"]`), x = d?.querySelector("summary") || d; x?.focus({ preventScroll: true }); if (cursor != null && x?.setSelectionRange) x.setSelectionRange(cursor, cursor); }
  if (senal && !enfocado.isConnected) volver(senal);      // sin clave: el que diga lo mismo, del mismo dueño
}
// Lo que pide una persona se pinta siempre; el refresco solo, únicamente si algo cambia y no molesta.
async function actualizar(forzar = false) {
  clearTimeout(reloj);
  if (!yo || yo.cambiar) return;
  try { const d = await api(document.hidden ? "estado?oculto" : "estado"); if (!yo) return; fijar({ datos: d }); junta("datos"); pintar(forzar); } catch (e) { if (!yo) return; if (!datos) avisar(e.message, true); }
  const paso = datos?.escritorios.some((e) => !["listo", "apagado", "error", "suspendido"].includes(e.estado));
  const prepara = datos?.escritorios.some((e) => Object.values(e.abre || {}).includes("espera"));
  reloj = setTimeout(() => actualizar(), document.hidden ? 15000 : paso ? 1000 : prepara ? 2000 : 3000);
}
async function verFotos() {
  if (datos && yo && !document.hidden && ["", "aula", "escritorio"].includes(rutaActual())) {
    for (const [id, f] of fotos) if (!datos.escritorios.some((e) => e.id === id && !["restaurando", "borrando", "desechando"].includes(e.estado))) { URL.revokeObjectURL(f.url); fotos.delete(id); }
    // De un escritorio parado basta una captura; de uno en marcha, la más reciente.
    const faltan = datos.escritorios.filter((e) => app.querySelector(`[data-foto="${e.id}"]`) && (e.estado === "listo" || (QUIETO.includes(e.estado) && fotos.get(e.id)?.estado !== e.estado)));
    const una = async (e) => {
      try {
        const r = await fetch(`/api/escritorios/${e.id}/miniatura`), vieja = fotos.get(e.id);
        if (r.status !== 200) return;
        const foto = await r.blob(), bytes = new Uint8Array(await foto.arrayBuffer());
        if (vieja && vieja.bytes.length === bytes.length && vieja.bytes.every((x, n) => x === bytes[n])) { vieja.estado = e.estado; return; }        // la misma imagen se deja como está
        const url = URL.createObjectURL(foto), i = new Image(); i.src = url; await i.decode();
        fotos.set(e.id, { url, bytes, estado: e.estado });
        for (const d of app.querySelectorAll(`[data-foto="${e.id}"]`)) d.replaceChildren(h("img", { src: url, alt: "" }));
        if (vieja) setTimeout(() => URL.revokeObjectURL(vieja.url), 1000);
      } catch { /* la siguiente vuelta lo reintenta */ }
    };
    for (let i = 0; i < faltan.length; i += 4) await Promise.all(faltan.slice(i, i + 4).map(una));
  }
  setTimeout(verFotos, 3000);
}
conectar({ refrescar: () => actualizar(true), pintar: repintar, caducar: iniciar });
addEventListener("hashchange", () => { tope = PAGINA; porAbrir = null; marcando = false; marcados.clear(); if (!yo) return; vistaActual().al_entrar?.(); if (yo && datos) { pintar(true); scrollTo(0, 0); } });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refrescar(); });
addEventListener("pointerdown", () => { apretado = true; }, true);
for (const x of ["pointerup", "pointercancel", "blur", "dragend"]) addEventListener(x, (ev) => { if (x !== "blur" || ev.target === window) setTimeout(() => { apretado = false; }); }, true);       // después del «click»
for (const x of ["pointerdown", "keydown"]) document.addEventListener(x, (ev) => { if (ev.target.matches?.("main select")) eligiendo = ["Escape", "Tab"].includes(ev.key) ? 0 : Date.now() + 15000; });      // cerrarlo sin cambiar nada no avisa: de ahí el tope
for (const x of ["change", "focusout"]) document.addEventListener(x, (ev) => { if (ev.target.matches?.("main select")) eligiendo = 0; });
document.addEventListener("click", (ev) => { for (const d of document.querySelectorAll("details.menu[open]")) if (!d.contains(ev.target)) d.open = false;
  const m = ev.target.closest?.("details.menu > summary")?.parentElement;        // que un menú largo no quede cortado al pie
  if (m) requestAnimationFrame(() => m.open && m.querySelector(":scope > div")?.scrollIntoView({ block: "nearest" }));
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") for (const d of document.querySelectorAll("details.menu[open]")) { d.open = false; d.querySelector("summary").focus(); }
  if (ev.key === "/" && !ev.target.closest("input,textarea,select,dialog")) { const b = app.querySelector("[data-k=busca]"); if (b) { ev.preventDefault(); b.focus(); } }
});
function ponerTema(x) { document.documentElement.dataset.tema = x; localStorage.setItem("tema", x); }
document.documentElement.dataset.tema = localStorage.getItem("tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
iniciar(); verFotos();
