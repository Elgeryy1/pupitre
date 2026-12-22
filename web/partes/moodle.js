import { icono } from "../dibujos.js";
import { ROL, alMenos, api, avisar, boton, cinta, confirmar, cuadro, cuando, datos, dialogo, formulario, ganchos, h, intentar, menuDe, pintar, puerta, reiniciar, vacio, yo } from "../nucleo.js";

const PENDIENTE = "moodle-alta", limpiarRuta = () => history.replaceState(null, "", "/");
const num = (x) => x.toLocaleString("es-ES", { maximumFractionDigits: 2 });
let listas = {};
function pide(ruta) {
  if (!(ruta in listas)) {
    const l = listas, pon = (d) => { l[ruta] = d; if (l === listas) pintar(true); };
    l[ruta] = null; api(ruta).then(pon, (e) => pon({ falla: e.message }));
  }
  return listas[ruta];
}
const olvida = () => { listas = {}; pintar(true); }, cargando = () => h("p", { class: "cargando" }, "Cargando…");
const hacer = (f, bien) => intentar(async () => { await f(); olvida(); }, bien);

// Llegar desde el aula virtual ---------------------------------------------------------------------------------------
const FALLOS = {
  ajeno: "Esta actividad enlaza algo de otro curso o que ya no existe. Pasa al copiar un curso: tu docente tiene que editarla y pulsar otra vez «Seleccionar contenido».",
  sin: "Lo que enlaza esta actividad ya no está en Pupitre. Avisa a tu docente.", oculto: "Tu docente todavía no ha abierto esta actividad para ti.",
  lleno: "Ahora no se puede crear tu escritorio: se ha llegado al límite. Avisa a tu docente." };
const enlace = (texto, onclick) => h("button", { type: "button", class: "enlace", onclick }, texto);
const seguir = (r) => { sessionStorage.removeItem(PENDIENTE); location.replace(r.ir); if (r.ir.startsWith("/#") || r.ir === "/") location.reload(); };
const luego = async () => { sessionStorage.setItem(PENDIENTE, "1"); limpiarRuta(); await reiniciar(); };

function primeraVez(d) {
  puerta("Te damos la bienvenida", `Vienes de «${d.plataforma}»${d.nombre ? ` como ${d.nombre}` : ""}${d.curso ? `, del curso ${d.curso}` : ""}.`,
    formulario(d.nombre ? [] : [["nombre", "Tu nombre", { maxlength: 60, autocomplete: "name" }]], "Es mi primera vez: crear mi cuenta", async (v) => seguir(await api("lti/alta", "POST", v))),
    h("div", { class: "entrada-mas" }, h("div", { class: "separa" }, "o"), h("button", { class: "suave", onclick: () => yaTengo(d) }, "Ya tengo cuenta en Pupitre")));
}
function yaTengo(d) {
  puerta("Une tu cuenta", `Entra con tu cuenta de Pupitre. A partir de ahora, «${d.plataforma}» te abrirá siempre esa.`, formulario([["usuario", "Usuario", { autocomplete: "username", autocapitalize: "none" }], ["clave", "Contraseña", { type: "password", autocomplete: "current-password" }]], "Entrar y unir", async (v) => {
    await api("entrar", "POST", v);
    let r; try { r = await api("lti/enlazar", "POST", { clave: v.clave }); } catch { return luego(); }      // antes le queda cambiar la contraseña, aceptar las condiciones… o esa cuenta no se puede unir
    seguir(r);
  }), h("div", { class: "entrada-mas" }, enlace("Entrar de otra forma", luego), enlace("Volver", () => primeraVez(d))));
}
function unir(d) {
  const fuera = async () => { await api("salir", "POST").catch(() => {}); sessionStorage.removeItem(PENDIENTE); location.hash = PENDIENTE; await reiniciar(); };
  const no = async () => { sessionStorage.removeItem(PENDIENTE); limpiarRuta(); await reiniciar(); };
  if (alMenos("gestor")) return puerta("Esta cuenta no se puede unir", "Las cuentas de gestión y de administración no entran desde un aula virtual, para que nadie las consiga desde allí.", h("div", { class: "entrada-mas" }, h("button", { onclick: fuera }, "Salir y usar otra cuenta"), enlace("Seguir en Pupitre sin unirla", no)));
  puerta("¿Unir esta cuenta?", `Has entrado como ${yo.nombre} (${yo.usuario}) y vienes de «${d.plataforma}»${d.nombre ? ` como ${d.nombre}` : ""}.`,
    formulario([["clave", "Tu contraseña de Pupitre", { type: "password", autocomplete: "current-password", required: false, ayuda: "Para confirmar que eres tú. Si entras con una cuenta externa, déjala en blanco." }]], "Unir mi cuenta", async (v) => seguir(await api("lti/enlazar", "POST", v))),
    h("div", { class: "entrada-mas" }, enlace("No soy yo: salir", fuera), enlace("Ahora no", no)));
}
// Desde una tarea, con el pase del plugin. Si en este navegador hay otra persona, o nadie, se pregunta: un enlace no debe meterte en la cuenta de otro sin que lo veas.
async function conPase(pase) {
  limpiarRuta();
  const entrar = async () => seguir(await api("moodle/pase", "POST", { pase }));
  try {
    const d = await api("moodle/pase/ver", "POST", { pase });
    if (d.dentro) return await entrar();
    puerta("Tu escritorio está listo", `Vienes de una tarea de «${d.plataforma}».`, formulario([], "Entrar como " + d.nombre, entrar));
  } catch (e) { puerta("No se ha podido entrar", e.message, h("div", { class: "entrada-mas" }, enlace("Ir a Pupitre", reiniciar))); }
}
ganchos.puerta.push(async (r) => {
  const [que, cual] = location.hash.slice(1).split("/"), viene = que === PENDIENTE;
  if (que === "moodle-fallo") { limpiarRuta(); avisar(FALLOS[cual] || FALLOS.sin, true); }
  if (que === "moodle-pase") { await conPase(cual); return true; }
  if (!viene && !sessionStorage.getItem(PENDIENTE) || (yo ? yo.cambiar || r.pendiente : !viene)) return false;       // primero lo que le falte por hacer; después se vuelve aquí
  const d = await api("lti/alta").catch(() => null);
  if (!d) {
    sessionStorage.removeItem(PENDIENTE); if (viene) { limpiarRuta(); avisar("Ha pasado demasiado tiempo. Vuelve a abrir la actividad desde tu aula virtual.", true); }
    return false;
  }
  if (yo) unir(d); else primeraVez(d);
  return true;
});

// Notas --------------------------------------------------------------------------------------------------------------
const chapa = (clase, texto) => h("span", { class: "chapa " + clase }, texto);
const estadoNota = (x) => x.estado === "espera" ? chapa("paso", x.error ? "Reintentando" : "Enviando") : x.estado === "fallo" ? chapa("error", "No ha llegado") : x.estado === "enviada" ? x.pub_nota == null ? chapa("", "Retirada") : chapa("listo", "En Moodle") : x.nota != null && chapa("", "Sin publicar");
const cambiada = (x) => x.nota != null && (!x.estado || x.pub_nota == null || Math.abs(x.nota - x.pub_nota) > .001 || x.comentario !== x.pub_comentario);

function ponerNota(a, x) {
  const guarda = async (publicar) => {
    const { nota, comentario } = Object.fromEntries(new FormData(f)), n = nota.trim() === "" ? null : +nota.replace(",", ".");
    if (Number.isNaN(n)) throw new Error("Escribe la nota con números.");
    await api(`lti/actividades/${a.id}/notas`, "POST", { publicar, notas: [{ persona: x.id, nota: n, comentario }] }); d.close(); olvida();
  };
  const f = formulario([["nota", `Nota, de 0 a ${a.maximo}`, { inputmode: "decimal", value: x.nota != null ? num(x.nota) : "", autocomplete: "off", required: false }], ["comentario", "Comentario para el alumno", { filas: 5 }]], a.con_nota ? "Publicar en Moodle" : "Guardar", () => guarda(a.con_nota),
    [h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), a.con_nota && h("button", { type: "button", class: "suave", onclick: () => guarda(false).catch((e) => avisar(e.message, true)) }, "Guardar sin publicar")]);
  f.elements.comentario.required = false; f.elements.comentario.value = x.comentario;
  const d = dialogo(x.nombre, h("p", { class: "tenue" }, a.con_nota ? "El alumno solo la ve cuando la publicas." : "Esta actividad no tiene columna de notas en Moodle: la nota se queda en Pupitre."), f);
}

function verActividad(id) {
  const a = pide("lti/actividades/" + id), atras = h("a", { href: "#moodle" }, "Todas las actividades");
  if (!a) return [cinta("Moodle", "Actividades enlazadas y sus notas"), cargando()];
  if (a.falla) return [cinta("Moodle", "Actividades enlazadas y sus notas"), vacio("No se puede abrir", a.falla, atras)];
  const listas = a.alumnos.filter(cambiada), cuantas = listas.length === 1 ? "1 nota" : listas.length + " notas";
  const publicar = () => api(`lti/actividades/${a.id}/notas`, "POST", { publicar: true, notas: listas.map((x) => ({ persona: x.id, nota: x.nota, comentario: x.comentario })) });
  const revisar = async () => { const r = await api(`lti/cursos/${a.curso_id}/revisar`, "POST"); avisar(r.bajas || r.cambios ? `Curso al día: ${r.bajas} bajas y ${r.cambios} cambios de papel.` : "Curso al día. No ha cambiado nada."); };
  return [cinta(a.titulo, `${a.curso} · grupo ${a.grupo}`),
    h("div", { class: "util" }, atras, h("span", { class: "hueco" }), a.lista && h("button", { class: "suave", title: "Comprobar quién sigue en el curso", onclick: () => hacer(revisar) }, "Revisar el curso"),
      a.alumnos.some((x) => x.estado === "fallo") && h("button", { class: "suave", onclick: () => hacer(() => api(`lti/actividades/${a.id}/reintentar`, "POST")) }, "Reintentar envíos"),
      a.con_nota && listas.length > 0 && h("button", { onclick: () => confirmar("Publicar las notas", `Se envían a Moodle ${cuantas} y el alumnado podrá verlas.`, "Publicar", () => hacer(publicar)) }, "Publicar " + cuantas)),
    a.fallo && h("p", { class: "nota" }, a.fallo),
    !a.con_nota && h("p", { class: "nota guia" }, "Moodle no ha dado una columna de notas a esta actividad. Si la quieres, edítala en Moodle, permite que la herramienta añada calificaciones y vuelve a abrirla."),
    a.practica && h("p", { class: "nota guia" }, "Es una práctica: corrige en ", h("a", { href: "#practicas/" + a.practica }, "Prácticas"), ". Las notas que publiques allí llegan solas a Moodle."),
    !a.recurso && h("p", { class: "nota guia" }, "Esta actividad abre Pupitre, pero no un escritorio concreto. Para elegirlo, edítala en Moodle y pulsa «Seleccionar contenido»."),
    !a.alumnos.length ? vacio("Todavía no ha entrado nadie", "El alumnado aparece aquí cuando abre la actividad en Moodle.")
      : cuadro(["Alumnado", "Nota", "Comentario", "Envío", ""], a.alumnos.map((x) => [h("strong", {}, x.nombre), h("span", { class: "nota-puesta" }, x.nota != null ? num(x.nota) : "–"), h("div", { class: "coment" }, x.comentario),
        h("div", {}, estadoNota(x), x.error && h("div", { class: "tenue" }, x.error), x.estado === "enviada" && h("div", { class: "tenue" }, cuando(x.enviada)), x.estado && x.pub_nota != null && cambiada(x) && h("div", { class: "tenue" }, `Publicada con un ${num(x.pub_nota)}. Hay cambios sin publicar.`)),
        h("div", { class: "fila" }, x.escritorio && h("a", { class: "boton suave", href: "/consola?id=" + encodeURIComponent(x.escritorio) }, "Ver escritorio"), h("button", { class: "suave", onclick: () => ponerNota(a, x) }, x.nota != null ? "Cambiar nota" : "Poner nota"))]))];
}
function verMoodle() {
  const id = location.hash.split("/")[1];
  if (/^\d+$/.test(id || "")) return verActividad(id);
  const l = pide("lti/actividades"), cab = cinta("Moodle", "Actividades enlazadas y sus notas");
  if (!l) return [cab, cargando()];
  if (!l.length) return [cab, vacio("Aún no hay actividades", l.falla || "En tu curso de Moodle, añade una actividad con la herramienta Pupitre y pulsa «Seleccionar contenido».")];
  const envios = (x) => !x.con_nota ? "Sin nota" : x.enviadas + x.espera + x.fallos ? h("div", { class: "fila" }, x.enviadas > 0 && chapa("listo", `${x.enviadas} en Moodle`), x.espera > 0 && chapa("paso", `${x.espera} enviando`), x.fallos > 0 && chapa("error", `${x.fallos} sin llegar`)) : "Ninguna publicada";
  return [cab, [...new Set(l.map((x) => x.curso_id))].map((c) => { const suyas = l.filter((x) => x.curso_id === c); return h("section", {}, h("div", { class: "titular" }, h("div", {}, h("h2", {}, suyas[0].curso), h("span", { class: "tenue" }, "Grupo " + suyas[0].grupo))),
    cuadro(["Actividad", "Abre", "Alumnado", "Notas", ""], suyas.map((x) => [h("strong", {}, x.titulo), x.recurso || "Pupitre", String(x.alumnos), envios(x), h("a", { class: "boton suave", href: "#moodle/" + x.id }, "Abrir")]))); })];
}
const vista = { id: "moodle", titulo: "Moodle", ver: verMoodle, icono: "enlace", rol: "docente", seccion: "Docencia", orden: 55, al_entrar: () => { listas = {}; } };
let cola = "null";
ganchos.datos.push(() => {      // la vista solo existe si hay algún curso enlazado; las listas se piden otra vez cuando se mueve la cola
  const n = ganchos.vistas.indexOf(vista), x = JSON.stringify(datos.moodle || null);
  if (datos.moodle && n < 0) ganchos.vistas.push(vista); else if (!datos.moodle && n >= 0) ganchos.vistas.splice(n, 1);
  if (x === cola) return;
  cola = x; for (const k of Object.keys(listas)) if (k.startsWith("lti/actividades")) { const l = listas; api(k).then((d) => { if (l === listas) { l[k] = d; pintar(true); } }, () => {}); }
});

// Conectar un aula virtual, solo administración ----------------------------------------------------------------------
const copia = (campo, valor) => h("div", { class: "copia" }, h("strong", {}, campo), h("code", {}, valor), h("button", { type: "button", class: "suave", "aria-label": "Copiar " + campo, onclick: async (ev) => {
  const b = ev.currentTarget;
  try { await navigator.clipboard.writeText(valor); b.textContent = "Copiado"; setTimeout(() => { b.textContent = "Copiar"; }, 1800); } catch { getSelection().selectAllChildren(b.previousSibling); avisar("Ya está seleccionado: cópialo con Ctrl+C."); }
} }, "Copiar"));
const elige = (campo, valor) => h("li", {}, h("strong", {}, campo), ": ", valor);
const OTRAS = { entrada: "/mod/lti/auth.php", permisos: "/mod/lti/token.php", claves_url: "/mod/lti/certs.php" };

function formConexion(v, bien) {
  const f = formulario([["emisor", "ID de plataforma", { type: "url", placeholder: "https://moodle.micentro.cat" }], [["cliente", "ID de cliente", { autocomplete: "off", maxlength: 255 }], ["despliegue", "ID de despliegue", { autocomplete: "off", maxlength: 255 }]],
    ["nombre", "Nombre, para reconocerla aquí", { maxlength: 40, placeholder: "Moodle del centro" }], ...(datos.categorias.length > 1 ? [["categoria", "Sus cuentas son de la categoría", { opciones: datos.categorias.map((c) => [c.id, c.nombre]) }]] : []),
    ["docentes", "El profesorado de los cursos entra como docente", { type: "checkbox", checked: v ? v.docentes : true }], ["activa", "Activa", { type: "checkbox", checked: v ? v.activa : true }],
    ["claves", v?.pegadas ? "Cambiar la clave pública pegada" : "Clave pública de Moodle", { filas: 3 }], ["ca", "Certificado de la autoridad de Moodle", { filas: 3, placeholder: "-----BEGIN CERTIFICATE-----" }],
    ["entrada", "URL de solicitud de autenticación", { type: "url" }], ["permisos", "URL de token de acceso", { type: "url" }], ["claves_url", "URL del conjunto de claves públicas", { type: "url" }]], v ? "Guardar" : "Conectar y probar",
  async (d) => bien((await api("lti/plataformas" + (v ? "/" + v.id : ""), "POST", d)).id), h("button", { type: "button", class: "suave", onclick: () => f.closest("dialog").close() }, "Cancelar"));
  const deducidas = v && Object.entries(OTRAS).every(([k, x]) => v[k] === v.emisor + x);
  for (const x of f.elements) if (v && v[x.name] != null && x.type !== "checkbox" && !(deducidas && x.name in OTRAS)) x.value = v[x.name];
  const plegar = (titulo, texto, ...n) => {
    const c = n.map((k) => { f.elements[k].required = false; return f.elements[k].parentElement; }), d = h("details", { class: "plegable" }, h("summary", {}, icono("baja"), titulo), h("p", { class: "tenue" }, texto));
    c[0].before(d); d.append(...c);
  };
  plegar("Si Moodle usa un certificado propio o Pupitre no llega a él", "Lo normal es dejarlo en blanco: Pupitre lee la clave de Moodle él solo. Si no puede, abre en el navegador la dirección de tu Moodle acabada en /mod/lti/certs.php y pega aquí lo que salga. Con eso se puede entrar; para enviar notas, Pupitre tiene que llegar a Moodle por la red.", "claves", "ca");
  plegar("Si no es Moodle", "Con Moodle estas direcciones se deducen solas. En otra aula virtual con LTI 1.3, cópialas de su pantalla.", ...Object.keys(OTRAS));
  return f;
}
async function probar(id) {
  const espera = h("p", { class: "cargando" }, "Preguntando a Moodle…"), d = dialogo("Comprobar la conexión", espera);
  const fin = (...n) => espera.replaceWith(...n, h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
  try {
    const l = await api(`lti/plataformas/${id}/probar`, "POST");
    fin(h("ul", { class: "pruebas" }, l.map((x) => h("li", {}, chapa(x.bien ? "listo" : "error", x.bien ? "Bien" : "Falla"), h("strong", {}, x.que), h("p", { class: "tenue" }, x.texto)))),
      h("p", {}, l.every((x) => x.bien) ? "Listo. En un curso de Moodle, añade una actividad, elige Pupitre y pulsa «Seleccionar contenido»." : "Revisa lo que falla y vuelve a probar desde el menú de la conexión."));
  } catch (e) { fin(h("p", { class: "nota mal" }, e.message)); }
}
function conectar(c) {
  const d = dialogo("Conectar Moodle", h("p", { class: "tenue" }, "Hace falta entrar en Moodle como administrador del sitio. Deja las dos páginas abiertas."), h("div", { class: "pasos" },
    h("section", {}, h("h3", {}, "Crea la herramienta en Moodle"), h("p", {}, "Ve a «Administración del sitio», «Extensiones», «Herramienta externa», «Administrar herramientas». Pulsa «configurar la herramienta manualmente» y copia cada dato en su casilla:"),
      copia("Nombre de la herramienta", "Pupitre"), copia("URL de la herramienta", c.herramienta), h("ul", {}, elige("Versión LTI", "LTI 1.3"), elige("Tipo de clave pública", "Clave RSA")), copia("Clave pública", c.publica), copia("Iniciar URL de inicio de sesión", c.inicio), copia("URI(s) de redirección", c.vuelta)),
    h("section", {}, h("h3", {}, "Marca estas opciones en la misma página"), h("ul", {}, elige("Configuración del uso de la herramienta", "Mostrar en el selector de actividad como una herramienta preconfigurada"), elige("Contenedor de inicio por defecto", "Nueva ventana"), elige("Admite enlaces profundos", "marcado"),
      elige("Servicios de calificación y asignación de IMS LTI", "Utilice este servicio sólo para sincronización de calificaciones"), elige("Aprovisionamiento de roles y nombres de IMS LTI", "Utilice este servicio para recuperar información de los miembros"),
      elige("Compartir el nombre del usuario con la herramienta", "Siempre"), elige("Compartir el correo electrónico del usuario con la herramienta", "Nunca. Pupitre no lo necesita"), elige("Aceptar calificaciones desde la herramienta", "Siempre")), h("p", {}, "Guarda los cambios.")),
    h("section", {}, h("h3", {}, "Trae tres datos de Moodle"), h("p", {}, "En la tarjeta de Pupitre que acaba de aparecer, pulsa el icono de los detalles de configuración y copia aquí lo que pone:"), formConexion(null, (id) => { d.close(); olvida(); probar(id); }))));
  d.classList.add("ancha");
}
function detalles(v) {
  const grupo = (c) => {
    const f = formulario([["grupo", "Grupo", { maxlength: 30, value: c.grupo }]], "Cambiar", async (x) => { await api("lti/cursos/" + c.id, "POST", x); e.close(); d.close(); olvida(); }, h("button", { type: "button", class: "suave", onclick: () => e.close() }, "Cancelar"));
    const e = dialogo("Grupo de " + c.nombre, h("p", { class: "tenue" }, "Si escribes un grupo que ya existe, el profesorado de este curso podrá gestionarlo."), f);
  };
  const separar = (p) => confirmar(`Separar a ${p.nombre}`, p.creada ? "La próxima vez que entre desde Moodle tendrá una cuenta nueva, sin sus escritorios. Esta se queda sin forma de entrar hasta que le pongas una contraseña." : "Podrá seguir entrando con su contraseña de Pupitre.", "Separar", () => { d.close(); return hacer(() => api(`lti/plataformas/${v.id}/cuentas/${p.id}`, "DELETE")); });
  const d = dialogo(v.nombre, h("h3", {}, "Cursos"), !v.cursos.length ? h("p", { class: "tenue" }, "Aparecen cuando alguien entra desde ellos.")
    : cuadro(["Curso", "Grupo en Pupitre", "Personas", ""], v.cursos.map((c) => [h("div", {}, h("strong", {}, c.nombre), c.fallo && h("div", { class: "tenue" }, c.fallo)), c.grupo || "–", String(c.personas), h("button", { class: "suave", onclick: () => grupo(c) }, "Cambiar grupo")])),
  h("h3", {}, "Cuentas"), !v.cuentas.length ? h("p", { class: "tenue" }, "Todavía no ha entrado nadie.")
    : cuadro(["Nombre", "Tipo", "Última entrada", ""], v.cuentas.map((p) => [h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, p.usuario + (p.baja ? " · ya no está en ningún curso" : ""))), ROL[p.rol], cuando(p.visto), h("button", { class: "suave", onclick: () => separar(p) }, "Separar")])),
  h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
  d.classList.add("ancho");
}
const configurar = (v) => { const d = dialogo(v.nombre, formConexion(v, () => { d.close(); olvida(); avisar("Cambios guardados."); })); d.classList.add("ancha"); };
const eliminar = (v) => confirmar(`Eliminar «${v.nombre}»`, "Nadie podrá entrar desde ahí y se borran las notas guardadas en Pupitre. Las que ya están en Moodle, las cuentas y los escritorios se quedan.", "Eliminar", () => hacer(() => api("lti/plataformas/" + v.id, "DELETE")));
function plugin(v, c) {
  const crear = async () => {
    try {
      const r = await api(`lti/plataformas/${v.id}/plugin`, "POST"); d.close(); olvida();
      const e = dialogo("Datos para el plugin", h("p", {}, "En Moodle, ve a los ajustes de «Entrega de máquinas virtuales de Pupitre» y copia esto. El secreto no se vuelve a mostrar."), copia("Dirección de Pupitre", c.herramienta.replace(/\/$/, "")), copia("Identificador de la conexión", r.conexion), copia("Secreto", r.secreto),
        h("div", { class: "fila pie" }, h("button", { onclick: () => e.close() }, "Ya lo he copiado")));
      e.classList.add("ancha"); e.addEventListener("cancel", (ev) => ev.preventDefault());
    } catch (e) { avisar(e.message, true); }
  };
  const quitar = () => { d.close(); return hacer(() => api(`lti/plataformas/${v.id}/plugin`, "DELETE"), "Plugin desconectado."); };
  const d = dialogo("Plugin de entregas", h("p", {}, "Es opcional. Con él, el alumnado entrega su escritorio desde una tarea de Moodle. Hay que instalar antes el plugin en Moodle."), v.conexion ? h("p", { class: "tenue" }, `Ya hay una conexión: ${v.conexion}. Si cambias el secreto, el de antes deja de valer.`) : h("p", { class: "tenue" }, "Pupitre te dará un identificador y un secreto para copiarlos en Moodle."),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), v.conexion && h("button", { class: "peligro", onclick: quitar }, "Desconectar"), h("button", { onclick: crear }, v.conexion ? "Cambiar el secreto" : "Crear conexión")));
}
ganchos.acceso.push(() => {
  const x = pide("lti/plataformas");
  if (!x) return [];
  if (x.falla) return [h("p", { class: "nota mal" }, x.falla)];
  const vale = x.copiar && (x.cifrada || x.local);
  return [h("div", { class: "titular aparte" }, h("div", {}, h("h2", {}, "Moodle"), h("span", { class: "tenue" }, "El alumnado abre su escritorio desde el curso y las notas vuelven a Moodle")), vale && boton("mas", "Conectar", null, () => conectar(x.copiar))),
    !x.copiar ? h("p", { class: "nota" }, "Antes de conectar Moodle, pon la dirección del portal en «Dirección y cifrado».") : !vale && h("p", { class: "nota" }, "Para conectar Moodle, Pupitre tiene que ir cifrado (https). Actívalo en el servidor con VDI_TLS=propio, como explica el LEEME, y después cambia aquí la dirección para que empiece por https."),
    vale && !x.cifrada && h("p", { class: "nota" }, "Sin cifrar, esto solo sirve para pruebas en este mismo equipo."),
    x.plataformas.length > 0 && cuadro(["Nombre", "Dirección", "Cuentas", "Quién entra", "Estado", ""], x.plataformas.map((v) => [h("strong", {}, v.nombre), h("div", { class: "corta", title: v.emisor }, v.emisor), String(v.cuentas.length), v.docentes ? "Docentes y alumnado" : "Solo alumnado", chapa(v.activa ? "listo" : "", v.activa ? "Activa" : "Desactivada"),
      h("div", { class: "fila" }, h("button", { class: "suave", onclick: () => detalles(v) }, "Cursos y cuentas"), menuDe("lti" + v.id, [["Configurar", () => configurar(v)], ["Probar", () => probar(v.id)], ["Plugin de entregas", () => plugin(v, x.copiar)], ["Eliminar", () => eliminar(v), 1]]))]))];
});
