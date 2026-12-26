import { icono } from "../dibujos.js";
import { ROL, alMenos, api, avisar, boton, cinta, confirmar, cuadro, cuando, datos, dialogo, dialogoFijo, formulario, ganchos, h, intentar, junta, menuDe, nuevaClave, pintar, plazo, ponerPolitica, puerta, refrescar, reiniciar, repetida, salir, vacio, yo, consultar } from "../nucleo.js";
import * as sesion from "./sesion.js";

// Piezas de esta parte
const POR_ROL = [["alumno", "Alumnado"], ["docente", "Docente"], ["gestor", "Gestión"], ["admin", "Administración"]];
const TIPO = { ldap: "LDAP o Active Directory", google: "Google", oidc: "OpenID Connect", saml: "SAML 2.0" };
const chapa = (bien, si, no) => h("span", { class: "chapa " + (bien ? "listo" : "") }, bien ? si : no);
const lineas = (t) => h("div", { class: "lineas" }, t);
const largo = (t) => h("code", { class: "largo" }, t);
const fechaCampo = (s) => { if (!s) return ""; const d = new Date(s * 1000); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const segundos = (v) => v ? new Date(v).getTime() / 1000 : null;
const claveMia = ["clave", "Tu contraseña", { type: "password", autocomplete: "current-password", ayuda: "Para confirmar que eres tú." }];
const varias = () => datos?.categorias?.length > 1, categoria = (id) => datos.categorias.find((c) => c.id === id)?.nombre || id;
const gruposVisibles = () => [...new Set([...datos.docencia.map((g) => yo.categoria + "/" + g), ...(alMenos("gestor") ? datos.personas.filter((p) => p.grupo).map((p) => p.categoria + "/" + p.grupo) : [])])].sort();
const nombreGrupo = (v) => { const i = v.indexOf("/"); return varias() ? `${v.slice(i + 1)} (${categoria(v.slice(0, i))})` : v.slice(i + 1); };
const limpiarRuta = () => history.replaceState(null, "", "/");
const ira = (hash) => { location.hash = hash; if (!yo) reiniciar(); };

// Un diálogo con formulario. «valores» rellena los campos y los que están en «libres» dejan de ser obligatorios.
function ventana(titulo, texto, campos, textoBoton, enviar, { valores = {}, libres = [], antes, despues } = {}) {
  const f = formulario(campos, textoBoton, async (v) => { if (await enviar(v, f) !== false) d.close(); }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  for (const x of f.elements) {
    if (!x.name) continue;
    if (x.type === "checkbox") { if (x.name in valores) x.checked = !!valores[x.name]; } else if (valores[x.name] != null) x.value = valores[x.name];
    if (libres === true || libres.includes(x.name)) x.required = false;
  }
  despues?.(f);
  const d = dialogo(titulo, texto && h("p", { class: "tenue" }, texto), antes, f);
  d.classList.add("ancha"); return d;
}
// Mete los campos que se nombran en un apartado plegable del formulario.
function plegar(f, titulo, nombres, abierto) {
  const piezas = [...new Set(nombres.map((n) => { const x = f.elements[n]; return x?.closest(".dos") || x?.closest("label.casilla") || x?.parentElement; }).filter(Boolean))];
  if (!piezas.length) return null;
  const caja = h("details", { class: "plegable", open: !!abierto }, h("summary", {}, icono("baja"), titulo));
  piezas[0].before(caja); caja.append(...piezas); return caja;
}
export const nota = (a, cerrar) => h("div", { class: `nota aviso ${a.tono === "mal" ? "mal" : a.tono === "ojo" ? "" : "guia"}`, "data-id": "aviso" + a.id }, icono(a.tono === "info" ? "info" : "campana"),
  h("div", {}, h("strong", {}, a.titulo), a.texto && lineas(a.texto), a.enlace && h("a", { href: a.enlace, target: "_blank", rel: "noopener noreferrer" }, "Más información")), cerrar && h("button", { class: "limpio", "aria-label": "No volver a mostrar", title: "No volver a mostrar", onclick: cerrar }, icono("cierra")));

// Página de entrada --------------------------------------------------------------------------------------------------
const FALLOS = {
  caducado: "Ha pasado demasiado tiempo, o la entrada empezó en otra ventana. Inténtalo otra vez.", cancelado: "No se ha completado la entrada.", inactiva: "Tu cuenta está desactivada. Habla con tu docente.",
  proveedor: "La otra web no ha respondido bien. Inténtalo otra vez y, si sigue igual, avisa a administración.", permiso: "Tu cuenta es correcta, pero no tiene permiso para entrar aquí. Avisa a administración.",
  ocupada: "Esa cuenta externa ya está vinculada a otra persona, o ya tienes una de ese proveedor.", mantenimiento: "Pupitre está en mantenimiento. Vuelve a intentarlo más tarde." };
const enlace = (texto, hacer) => h("button", { type: "button", class: "enlace", onclick: hacer }, texto);
const volver = () => enlace("Volver a la entrada", () => { limpiarRuta(); reiniciar(); });

// El enlace de un correo («#reservas», «#servidor») o el de un escritorio se conserva hasta entrar; lo que quede de una sesión anterior, no.
const DE_ESCRITORIO = /^#escritorio\/[\w-]{1,40}$/;
let llegada = ["#reservas", "#servidor"].includes(location.hash) || DE_ESCRITORIO.test(location.hash) ? location.hash : null;
ganchos.salir.push(() => { llegada = null; });
ganchos.entrada.push(async () => {
  const [que, cual] = location.hash.slice(1).split("/"), d = await api("acceso/entrada"), f = document.querySelector(".puerta form"), v = sesion.apuntado();
  if (que && location.hash !== llegada) limpiarRuta();
  f?.before(...[d.mantenimiento && nota({ titulo: "En mantenimiento", texto: d.mantenimiento, tono: "ojo" }), v && h("p", { class: "nota guia", role: "status" }, `${CERRADA[v.por] || CERRADA[""]} Entra otra vez y volverás a donde estabas.`), que === "entrada" && FALLOS[cual] && h("p", { class: "nota mal", role: "alert" }, FALLOS[cual]), ...d.mensajes.map((a) => nota(a))].filter(Boolean));
  if (f && !d.formulario) f.hidden = true;
  return [
    d.recuperar && d.local && enlace("He olvidado mi contraseña", () => ira("recuperar")),
    d.proveedores.length > 0 && d.formulario && h("div", { class: "separa" }, "o"),
    d.proveedores.map((p) => h("a", { class: "boton suave", href: "/api/acceso/ir/" + encodeURIComponent(p.id), onclick: () => { sessionStorage.setItem("proveedor", "1"); if (llegada) sessionStorage.setItem("llegada", llegada); } }, icono("llave"), "Entrar con " + p.nombre)),
    d.registro && enlace("Tengo una clave de registro", () => ira("registro")),
    !d.formulario && enlace("Entrar como administración", (ev) => { f.hidden = false; ev.target.remove(); f.querySelector("input").focus(); }),
    d.raiz && h("a", { class: "tenue centrado", href: "/raiz.crt" }, "Certificado de este portal para tu equipo"),
  ];
});

function pagRecuperar(ficha) {
  if (!ficha) {
    return puerta("Contraseña olvidada", "Escribe tu usuario o tu correo. Si tu cuenta tiene un correo confirmado, te llegará un enlace que vale 30 minutos.", formulario([["cuenta", "Usuario o correo", { autocapitalize: "none", autocomplete: "username" }]], "Enviar enlace", async (d) => {
      await api("acceso/recuperar", "POST", d);
      puerta("Mira tu correo", "Si la cuenta existe y tiene correo, el enlace llegará en un momento. Si no llega, pide una contraseña nueva a tu docente.", h("div", {}, volver()));
    }), h("div", { class: "entrada-mas" }, volver()));
  }
  puerta("Contraseña nueva", null, formulario([["nueva", "Contraseña nueva", nuevaClave()], ["otra", "Repite la contraseña nueva", { type: "password", autocomplete: "new-password" }]], "Guardar", async (d) => {
    repetida(d, "nueva", "otra"); const r = await api("acceso/recuperar/poner", "POST", { ficha, nueva: d.nueva });
    limpiarRuta(); avisar(`Contraseña cambiada. Ya puedes entrar como ${r.usuario}.`); await reiniciar();
  }), h("div", { class: "entrada-mas" }, volver()));
}
function pagRegistro() {
  puerta("Crear tu cuenta", "Escribe la clave de registro que te han dado.", formulario([["clave", "Clave de registro", { autocomplete: "off", autocapitalize: "characters", maxlength: 12, placeholder: "ABCD-2345" }]], "Seguir", async ({ clave }) => {
    const r = await api("acceso/registro/mirar", "POST", { clave }); ponerPolitica(r.politica); const externo = r.externo && location.hash === "#registro/externo";
    const campos = externo ? [["nombre", "Tu nombre", { value: r.externo.nombre, maxlength: 60, autocomplete: "name" }]]
      : [["nombre", "Tu nombre", { maxlength: 60, autocomplete: "name" }], ["usuario", "Usuario", { maxlength: 32, autocapitalize: "none", autocomplete: "username", ayuda: "Letras sin tilde, números, punto o guion." }], ["nueva", "Contraseña", nuevaClave()], ["otra", "Repite la contraseña", { type: "password", autocomplete: "new-password" }]];
    puerta("Crear tu cuenta", `Grupo ${r.grupo} · ${ROL[r.rol]} · ${r.categoria}` + (externo ? `. Entrarás con ${r.externo.correo || "tu cuenta externa"}.` : ""), formulario(campos, "Crear cuenta y entrar", async (d) => {
      if (!externo) repetida(d, "nueva", "otra");
      await api("acceso/registro", "POST", { ...d, clave, externo }); limpiarRuta(); await reiniciar();
    }), h("div", { class: "entrada-mas" }, volver()));
  }), h("div", { class: "entrada-mas" }, volver()));
}
// La sesión que se cierra sola: quién estaba dentro, para volver a su sitio si entra otra vez.
let dentro = null;
ganchos.salir.push(() => { dentro = null; sesion.olvidar(); sesion.parar(); });
ganchos.puerta.push((r) => {
  if (!yo) { if (dentro) sesion.apuntar(dentro); dentro = null; sesion.parar(); return false; }
  if (yo.cambiar || r.pendiente) return false;
  dentro = yo.id; llegada = null; sesion.vigilar(yo.id, reiniciar);
  const a = sesion.destino(yo.id);
  if (a?.startsWith("/consola")) { location.replace(a); return true; }
  // Quien entra por otra web vuelve sin el «#»: se guardó antes de salir.
  const b = sessionStorage.getItem("llegada"); sessionStorage.removeItem("llegada");
  if (a || DE_ESCRITORIO.test(b) && !location.hash) history.replaceState(null, "", a || b);
  return false;
});
const CERRADA = { inactiva: "Tu sesión se ha cerrado porque hacía rato que no tocabas nada.", fin: "Tu sesión ha llegado a su límite de tiempo.", "": "Tu sesión se ha cerrado." };

ganchos.puerta.push(async (r) => {
  const [que, ficha] = location.hash.slice(1).split("/");
  if (que === "recuperar") { pagRecuperar(ficha); return true; }
  if (que === "registro" && !yo) { pagRegistro(); return true; }
  if (que === "correo") { limpiarRuta(); const bien = await api("acceso/correo/confirmar", "POST", { ficha }).then(() => { avisar("Correo confirmado."); return true; }, (e) => avisar(e.message, true)); if (bien && r.pendiente === "correo") { await reiniciar(); return true; } }
  if (que === "vinculada") { limpiarRuta(); avisar("Cuenta vinculada. Ya puedes entrar con ella."); }
  if (que === "entrada" && yo) { limpiarRuta(); avisar(FALLOS[ficha] || "No se ha completado la entrada.", true); }
  if (yo && !yo.cambiar && r.pendiente === "condiciones") {
    const c = await api("acceso/condiciones");
    puerta("Condiciones de uso", "Léelas y acéptalas para seguir.", h("div", {}, h("div", { class: "condiciones", tabindex: "0", role: "region", "aria-label": "Condiciones de uso" }, lineas(c.texto)),
      formulario([["leidas", "He leído las condiciones y las acepto", { type: "checkbox", sinBorrador: true }]], "Aceptar y continuar", async (d) => { if (!d.leidas) throw new Error("Marca la casilla para aceptarlas."); await api("acceso/condiciones", "POST", { version: c.version }); await reiniciar(); })),
    h("div", { class: "entrada-mas" }, enlace("No las acepto: salir", salir)));
    return true;
  }
  if (yo && !yo.cambiar && r.pendiente === "mudanza") { pagAntes(); return true; }
  if (yo && !yo.cambiar && r.pendiente === "correo") { await pagCorreo(); return true; }
  return false;
});

function pagAntes() {
  const contesta = (d, bien) => async () => { if (await intentar(() => api("acceso/mudanza/anterior", "POST", d), bien)) await reiniciar(); };
  puerta("¿Ya tenías cuenta aquí?", `Hola, ${yo.nombre}. Ahora se entra de otra manera. Escribe el usuario y la contraseña que usabas antes en este portal y traeremos tus escritorios. Aquella cuenta dejará de usarse.`, formulario([["usuario", "Usuario de antes", { autocomplete: "off", autocapitalize: "none", maxlength: 64 }], ["clave", "Contraseña de antes", { type: "password", autocomplete: "off" }]], "Traer lo mío", async (d) => {
    const r = await api("acceso/mudanza/anterior", "POST", d); avisar(r.escritorios ? `Hecho: ${r.escritorios === 1 ? "tu escritorio ya está" : `tus ${r.escritorios} escritorios ya están`} aquí.` : "Hecho. Ya está todo en esta cuenta."); await reiniciar();
  }), h("div", { class: "entrada-mas" }, enlace("No tenía cuenta", contesta({ no: true })), enlace("Otro día", contesta({ luego: true })), enlace("Salir", salir)));
}
async function pagCorreo(otra = false) {
  const d = await api("acceso/cuenta"), hay = d.luego * 1000 > Date.now(), sal = h("div", { class: "entrada-mas" }, hay && enlace("Ahora no", async () => { if (await intentar(() => api("acceso/cuenta/correo/luego", "POST"))) await reiniciar(); }), enlace("Salir", salir));
  if (hay) sal.append(h("p", { class: "tenue" }, `Puedes dejarlo para luego hasta el ${cuando(d.luego)}.`));
  if (d.esperando && !otra) {
    const mirar = async () => { if (!document.hidden && caja.isConnected) { const r = await api("yo").catch(() => ({})); if (r.persona && r.pendiente !== "correo") { document.removeEventListener("visibilitychange", mirar); await reiniciar(); return true; } } };
    const caja = h("div", {}, h("button", { class: "principal", onclick: async () => { if (!await mirar()) avisar("Aún no está confirmado. Abre el enlace del mensaje.", true); } }, "Ya lo he abierto"), h("p", { class: "tenue" }, "¿No llega? Mira en el correo no deseado. Si la dirección no es esa, cámbiala. Si aun así no llega, tu docente puede poner tu correo."));
    document.addEventListener("visibilitychange", mirar); sal.prepend(enlace("Cambiar la dirección o enviarlo otra vez", () => pagCorreo(true)));
    return puerta("Mira tu correo", `Hemos enviado un enlace a ${d.esperando}. Ábrelo y podrás seguir.`, caja, sal);
  }
  puerta("Tu correo", `Hola, ${yo.nombre}. En tu centro hace falta para poder recuperar la contraseña sin esperar a nadie.`, formulario([["correo", "Correo", { type: "email", maxlength: 254, autocomplete: "email" }], ...(d.con_clave ? [claveMia] : [])], "Enviarme el enlace", async (v) => {
    const r = await api("acceso/cuenta/correo", "POST", v); if (!r.fallo) return pagCorreo();
    avisar("Ahora no se puede enviar correo. Entras igual y te lo pediremos otro día."); await reiniciar();
  }), sal);
}
// Avisos -------------------------------------------------------------------------------------------------------------
ganchos.encima.push(() => {
  const m = datos.mantenimiento, cerrar = (a) => () => intentar(() => api(`acceso/avisos/${a.id}/visto`, "POST"));
  return [m && (m.global || m.categorias.length > 0) && h("div", { class: "nota aviso" }, icono("campana"), h("div", {}, h("strong", {}, "Modo mantenimiento activado"), h("div", {}, m.global ? "Solo entra administración y no se inician escritorios." : `Solo entra administración en: ${m.categorias.map(categoria).join(", ")}.`)), h("a", { href: "#acceso" }, "Cambiar")),
    ...(datos.avisos || []).map((a) => nota(a, cerrar(a)))].filter(Boolean);
});
// Listas que no vienen en el estado: se piden al entrar en la vista y tras cada cambio
const listas = {};
function pide(clave, ruta) {
  if (!(clave in listas)) { listas[clave] = null; api(ruta).then((d) => { listas[clave] = d; pintar(true); }).catch((e) => { avisar(e.message, true); }); }
  return listas[clave];
}
const olvida = (...c) => { for (const k of c) delete listas[k]; pintar(true); };
const cargando = () => h("p", { class: "cargando" }, "Cargando…");

const nombreDestino = (x) => x.con === "todos" ? "Todo el mundo" : x.con === "rol" ? { alumno: "Todo el alumnado", docente: "Todo el profesorado", gestor: "Toda la gestión", admin: "Administración" }[x.valor] : x.con === "categoria" ? categoria(x.valor) : nombreGrupo(x.valor);
function editarAviso(a) {
  const entrada = a?.donde === "entrada", marcas = [];
  const casilla = (con, valor) => { const i = h("input", { type: "checkbox", checked: a?.destinos?.some((x) => x.con === con && x.valor === valor) }); marcas.push([i, con, valor]); return h("label", { class: "casilla" }, i, nombreDestino({ con, valor })); };
  const destinos = h("fieldset", { class: "destinos" }, h("legend", {}, "Para quién"), yo.rol === "admin" && [casilla("todos", ""), ["alumno", "docente", "gestor"].map((r) => casilla("rol", r))],
    alMenos("gestor") && datos.categorias.map((c) => casilla("categoria", c.id)), gruposVisibles().map((g) => casilla("grupo", g)));
  if (!marcas.length) return avisar("Aún no tienes grupos a los que avisar.", true);
  ventana(a ? "Cambiar aviso" : "Nuevo aviso", null, [
    ...(yo.rol === "admin" ? [["donde", "Dónde se ve", { opciones: [["portal", "Dentro del portal"], ["entrada", "En la página de entrada, para cualquiera"]], value: entrada ? "entrada" : "portal" }]] : []),
    ["titulo", "Título", { maxlength: 80 }], ["texto", "Texto", { filas: 3 }], ["tono", "Tipo", { opciones: [["info", "Información"], ["ojo", "Atención"], ["mal", "Urgente"]] }], ["enlace", "Enlace (opcional)", { type: "url", placeholder: "https://" }],
    [["desde", "Desde (opcional)", { type: "datetime-local" }], ["hasta", "Hasta (opcional)", { type: "datetime-local" }]]], a ? "Guardar" : "Publicar", async (d) => {
    const cuerpo = { ...d, donde: d.donde || "portal", desde: segundos(d.desde), hasta: segundos(d.hasta), destinos: marcas.filter(([i]) => i.checked).map(([, con, valor]) => ({ con, valor })) };
    await api("acceso/avisos" + (a ? "/" + a.id : ""), "POST", cuerpo); olvida("avisos"); refrescar();
  }, { valores: a && { ...a, desde: fechaCampo(a.desde), hasta: fechaCampo(a.hasta) }, libres: ["texto", "enlace", "desde", "hasta"], despues: (f) => {
    f.elements.titulo.closest("div").before(destinos);
    const donde = f.elements.donde, ver = () => { destinos.hidden = donde?.value === "entrada"; }; donde?.addEventListener("change", ver); ver();
  } });
}
function verAvisos() {
  const l = pide("avisos", "acceso/avisos"), ya = Date.now() / 1000;
  const estado = (a) => a.hasta && a.hasta <= ya ? h("span", { class: "chapa" }, "Acabado") : a.desde && a.desde > ya ? h("span", { class: "chapa paso" }, "Programado") : h("span", { class: "chapa listo" }, "Se ve ahora");
  return [cinta("Avisos", "Mensajes que aparecen al entrar o dentro del portal"), h("div", { class: "util" }, h("p", { class: "tenue" }, "Cada persona puede cerrar los suyos."), h("span", { class: "hueco" }), boton("mas", "Nuevo aviso", null, () => editarAviso())),
    !l ? cargando() : !l.length ? vacio("Aún no hay avisos", "Escribe uno para tu grupo: lo verán la próxima vez que miren el portal.") : cuadro(["Aviso", "Para", "Fechas", "Estado", ""], l.map((a) => [
      [h("strong", {}, a.titulo), a.autor_nombre && h("div", { class: "tenue" }, a.autor_nombre)], a.donde === "entrada" ? "Página de entrada" : a.destinos.map(nombreDestino).join(", "),
      h("span", { class: "tenue" }, [a.desde && "Desde " + cuando(a.desde), a.hasta && "Hasta " + cuando(a.hasta)].filter(Boolean).join(" · ") || "Siempre"), estado(a),
      h("div", { class: "fila" }, h("button", { class: "suave", onclick: () => editarAviso(a) }, "Cambiar"), h("button", { class: "peligro", onclick: () => confirmar(`Eliminar «${a.titulo}»`, "Dejará de verse para todo el mundo.", "Eliminar", async () => { await intentar(() => api("acceso/avisos/" + a.id, "DELETE")); olvida("avisos"); }) }, "Eliminar"))]))];
}

// Claves de registro -------------------------------------------------------------------------------------------------
const conGuion = (c) => c.slice(0, 4) + "-" + c.slice(4);
function enseñaClave(c) {
  const d = dialogo("Clave de registro", h("p", {}, "Para crear la cuenta: entra en ", h("strong", {}, location.host), " y pulsa «Tengo una clave de registro»."), h("p", { class: "clave-grande" }, conGuion(c.clave)),
    h("p", { class: "tenue" }, `Grupo ${c.grupo} · ${ROL[c.rol]} · quedan ${c.maximo - c.usos} usos · vale hasta el ${cuando(c.caduca)}`), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => window.print() }, "Imprimir"), h("button", { onclick: () => d.close() }, "Cerrar")));
}
function nuevaInscripcion() {
  const gs = gruposVisibles(), libre = alMenos("gestor");
  if (!libre && !gs.length) return avisar("Aún no tienes grupos. Prepara una clase o pide que te asignen uno.", true);
  ventana("Nueva clave de registro", "Quien la tenga podrá crearse una cuenta en este grupo.", [
    libre ? ["grupo", "Grupo", { maxlength: 30, list: "grupos-hay" }] : ["grupo", "Grupo", { opciones: gs.map((g) => [g.slice(g.indexOf("/") + 1), nombreGrupo(g)]) }],
    ...(yo.rol === "admin" && varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]), value: yo.categoria }]] : []),
    ...(libre ? [["rol", "Tipo de cuenta", { opciones: [["alumno", "Alumnado"], ["docente", "Docente de ese grupo"]] }]] : []),
    [["dias", "Vale durante (días)", { type: "number", min: 1, max: 365, value: 7 }], ["maximo", "Número máximo de cuentas", { type: "number", min: 1, max: 1000, value: 30 }]]], "Crear clave", async (d) => {
    const r = await api("acceso/inscripciones", "POST", { rol: "alumno", ...d, dias: +d.dias, maximo: +d.maximo }); olvida("inscripciones");
    setTimeout(() => enseñaClave({ rol: "alumno", ...d, clave: r.clave, usos: 0, caduca: Date.now() / 1000 + d.dias * 86400 }), 50);
  }, { despues: (f) => { if (libre) f.append(h("datalist", { id: "grupos-hay" }, [...new Set(gs.map((g) => g.slice(g.indexOf("/") + 1)))].map((g) => h("option", { value: g })))); } });
}
function verInscripciones() {
  const l = pide("inscripciones", "acceso/inscripciones");
  return [cinta("Claves de registro", "Para que cada persona se cree su cuenta"), h("div", { class: "util" }, h("p", { class: "tenue" }, "Anúlalas cuando se haya apuntado todo el grupo."), h("span", { class: "hueco" }), boton("mas", "Nueva clave", null, nuevaInscripcion)),
    !l ? cargando() : !l.length ? vacio("No hay claves de registro", "Crea una y escríbela en la pizarra: cada persona elige su usuario y su contraseña.") : cuadro(["Clave", "Grupo", "Tipo", "Usos", "Vale hasta", ""], l.map((c) => [
      h("code", {}, conGuion(c.clave)), varias() ? `${c.grupo} (${categoria(c.categoria)})` : c.grupo, ROL[c.rol], `${c.usos} de ${c.maximo}`, c.vale ? cuando(c.caduca) : h("span", { class: "chapa" }, "Ya no vale"),
      h("div", { class: "fila" }, c.vale && h("button", { class: "suave", onclick: () => enseñaClave(c) }, "Mostrar"), h("button", { class: "peligro", onclick: () => confirmar("Anular la clave", "Nadie más podrá usarla. Las cuentas ya creadas se quedan.", "Anular", async () => { await intentar(() => api("acceso/inscripciones/" + c.id, "DELETE")); olvida("inscripciones"); }) }, "Anular"))]))];
}

// API ----------------------------------------------------------------------------------------------------------------
const PERMISO = { lectura: ["Solo mirar", "Ve escritorios, pantallas y tareas. No cambia nada."], asistente: ["Asistente", "Crea, enciende y para lo tuyo. Lo de tu alumnado lo mira y lo enciende. No borra."], todo: ["Todo", "Lo mismo que tu cuenta, también borrar."] };
const nuevaApi = () => ventana("Nueva clave de API", "Deja que un programa tuyo use el portal en tu nombre. No se la pases a nadie.", [["nombre", "Para qué es", { maxlength: 40, placeholder: "Por ejemplo, encender el aula a las 8" }],
  ["permiso", "Qué puede hacer", { opciones: Object.entries(PERMISO).map(([v, [t]]) => [v, t]), value: "asistente", ayuda: Object.values(PERMISO).map(([t, que]) => `${t}: ${que[0].toLowerCase()}${que.slice(1)}`).join(" ") }], ["dias", "Caduca en", { opciones: [["7", "7 días"], ["30", "30 días"], ["90", "90 días"], ["365", "Un año"]], value: "30" }], claveMia], "Crear clave", async (d) => {
  const r = await api("acceso/claves", "POST", { ...d, dias: +d.dias }); olvida("claves");
  setTimeout(() => { dialogoFijo("Ya la he guardado", "Clave de API", h("p", {}, "Guárdala ahora: no se vuelve a mostrar."), h("p", {}, largo(r.clave)), h("div", { class: "fila pie" })); }, 50);
}, { libres: ["clave"] });
function verApi() {
  const l = pide("claves", "acceso/claves"), rutas = pide("rutas", "acceso/rutas");
  return [cinta("API", "Maneja el portal desde tus programas"), h("div", { class: "util" }, h("p", { class: "tenue" }, "Se anulan solas si cambias tu contraseña."), h("span", { class: "hueco" }), boton("mas", "Nueva clave", null, nuevaApi)),
    !l ? cargando() : l.length ? cuadro(["Nombre", "Acaba en", "Puede", "Último uso", "Caduca", ""], l.map((k) => [h("strong", {}, k.nombre), h("code", {}, "…" + k.final), h("span", { class: "chapa", title: PERMISO[k.permiso][1] }, PERMISO[k.permiso][0]), h("span", { class: "tenue" }, cuando(k.usada)), k.caduca < Date.now() / 1000 ? h("span", { class: "chapa" }, "Caducada") : cuando(k.caduca),
      h("button", { class: "peligro", onclick: () => confirmar(`Anular «${k.nombre}»`, "Los programas que la usen dejarán de funcionar.", "Anular", async () => { await intentar(() => api("acceso/claves/" + k.id, "DELETE")); olvida("claves"); }) }, "Anular")])) : vacio("No tienes claves", "Crea una para encender una clase a una hora, sacar listados o lo que se te ocurra."),
    junta("api"),
    h("section", { class: "grupo c0" }, h("div", { class: "titular" }, h("h2", {}, "Cómo se usa")), h("div", { class: "caja" }, h("p", {}, "Envía la clave en la cabecera ", h("code", {}, "Authorization"), ". Los datos van y vuelven en JSON. Si algo falla, la respuesta trae ", h("code", {}, "error"), " con el motivo."),
      h("pre", { tabindex: "0" }, `curl -H "Authorization: Bearer $CLAVE" ${location.origin}/api/estado\n\ncurl -H "Authorization: Bearer $CLAVE" -H "Content-Type: application/json" \\\n  -d '{"grupo": "SMX 1A", "accion": "encender"}' ${location.origin}/api/grupo`))),
    h("section", { class: "grupo c3" }, h("div", { class: "titular" }, h("h2", {}, "Todo lo que puedes pedir"), h("span", { class: "hueco" }), h("a", { class: "boton suave", href: "/api/acceso/openapi.json", download: "pupitre-openapi.json" }, "Descargar en OpenAPI")), rutas ? cuadro(["", "Ruta", "Qué hace"], rutas.map((r) => [h("span", { class: "metodo " + r.metodo.toLowerCase() }, r.metodo), h("code", {}, r.ruta), h("div", { class: "explica" }, r.que)])) : cargando())];
}

// Mi cuenta ----------------------------------------------------------------------------------------------------------
ganchos.cuenta.push(() => {
  const caja = h("div", { class: "mi-acceso" }, cargando()), ver = async () => {
    const d = await api("acceso/cuenta").catch((e) => ({ error: e.message })); if (d.error) return caja.replaceChildren(h("p", { class: "nota mal" }, d.error));
    const conClave = d.con_clave ? [claveMia] : [], hecho = (t) => { avisar(t); ver(); };
    const correo = () => ventana("Tu correo", "Sirve para recuperar la contraseña. Te llegará un enlace para confirmarlo.", [["correo", "Correo", { type: "email", maxlength: 254, autocomplete: "email" }], ...conClave], "Guardar", async (v) => { const r = await api("acceso/cuenta/correo", "POST", v); hecho(r.enviado ? "Abre el enlace que te hemos enviado para confirmarlo." : "Correo quitado."); }, { valores: { correo: d.correo }, libres: ["correo"] });
    const vincular = (p) => ventana(`Vincular ${p.nombre}`, "Después podrás entrar aquí con esa cuenta.", [...(p.tipo === "ldap" ? [["usuario", `Usuario de ${p.nombre}`, { autocapitalize: "none", autocomplete: "off" }], ["clave_externa", `Contraseña de ${p.nombre}`, { type: "password", autocomplete: "off" }]] : []), ...conClave], "Vincular", async (v) => {
      const r = await api("acceso/vincular/" + p.id, "POST", v); if (r.ir) { location.href = r.ir; return false; } hecho("Cuenta vinculada."); });
    caja.replaceChildren(
      h("div", { class: "entre" }, h("div", {}, h("strong", {}, "Correo"), h("div", { class: "tenue" }, d.correo || "Sin poner")), (d.puede_correo || d.correo) && h("button", { class: "suave", onclick: correo }, d.correo ? "Cambiar" : "Añadir")),
      ...d.vinculadas.map((v) => h("div", { class: "entre" }, h("div", {}, h("strong", {}, v.nombre), h("div", { class: "tenue" }, v.activo ? "Vinculada" : "Desactivada por administración")), h("button", { class: "suave", onclick: () => confirmar(`Quitar ${v.nombre}`, "Dejarás de poder entrar con esa cuenta.", "Quitar", () => api("acceso/vincular/" + v.proveedor, "DELETE").then(() => hecho("Cuenta quitada."), (e) => avisar(e.message, true))) }, "Quitar"))),
      ...d.vinculables.map((p) => h("div", { class: "entre" }, h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, "Sin vincular")), h("button", { class: "suave", onclick: () => vincular(p) }, "Vincular"))),
      h("div", { class: "entre" }, h("div", {}, h("strong", {}, "Cambiar de cuenta"), h("div", { class: "tenue" }, "Lleva tus escritorios a otra cuenta, o trae los de otra.")), h("div", { class: "fila" }, h("button", { class: "suave", onclick: () => llevar(conClave) }, "Llevar"), h("button", { class: "suave", onclick: traer }, "Traer"))));
  };
  ver(); return caja;
});
const llevar = (conClave) => ventana("Llevar lo mío a otra cuenta", "Se crea un código que vale una hora y una sola vez. Quien lo tenga puede quedarse con tus escritorios y plantillas. Tus claves SSH y tu entrada desde Moodle se quedan en esta cuenta.", conClave, "Crear código", async (v) => {
  const r = await api("acceso/mudanza/salida", "POST", v);
  setTimeout(() => { dialogoFijo("Ya lo he copiado", "Código para la otra cuenta", h("p", {}, largo(r.codigo)), h("p", { class: "tenue" }, "Cópialo y apaga tus escritorios. Después entra con la otra cuenta y pulsa «Traer» en «Mi cuenta»."), h("div", { class: "fila pie" })); }, 50);
});
const traer = () => ventana("Traer lo de otra cuenta", "Escribe el código que has creado desde la otra cuenta.", [["codigo", "Código", { secreto: true, autocomplete: "off", autocapitalize: "none", maxlength: 60 }]], "Seguir", async ({ codigo }) => {
  const r = await api("acceso/mudanza/mirar", "POST", { codigo }), n = r.escritorios.length + r.plantillas.length;
  setTimeout(() => confirmar("Traer a esta cuenta", (n ? `De ${r.nombre} (${r.usuario}) pasará a ser tuyo: ${[...r.escritorios, ...r.plantillas.map((p) => `plantilla ${p}`)].join(", ")}.` : `La cuenta de ${r.nombre} no tiene escritorios ni plantillas. Se pasará lo demás, si lo hay.`) + " Sus claves SSH y su entrada desde Moodle no pasan.", "Traer", () => intentar(() => api("acceso/mudanza/entrada", "POST", { codigo }), "Hecho. Ya está en tu cuenta.")), 50);
});
ganchos.persona.push((p) => [["Correo y cuentas externas", async () => {
  const d = await api("acceso/personas/" + p.id).catch((e) => avisar(e.message, true)); if (!d) return;
  ventana(p.nombre, d.con_clave ? null : "Entra con una cuenta externa. Si le generas una contraseña nueva, podrá usar las dos.", [["correo", "Correo", { type: "email", maxlength: 254, ayuda: "Lo que escribas aquí se da por bueno, sin confirmar." }]], "Guardar", async (v) => { await api("acceso/personas/" + p.id, "POST", v); avisar("Correo guardado."); },
    { valores: d, libres: ["correo"], antes: d.vinculadas.length > 0 && cuadro(["Cuenta externa", "Último uso", ""], d.vinculadas.map((v) => [[h("strong", {}, v.nombre), h("div", { class: "tenue corta", title: v.externo }, v.externo)], cuando(v.visto), h("button", { class: "peligro", onclick: (ev) => { const f = ev.currentTarget.closest("tr"); intentar(() => api(`acceso/personas/${p.id}/${v.proveedor}`, "DELETE"), "Cuenta externa quitada.").then((x) => x && f.remove()); } }, "Quitar")])) });
}]]);

// Configuración de administración ------------------------------------------------------------------------------------
const guardarAjuste = async (que, v) => { await api("acceso/ajustes/" + que, "POST", v); olvida("ajustes"); refrescar(); };
const CIFRADO = (l) => ({ opciones: l });
const CA = ["ca", "Certificado de la autoridad (opcional)", { filas: 3, placeholder: "-----BEGIN CERTIFICATE-----" }];
const secreto = (hay, etiqueta) => ["secreto", etiqueta, { type: "password", autocomplete: "new-password", placeholder: hay ? "Guardada. Escribe para cambiarla" : "", required: false }];

function reglas(actual) {
  const cuerpo = h("div", {}), fila = (r = {}) => { const x = h("div", { class: "regla" }, h("input", { "aria-label": "Grupo o valor en el directorio", placeholder: "Grupo del proveedor", value: r.valor || "" }), h("select", { "aria-label": "Tipo de cuenta" }, [["", "Sin cambiar el tipo"], ...POR_ROL].map(([v, t]) => h("option", { value: v, selected: v === (r.rol || "") }, t))),
    h("input", { "aria-label": "Grupo en Pupitre", placeholder: "Grupo aquí (opcional)", maxlength: 30, value: r.grupo || "" }), h("button", { type: "button", class: "limpio", "aria-label": "Quitar la regla", "data-quita": true, title: "Quitar", onclick: () => x.remove() }, icono("cierra"))); cuerpo.append(x); };
  (actual || []).forEach(fila);
  return { nodo: h("fieldset", {}, h("legend", {}, "Según su grupo en el proveedor"), h("p", { class: "tenue" }, "Si coinciden varias, gana el tipo de cuenta con más permisos."), cuerpo, boton("mas", "Añadir regla", "suave", () => fila(), { type: "button", "data-mas": ".regla" })),
    leer: () => [...cuerpo.children].map((x) => { const [v, r, g] = x.querySelectorAll("input,select"); return { valor: v.value.trim(), rol: r.value, grupo: g.value.trim() }; }).filter((x) => x.valor) };
}
function editarProveedor(tipo, p) {
  const a = p?.ajustes || {}, r = reglas(a.reglas), quien = { ldap: "Centro", google: "Google", oidc: "la cuenta del centro", saml: "la cuenta del centro" }[tipo], directo = tipo !== "ldap";
  const propios = {
    ldap: [[["servidor", "Servidor", { placeholder: "ldap.micentro.cat" }], ["puerto", "Puerto", { type: "number", min: 1, max: 65535, placeholder: "636" }]], ["cifrado", "Conexión", CIFRADO([["ldaps", "Cifrada (LDAPS)"], ["starttls", "Cifrada (StartTLS)"], ["no", "Sin cifrar: las contraseñas viajan a la vista"]])],
      ["cuenta", "Cuenta de servicio", { placeholder: "cn=portal,dc=micentro,dc=cat", ayuda: "Con ella se busca a cada persona. Basta con permiso de lectura." }], secreto(p?.hay_secreto, "Contraseña de la cuenta de servicio"), ["base", "Dónde buscar", { placeholder: "ou=personas,dc=micentro,dc=cat" }],
      ["filtro", "Filtro", { ayuda: "{usuario} es lo que escribe la persona. En Active Directory: (&(objectClass=user)(sAMAccountName={usuario}))" }],
      [["atributo_id", "Identificador fijo", { ayuda: "En Active Directory: objectGUID" }], ["atributo_usuario", "Usuario", { ayuda: "En Active Directory: sAMAccountName" }]], [["atributo_nombre", "Nombre", {}], ["atributo_correo", "Correo", {}]], ["atributo_grupos", "Grupos", {}],
      [["base_grupos", "Buscar también grupos en", { placeholder: "ou=grupos,dc=micentro,dc=cat" }], ["filtro_grupos", "Filtro de grupos", { placeholder: "(member={dn})" }]], CA, ["comprobar", "Comprobar el certificado del servidor", { type: "checkbox", checked: true }]],
    google: [["cliente", "ID de cliente", { ayuda: "Se crea en la consola de Google Cloud, en «Credenciales»." }], secreto(p?.hay_secreto, "Secreto de cliente")],
    oidc: [["emisor", "Dirección del emisor", { type: "url", placeholder: "https://acceso.micentro.cat/realms/centro" }], ["cliente", "ID de cliente", {}], secreto(p?.hay_secreto, "Secreto de cliente"), [["ambitos", "Permisos que se piden", { placeholder: "openid email profile" }], ["campo_grupos", "Campo con los grupos", { placeholder: "groups" }]], CA, ["correo_fiable", "Dar por bueno el correo aunque el proveedor no diga que está comprobado", { type: "checkbox" }]],
    saml: [["metadatos_url", "Dirección de los metadatos del proveedor", { type: "url", placeholder: "https://" }], ["metadatos_xml", a.idp ? `O pega otros metadatos (ahora: ${a.idp.entityId})` : "O pega aquí los metadatos", { filas: 4 }], [["atributo_id", "Identificador fijo", { placeholder: "El nombre que da el proveedor" }], ["atributo_usuario", "Usuario", { placeholder: "uid" }]], [["atributo_nombre", "Nombre", { placeholder: "displayName" }], ["atributo_correo", "Correo", { placeholder: "mail" }]], ["atributo_grupos", "Grupos", {}], CA, ["firmar", "Firmar las peticiones del portal", { type: "checkbox" }], ["salir", "Al salir del portal, cerrar también la sesión de esa web", { type: "checkbox", checked: true, ayuda: "Conviene en ordenadores compartidos: si no, la siguiente persona podría entrar sin contraseña. Solo si esa web lo admite." }]],
  }[tipo];
  const comunes = [["alta", "Crear la cuenta la primera vez que alguien entra", { type: "checkbox", checked: true }], ["mudanza", "Preguntar a las cuentas nuevas si ya tenían otra aquí", { type: "checkbox", ayuda: "Al cambiar de forma de entrar: con el usuario y la contraseña de antes se traen sus escritorios." }], ["recalcular", "Poner al día su tipo de cuenta y su grupo cada vez que entra", { type: "checkbox" }],
    [["rol", "Tipo de cuenta por defecto", { opciones: [...(tipo === "google" ? [] : [["", "Ninguno: solo quien cumple una regla"]]), ...POR_ROL.slice(0, 3)] }], ["grupo", "Grupo por defecto", { maxlength: 30 }]],
    ["rol_maximo", "Tipo de cuenta máximo", { opciones: POR_ROL, ayuda: "Aunque una regla se equivoque, nadie recibe más que esto al entrar así. Las cuentas de más nivel se dan a mano, en Personas." }], ...(varias() ? [["categoria", "Categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]) }]] : []),
    ["dominios", "Solo correos de estos dominios", { placeholder: "micentro.cat" }], [["grupo_atributo", "Sacar el grupo del atributo", {}], ["grupo_patron", "Quedarse con (expresión regular)", { placeholder: "^(\\S+)" }]], [["categoria_atributo", "Sacar la categoría del atributo", {}], ["categoria_patron", "Quedarse con (expresión regular)", {}]]];
  const base = { ldap: { cifrado: "ldaps", filtro: "(&(objectClass=person)(uid={usuario}))", atributo_id: "entryUUID", atributo_usuario: "uid", atributo_nombre: "cn", atributo_correo: "mail", atributo_grupos: "memberOf", comprobar: true }, google: {}, oidc: { ambitos: "openid email profile", campo_grupos: "groups" }, saml: {} }[tipo];
  ventana(p ? p.nombre : TIPO[tipo], directo && !conf().direccion ? "Pon antes la dirección del portal en «Dirección y cifrado»: el proveedor la necesita." : null, [["nombre", directo ? "Nombre: se verá «Entrar con…»" : "Nombre", { maxlength: 40 }], ...propios, ...comunes, ["activo", "Activa", { type: "checkbox", checked: true }]], "Guardar", async (v) => {
    const { nombre, activo, secreto: s, ...aj } = v; if (aj.puerto) aj.puerto = +aj.puerto; else delete aj.puerto;
    await api("acceso/proveedores" + (p ? "/" + p.id : ""), "POST", { tipo, nombre, activo, secreto: s || null, ajustes: { ...aj, reglas: r.leer() } }); avisar(p ? "Cambios guardados." : "Forma de entrar añadida."); olvida("ajustes");
  }, { valores: { nombre: quien, rol_maximo: p ? "admin" : "docente", ...base, ...a, dominios: a.dominios?.join(", "), ...(p ? { nombre: p.nombre, activo: p.activo } : {}) }, libres: ["puerto", "cuenta", "base_grupos", "filtro_grupos", "ca", "metadatos_url", "metadatos_xml", "ambitos", "campo_grupos", "atributo_grupos", "grupo", "dominios", "grupo_atributo", "grupo_patron", "categoria_atributo", "categoria_patron", ...(tipo === "saml" ? ["atributo_id", "atributo_usuario", "atributo_nombre", "atributo_correo"] : [])],
    antes: p && directo && h("dl", { class: "copiar" }, h("dt", {}, tipo === "saml" ? "Dirección de respuesta (ACS)" : "Dirección de vuelta autorizada"), h("dd", {}, largo(p.vuelta || "Falta la dirección del portal")), p.entidad && [h("dt", {}, "Metadatos del portal"), h("dd", {}, largo(p.entidad))]),
    despues: (f) => {
      plegar(f, directo ? "Atributos y grupos" : "Atributos y grupos del directorio", ["filtro", "atributo_id", "atributo_usuario", "atributo_nombre", "atributo_grupos", "base_grupos", "ambitos"]);
      plegar(f, "Certificado y opciones", ["ca", "comprobar", "firmar", "salir", "correo_fiable"], a.comprobar === false);
      const q = plegar(f, "Quién entra y con qué cuenta", ["alta", "mudanza", "recalcular", "rol", "rol_maximo", "categoria", "dominios"], true); if (tipo !== "google") q.append(r.nodo);
      q.after(plegar(f, "Sacar el grupo o la categoría de un atributo", ["grupo_atributo", "categoria_atributo"], a.grupo_atributo || a.categoria_atributo));
    } });
}
const elegirProveedor = () => { const d = dialogo("Añadir una forma de entrar", h("div", { class: "elige-forma" }, [["ldap", "Usuario y contraseña del directorio del centro. Usa el mismo formulario de entrada."], ["google", "Cuentas de Google, solo las de los dominios que digas."], ["oidc", "Keycloak, Microsoft Entra, Authentik y otros."], ["saml", "Portales educativos y proveedores que usan SAML."]].map(([t, x]) => h("button", { class: "suave", onclick: () => { d.close(); editarProveedor(t); } }, h("strong", {}, TIPO[t]), h("span", { class: "tenue" }, x)))),
  h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"))); };
function probar(p) {
  if (p.tipo !== "ldap") return api(`acceso/proveedores/${p.id}/probar`, "POST").then((r) => avisar(r.bien), (e) => avisar(e.message, true));
  const sale = h("div", {}), fila = (k, v) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v || "–"));
  ventana(`Probar ${p.nombre}`, "Busca a una persona y mira qué cuenta le tocaría. No crea nada ni pide su contraseña.", [["usuario", "Usuario del directorio", { autocomplete: "off", autocapitalize: "none" }]], "Buscar", async (v) => {
    const r = await api(`acceso/proveedores/${p.id}/probar`, "POST", v);
    sale.replaceChildren(r.mal ? h("p", { class: "nota" }, r.mal) : h("dl", {}, fila("Nombre", r.identidad.nombre), fila("Correo", r.identidad.correo), fila("Identificador", r.identidad.externo), fila("Grupos", r.identidad.grupos.join(" · ")), fila("Le tocaría", r.toca ? `${ROL[r.toca.rol]} · ${r.toca.grupo || "sin grupo"}${varias() ? " · " + categoria(r.toca.categoria) : ""}` : "No podría entrar: no cumple ninguna regla")));
    return false;
  }, { despues: (f) => f.querySelector(".pie").before(sale) });
}
const ESTADO_M = { pedida: ["Sin usar", "paso"], hecha: ["Hecho", "listo"], anulada: ["Anulado", ""], caducada: ["Caducado", ""] };
async function verMudanzas() {
  const r = await consultar(() => api("acceso/mudanzas")); if (!r) return;
  const d = dialogo("Paso de una cuenta a otra", r.esperan.length > 0 && h("p", { class: "nota" }, `${r.esperan.length === 1 ? "Falta por decir si tenía otra cuenta" : "Faltan por decir si tenían otra cuenta"}: ${r.esperan.slice(0, 20).map((p) => p.nombre).join(", ")}${r.esperan.length > 20 ? ` y ${r.esperan.length - 20} más` : ""}.`),
    r.mudanzas.length ? cuadro(["De", "A", "Cuándo", "Estado", ""], r.mudanzas.map((m) => [h("strong", {}, m.de), m.a || "–", h("span", { class: "tenue" }, cuando(m.hecha || m.creado)), h("span", { class: "chapa " + ESTADO_M[m.estado][1], title: m.cuantos ? `${m.cuantos.escritorios} escritorios y ${m.cuantos.plantillas} plantillas` : null }, ESTADO_M[m.estado][0]),
      m.estado === "pedida" && h("button", { class: "peligro", onclick: async () => { if (await intentar(() => api("acceso/mudanzas/" + m.id, "DELETE"), "Código anulado.")) { d.close(); verMudanzas(); } } }, "Anular")])) : h("p", { class: "tenue" }, "Nadie ha pasado nada todavía."),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar")));
  d.classList.add("ancho");
}
const conf = () => listas.ajustes || {};
const minutos = (n) => n % 60 ? `${n} minutos` : plazo(n / 60), conEste = (l, x) => l.includes(x) ? l : [...l, x].sort((a, b) => a - b);
function verAcceso() {
  const c = pide("ajustes", "acceso/ajustes"), titulo = [cinta("Acceso", "Quién entra en el portal y cómo")];
  if (!c) return [...titulo, cargando()];
  const caja = (t, estado, texto, ...mandos) => h("article", { class: "caja ajuste" }, h("div", { class: "entre" }, h("h3", {}, t), estado), h("div", { class: "tenue" }, texto), h("div", { class: "fila" }, mandos)), m = c.mantenimiento, t = c.https;
  const local = () => c.local ? confirmar("Dejar solo las cuentas externas", "El alumnado y el profesorado con contraseña del portal no podrán entrar con ella. Administración sí, siempre.", "Desactivar", () => intentar(() => guardarAjuste("local", { activo: false }))) : intentar(() => guardarAjuste("local", { activo: true }));
  return [...titulo,
    h("div", { class: "titular" }, h("h2", {}, "Formas de entrar"), h("span", { class: "hueco" }), boton("mas", "Añadir", null, elegirProveedor)),
    cuadro(["Nombre", "Tipo", "Cuentas", "Estado", ""], [["Contraseña del portal", "Cuentas creadas aquí", "–", chapa(c.local, "Activa", "Solo administración"), h("button", { class: "suave", onclick: local }, c.local ? "Desactivar" : "Activar")],
      ...c.proveedores.map((p) => [h("strong", {}, p.nombre), TIPO[p.tipo], String(p.personas), chapa(p.activo, "Activa", "Desactivada"), h("div", { class: "fila" }, h("button", { class: "suave", onclick: () => editarProveedor(p.tipo, p) }, "Configurar"), menuDe("prov" + p.id, [["Probar", () => probar(p)],
        ["Eliminar", () => confirmar(`Eliminar «${p.nombre}»`, p.personas ? `${p.personas === 1 ? "1 cuenta la usa" : `${p.personas} cuentas la usan`} para entrar. Quien no tenga contraseña del portal se quedará fuera hasta que le pongas una.` : "Nadie la usa todavía.", "Eliminar", () => intentar(async () => { await api("acceso/proveedores/" + p.id, "DELETE"); olvida("ajustes"); })), 1]]))])]),
    h("div", { class: "ajustes" },
      caja("Dirección y cifrado", chapa(c.cifrada, "Cifrado", "Sin cifrar"), [h("p", {}, c.direccion ? ["El portal está en ", h("strong", {}, c.direccion)] : "Falta la dirección. Hace falta para los enlaces de los correos y para entrar con otras webs."),
        t ? h("p", {}, `Certificado ${t.propia ? "de una autoridad propia" : "instalado en el servidor"}, válido hasta el ${cuando(t.caduca)}.`) : h("p", {}, c.cifrada ? "El cifrado lo pone un intermediario delante del portal." : "Las contraseñas viajan a la vista por la red. El cifrado se activa en el servidor; el LEEME explica cómo."),
        t?.raiz && h("details", { class: "plegable" }, h("summary", {}, icono("baja"), "Huella de la autoridad"), largo(t.raiz))],
      h("button", { class: "suave", onclick: () => ventana("Dirección del portal", "Tal como la escriben en el navegador.", [["direccion", "Dirección", { type: "url", placeholder: "https://pupitre.micentro.cat" }]], "Guardar", (v) => guardarAjuste("direccion", v), { valores: { direccion: c.direccion || location.origin }, libres: true }) }, "Cambiar dirección"), t?.raiz && h("a", { class: "boton suave", href: "/raiz.crt" }, "Descargar certificado")),
      caja("Correo", chapa(c.correo.servidor, "Activo", "Sin configurar"), c.correo.servidor ? `Envía como ${c.correo.remitente} por ${c.correo.servidor}. ${c.direccion ? `Las personas con correo pueden recuperar su contraseña.${c.correo_obligatorio.length ? ` Es obligatorio para ${c.correo_obligatorio.map((x) => POR_ROL.find(([k]) => k === x)[1].toLowerCase()).join(", ")}.` : ""}` : "Falta la dirección del portal para poder recuperar contraseñas."}` : "Con un servidor de correo, cada persona puede recuperar su contraseña sin pedírtela.",
        h("button", { class: "suave", onclick: () => ventana("Servidor de correo", "Déjalo en blanco para no enviar correos.", [[["servidor", "Servidor", { placeholder: "smtp.micentro.cat" }], ["puerto", "Puerto", { type: "number", min: 1, max: 65535, placeholder: "465" }]], ["cifrado", "Conexión", CIFRADO([["tls", "Cifrada (TLS)"], ["starttls", "Cifrada (STARTTLS)"], ["no", "Sin cifrar y sin contraseña"]])],
          ["usuario", "Usuario", { autocomplete: "off" }], ["clave", "Contraseña", { type: "password", autocomplete: "new-password", placeholder: c.correo.hay_clave ? "Guardada. Escribe para cambiarla" : "" }], ["remitente", "Remitente", { type: "email", placeholder: "pupitre@micentro.cat" }], CA], "Guardar", (v) => guardarAjuste("correo", { ...v, puerto: v.puerto ? +v.puerto : null, clave: v.clave || null }), { valores: c.correo, libres: true, despues: (f) => plegar(f, "Certificado", ["ca"]) }) }, "Configurar"),
        c.correo.servidor && h("button", { class: "suave", onclick: () => ventana("Probar el correo", null, [["para", "Enviar una prueba a", { type: "email" }]], "Enviar", async (v) => { await api("acceso/correo/probar", "POST", v); avisar("Enviado. Mira si ha llegado."); }) }, "Probar"),
        c.correo.servidor && h("button", { class: "suave", onclick: () => ventana("Correo obligatorio", "Al entrar, quien no tenga correo tendrá que ponerlo y confirmarlo. Puede dejarlo para luego durante siete días. Si el correo falla, no se le pide a nadie. Al guardar te enviamos uno de prueba.", POR_ROL.slice(0, 3).map(([k, t]) => [k, t, { type: "checkbox", checked: c.correo_obligatorio.includes(k) }]), "Guardar", (v) => guardarAjuste("correo_obligatorio", { roles: POR_ROL.slice(0, 3).map(([k]) => k).filter((k) => v[k]) })) }, "Correo obligatorio")),
      caja("Condiciones de uso", chapa(c.condiciones.activas, "Activas", "Desactivadas"), c.condiciones.activas ? `Hay que aceptarlas para usar el portal. ${c.aceptadas === 1 ? "1 persona las ha aceptado" : `${c.aceptadas} personas las han aceptado`}.` : "Un texto que cada persona acepta antes de usar el portal.",
        h("button", { class: "suave", onclick: () => ventana("Condiciones de uso", null, [["texto", "Texto", { filas: 12 }], ["activas", "Pedir que las acepten", { type: "checkbox", checked: true }], ...(c.condiciones.version ? [["repetir", "Volver a pedírselo a quien ya las aceptó, si cambia el texto", { type: "checkbox", checked: true }]] : [])], "Guardar", (v) => guardarAjuste("condiciones", v), { valores: { texto: c.condiciones.texto, ...(c.condiciones.version ? { activas: c.condiciones.activas } : {}) }, libres: ["texto"] }) }, c.condiciones.texto ? "Cambiar" : "Escribir")),
      caja("Sesiones", h("span", { class: "chapa" + (c.sesion.inactiva ? " listo" : "") }, c.sesion.inactiva ? "Se cierran solas" : "No se cierran solas"), `Hay que volver a entrar cada ${plazo(c.sesion.horas)}. ` + (c.sesion.inactiva ? `Si nadie toca nada durante ${minutos(c.sesion.inactiva)}, la sesión se cierra: así no queda abierta en un ordenador del aula. Antes avisa.` : "Una sesión olvidada en un ordenador del aula queda abierta hasta entonces."),
        h("button", { class: "suave", onclick: () => ventana("Sesiones", "Los escritorios en marcha no se paran al cerrarse la sesión.", [["horas", "Volver a entrar cada", { opciones: conEste([1, 2, 4, 8, 12, 24, 72, 168], c.sesion.horas).map((x) => [String(x), plazo(x)]) }], ["inactiva", "Cerrar si nadie toca nada durante", { opciones: conEste([0, 15, 30, 60, 120, 240, 480], c.sesion.inactiva).map((x) => [String(x), x ? minutos(x) : "No cerrar"]) }]], "Guardar", (v) => guardarAjuste("sesion", { horas: +v.horas, inactiva: +v.inactiva }), { valores: { horas: String(c.sesion.horas), inactiva: String(c.sesion.inactiva) } }) }, "Cambiar")),
      caja("Paso de una cuenta a otra", null, "Cualquiera puede llevar sus escritorios a otra cuenta suya con un código, en «Mi cuenta». Aquí se ven y se anulan.", h("button", { class: "suave", onclick: verMudanzas }, "Ver")),
      caja("Mantenimiento", m.global || m.categorias.length ? h("span", { class: "chapa paso" }, m.global ? "Todo parado" : "Parcial") : h("span", { class: "chapa" }, "Desactivado"), m.global ? "Solo entra administración y no se inician escritorios." : m.categorias.length ? `Solo entra administración en: ${m.categorias.map(categoria).join(", ")}.` : "Para trabajar en el servidor sin nadie dentro. Los escritorios en marcha no se apagan.",
        h("button", { class: "suave", onclick: () => ventana("Modo mantenimiento", "Quien esté dentro sale al momento. Administración sigue entrando.", [["global", "Todo el portal, y sin iniciar escritorios", { type: "checkbox" }], ...(varias() ? datos.categorias.map((x) => ["cat " + x.id, `Solo la categoría ${x.nombre}`, { type: "checkbox", checked: m.categorias.includes(x.id) }]) : []), ["texto", "Mensaje (opcional)", { filas: 2, placeholder: "Volvemos a las 10" }]], "Guardar",
          (v) => guardarAjuste("mantenimiento", { global: v.global, texto: v.texto, categorias: datos.categorias.filter((x) => v["cat " + x.id]).map((x) => x.id) }), { valores: { global: m.global, texto: m.texto }, libres: ["texto"] }) }, "Cambiar"))), junta("acceso")];
}

const alEntrar = (...c) => () => { for (const k of c) delete listas[k]; };
ganchos.vistas.push({ id: "avisos", titulo: "Avisos", ver: verAvisos, icono: "campana", rol: "docente", seccion: "Docencia", orden: 60, al_entrar: alEntrar("avisos") },
  { id: "claves", titulo: "Claves de registro", ver: verInscripciones, icono: "entrada", rol: "docente", seccion: "Docencia", orden: 70, al_entrar: alEntrar("inscripciones") },
  { id: "acceso", titulo: "Acceso", ver: verAcceso, icono: "escudo", rol: "admin", seccion: "Gestión", orden: 60, al_entrar: alEntrar("ajustes") },
  { id: "api", titulo: "API", ver: verApi, icono: "codigo", rol: "docente", seccion: "Cuenta", orden: 50, al_entrar: alEntrar("claves", "rutas") });
