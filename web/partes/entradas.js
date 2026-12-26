// Entrar en un escritorio sin abrir su pantalla: SSH, archivos y la web que sirve. En «Mi cuenta», las claves; en cada escritorio, los datos ya listos para copiar.
import { icono } from "../dibujos.js";
import { alMenos, api, avisar, boton, cinta, compartir, confirmar, csv, cuadro, cuando, datos, descargar, dialogo, formulario, ganchos, h, intentar, pintar, refrescar, vacio, yo, consultar } from "../nucleo.js";
import { ambitos, elegirAmbito } from "./aula.js";

const linux = (e) => !(e.so || "").startsWith("win"), hay = (q) => !!datos?.entradas?.[q];
const verUrl = (id, puerto) => `${location.origin}/ver?id=${encodeURIComponent(id)}&puerto=${puerto}`;

// Texto para copiar. Sin HTTPS no hay portapapeles moderno y se usa el de siempre.
export async function copiar(texto, b) {
  let bien = false;
  try { await navigator.clipboard.writeText(texto); bien = true; } catch {
    const t = h("textarea", { value: texto, class: "fuera-de-vista", "aria-hidden": "true" }); (b.closest("dialog") || document.body).append(t); t.select();
    try { bien = document.execCommand("copy"); } catch { /* se copia a mano */ } t.remove();
  }
  const antes = b.textContent; b.textContent = bien ? "Copiado" : "Cópialo a mano"; setTimeout(() => { b.textContent = antes; }, 2000);
}
const orden = (texto, que) => h("div", { class: "orden-ssh" }, h("code", { tabindex: "0" }, texto), h("button", { type: "button", class: "suave", "aria-label": "Copiar: " + que, onclick: (ev) => copiar(texto, ev.target) }, "Copiar"));
const cerrar = (d) => h("div", { class: "fila pie" }, h("button", { onclick: () => d().close() }, "Cerrar"));

// Claves en «Mi cuenta»
const WINDOWS = navigator.userAgent.includes("Windows");
const comoCrear = () => h("div", { class: "crear-clave" },
  h("p", {}, "Una clave son dos archivos: uno privado, que se queda en tu equipo, y otro público, el que acaba en ", h("code", {}, ".pub"), ", que pones aquí. Así entras sin escribir contraseñas."),
  h("ol", {}, h("li", {}, WINDOWS ? "Abre «Terminal» o «PowerShell» en tu equipo y escribe esto. Pulsa Intro a todo lo que pregunte:" : "Abre un terminal en tu equipo y escribe esto. Pulsa Intro a todo lo que pregunte:", orden("ssh-keygen -t ed25519", "crear la clave")),
    h("li", {}, "Enseña la clave pública con esta orden y copia la línea entera que sale:", orden(WINDOWS ? "type $env:USERPROFILE\\.ssh\\id_ed25519.pub" : "cat ~/.ssh/id_ed25519.pub", "ver la clave pública")),
    h("li", {}, "Pégala aquí debajo.")));
function nuevaClave(luego) {
  const f = formulario([["clave", "Clave pública", { secreto: true, filas: 3, placeholder: "ssh-ed25519 AAAA…" }], ["nombre", "Nombre para reconocerla", { required: false, maxlength: 40, placeholder: "Portátil de casa", autocomplete: "off" }]], "Guardar clave",
    async (v) => { await api("claves-ssh", "POST", v); d.close(); avisar("Clave guardada."); luego?.(); }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const d = dialogo("Poner una clave SSH", comoCrear(), f);
}
ganchos.cuenta.push(() => {
  if (!hay("ssh")) return [];
  const caja = h("div", {}, h("p", { class: "tenue" }, "Cargando…")), ver = async () => {
    let l; try { l = await api("claves-ssh"); } catch (e) { return caja.replaceChildren(h("p", { class: "nota mal" }, e.message)); }
    caja.replaceChildren(l.length ? h("ul", { class: "claves" }, l.map((k) => h("li", {}, h("div", {}, h("strong", {}, k.nombre), h("small", { class: "tenue" }, k.usado ? "Usada por última vez el " + cuando(k.usado) : "Sin usar todavía"), h("code", {}, k.huella)),
      h("button", { class: "suave", "aria-label": "Quitar la clave " + k.nombre, onclick: () => confirmar("Quitar la clave", `«${k.nombre}» deja de valer y se corta lo que tenga abierto.`, "Quitar", async () => { try { await api("claves-ssh/" + k.id, "DELETE"); avisar("Clave quitada."); } catch (e) { avisar(e.message, true); } ver(); }) }, "Quitar"))))
      : h("p", { class: "tenue" }, "Aún no tienes ninguna. Pon una para entrar en tus escritorios desde un terminal."), h("button", { class: "suave", onclick: () => nuevaClave(ver) }, "Poner una clave"));
  };
  ver();
  return [h("section", { class: "cuenta-ssh" }, h("h3", {}, "Claves SSH"), caja)];
});

// Un escritorio
ganchos.opciones.push((e) => linux(e) ? [hay("ssh") && !e.limitado && ["Entrar por SSH", () => porSsh(e)], hay("web") && !e.limitado && [e.dueno === yo.id ? "Ver mi web" : "Ver su web", () => porWeb(e)]].filter(Boolean) : []);
ganchos.abrir.push((e) => !e.limitado && (e.visores || []).includes("rdp") ? [["Escritorio remoto, aquí en el navegador", () => { location.href = "/rdp?id=" + encodeURIComponent(e.id); }, "rdp"]] : []);
// SSH y la web, también entre las formas de abrirlo cuando el portal sabe decir si responden.
ganchos.abrir.push((e) => [e.abre?.ssh && !e.limitado && ["Entrar por SSH", () => porSsh(e), "ssh"], e.abre?.web && !e.limitado && ["Ver mi web", () => porWeb(e), "web"]].filter(Boolean));
ganchos.chapas.push((e) => e.web_compartida ? [h("span", { class: "chapa con-enlace", title: `Su clase puede ver la web del puerto ${e.web_compartida}`, role: "img", "aria-label": "Web a la vista de su clase" }, icono("red"))] : []);

async function porSsh(e) {
  const x = await consultar(() => api("entradas/" + e.id)); if (!x) return;
  if (!x.ssh) return avisar("Aquí no se puede entrar por SSH.", true);
  const s = x.ssh, a = `${s.nombre}@${location.hostname}`;
  const d = dialogo("Entrar por SSH", !s.claves && h("div", { class: "nota guia" }, h("p", {}, "Antes de la primera vez, pon tu clave. Solo se hace una vez en cada equipo."), h("button", { onclick: () => { d.close(); nuevaClave(() => porSsh(e)); } }, "Poner mi clave")),
    e.estado !== "listo" && h("p", { class: "nota" }, "Este escritorio está parado. Inícialo antes de entrar."),
    h("h3", {}, "Terminal"), h("p", { class: "tenue" }, WINDOWS ? "En tu equipo, abre «Terminal» o «PowerShell» y escribe:" : "En tu equipo, abre un terminal y escribe:"), orden(`ssh -p ${s.puerto} ${a}`, "entrar"),
    h("details", {}, h("summary", {}, "Copiar archivos"), h("p", { class: "tenue" }, "De tu equipo al escritorio:"), orden(`scp -P ${s.puerto} archivo.txt ${a}:`, "enviar un archivo"), h("p", { class: "tenue" }, "Del escritorio a tu equipo:"), orden(`scp -P ${s.puerto} ${a}:archivo.txt .`, "traer un archivo"),
      h("p", { class: "tenue" }, `Con un programa como FileZilla o WinSCP: protocolo SFTP, servidor ${location.hostname}, puerto ${s.puerto}, usuario ${s.nombre} y tu archivo de clave.`)),
    h("details", {}, h("summary", {}, "Llegar a un programa del escritorio (túnel)"), h("p", { class: "tenue" }, "Mientras esté abierto, http://localhost:8000 en tu equipo es el puerto 8000 del escritorio. Cambia el número por el tuyo:"), orden(`ssh -p ${s.puerto} -L 8000:localhost:8000 ${a}`, "abrir un túnel")),
    h("details", {}, h("summary", {}, "La primera vez pregunta si confías"), h("p", { class: "tenue" }, "Es normal. Escribe «yes» si la huella que enseña es esta:"), h("code", { class: "huella" }, s.huella || ""), h("p", { class: "tenue" }, "No pide contraseña. Si la pide, es que tu clave no está puesta en «Mi cuenta».")),
    cerrar(() => d));
}

async function porWeb(e) {
  if (e.estado !== "listo") return avisar("Este escritorio está parado. Inícialo antes.", true);
  const lista = h("div", {}, h("p", { class: "tenue" }, "Mirando qué puertos tienen algo en marcha…")), mia = e.dueno === yo.id;
  const a = (n, texto, clase) => h("a", { class: "boton " + (clase || ""), href: verUrl(e.id, n), target: "_blank", rel: "noopener" }, texto);
  const otro = formulario([["puerto", "Otro puerto", { type: "number", min: 1, max: 65535, inputmode: "numeric", placeholder: "8000" }]], "Ver ese puerto", async (v) => { window.open(verUrl(e.id, +v.puerto), "_blank", "noopener"); });
  const mirar = async () => {
    let l; try { l = await api(`entradas/${e.id}/puertos`); } catch (err) { return lista.replaceChildren(h("p", { class: "nota mal", role: "alert" }, err.message)); }
    const webs = l.filter((p) => p.web), mas = l.length - webs.length;
    lista.replaceChildren(webs.length ? h("ul", { class: "webs" }, webs.map((p) => h("li", {}, h("span", {}, h("strong", {}, "Puerto " + p.puerto), p.que && h("small", { class: "tenue" }, p.que)), a(p.puerto, "Ver"))))
      : h("p", {}, mia ? "Todavía no hay ninguna web en marcha. Arranca tu servidor dentro del escritorio y vuelve a mirar. Para probar, escribe allí: " : "No hay ninguna web en marcha.", mia && h("code", {}, "python3 -m http.server 8000")),
    mas > 0 && h("p", { class: "tenue" }, `Hay ${mas} más que no ${mas > 1 ? "son webs" : "es una web"}.`), h("button", { type: "button", class: "suave", onclick: mirar }, "Volver a mirar"));
  };
  otro.classList.add("otro-puerto");
  const comparte = yo.rol !== "alumno" && h("details", {}, h("summary", {}, "Dejar que la vea su clase"), h("p", { class: "tenue" }, e.web_compartida ? `Ahora su clase puede ver el puerto ${e.web_compartida}.` : "Las personas de su mismo grupo podrán ver esta web, y nada más del escritorio."),
    formulario([["puerto", "Puerto", { type: "number", min: 1, max: 65535, value: String(e.web_compartida || 8000) }]], "Permitir", async (v) => { await api("entradas/compartir", "POST", { escritorios: [e.id], puerto: +v.puerto }); d.close(); avisar("Su clase ya puede verla."); refrescar(); },
      e.web_compartida && h("button", { type: "button", class: "suave", onclick: () => { d.close(); intentar(() => api("entradas/compartir", "POST", { escritorios: [e.id], puerto: null }), "Su clase ya no la ve."); } }, "Dejar de permitirlo")));
  const d = dialogo(mia ? "Ver mi web" : `Ver la web de ${e.dueno_nombre}`, h("p", { class: "tenue" }, mia ? "Abre en una pestaña la web que sirve tu escritorio, sin salir de tu navegador." : "Abre la web que sirve su escritorio."), lista, otro, comparte, cerrar(() => d));
  mirar();
}

// La clase entera
let ambito = "", puerto = 8000, filas = null, escuchan = null, pidiendo = 0;
const consulta = () => { const i = ambito.indexOf(":"); return `?tipo=${ambito.slice(0, i)}&valor=${encodeURIComponent(ambito.slice(i + 1))}`; };
async function cargar() {
  if (!ambito) { filas = null; return; }
  const n = ++pidiendo; try { const x = await api("entradas/clase" + consulta()); if (n === pidiendo) { filas = x; pintar(true); } } catch (e) { avisar(e.message, true); }
}
async function comprobar(ev) {
  const b = ev.target.closest("button"); b.disabled = true;
  try { escuchan = await api(`entradas/clase/${puerto}${consulta()}`); pintar(true); } catch (e) { avisar(e.message, true); }
  b.disabled = false;
}
const PARADO = { listo: "En marcha", apagado: "Parado", arrancando: "Arrancando" };
function bajar() {
  const s = location.hostname;
  descargar("entradas.csv", csv([["persona", "usuario", "grupo", "escritorio", "estado", ...(filas.ssh ? ["orden ssh", "servidor", "puerto", "usuario ssh"] : []), ...(filas.web ? ["web"] : [])],
    ...filas.escritorios.filter((e) => e.linux).map((e) => [e.persona, e.usuario, e.grupo, e.nombre, PARADO[e.estado] || e.estado, ...(filas.ssh ? e.limitado ? ["", "", "", ""] : [`ssh -p ${filas.ssh} ${e.ssh}@${s}`, s, filas.ssh, e.ssh] : []), ...(filas.web ? [e.limitado ? "" : verUrl(e.id, puerto)] : [])])]));
}
const permitir = (si) => { const l = filas.escritorios.filter((e) => e.linux && (si ? !e.limitado : e.compartida)).map((e) => e.id);
  const hazlo = async () => { await intentar(() => api("entradas/compartir", "POST", { escritorios: l, puerto: si ? puerto : null }), si ? "La clase ya puede ver sus webs." : "La clase ya no ve las webs de los demás."); cargar(); };
  return si ? confirmar("Dejar que se vean las webs", `Cada persona podrá ver la web del puerto ${puerto} de quienes están en su mismo grupo. Solo la web, no el escritorio.`, "Permitir", hazlo) : hazlo(); };
function verClase() {
  const l = ambitos(); if (!l.some(([v]) => v === ambito)) { ambito = l[0]?.[0] || ""; filas = null; if (ambito) cargar(); }
  const cabeza = cinta("Entrar en la clase", "La web y el terminal de cada escritorio, sin abrir su pantalla");
  if (!l.length) return [cabeza, vacio("Aún no hay ninguna clase", "Cuando tengas un grupo o un despliegue, aquí estarán sus enlaces.")];
  const es = filas?.escritorios.filter((e) => e.linux) || [], marcha = es.filter((e) => e.estado === "listo").length;
  const barra = h("div", { class: "barra-entradas" }, elegirAmbito(ambito, (v) => { ambito = v; filas = escuchan = null; pintar(true); cargar(); }),
    filas?.web && h("label", { class: "puerto" }, "Puerto de la web", h("input", { type: "number", min: 1, max: 65535, "data-k": "puerto-web", value: String(puerto), onchange: (ev) => { const n = +ev.target.value; if (n > 0 && n < 65536) { puerto = n; escuchan = null; pintar(true); } } })),
    filas?.web && boton("buscar", "Ver quién la tiene", "suave", comprobar, { disabled: !marcha }), h("span", { class: "hueco" }),
    filas?.web && (es.some((e) => e.compartida) ? boton("oculto", "Dejar de enseñarlas", "suave", () => permitir(false)) : boton("compartir", "Que se vean entre sí", "suave", () => permitir(true), { disabled: !es.length })), boton("descarga", "Descargar CSV", "suave", bajar, { disabled: !es.length }));
  const no = () => h("span", { class: "tenue" }, "No disponible");
  const web = (e) => e.limitado ? no() : e.estado !== "listo" ? h("span", { class: "tenue" }, PARADO[e.estado] || "No disponible") : escuchan && escuchan[e.id] === false ? h("span", { class: "tenue" }, "Nada en ese puerto")
    : h("a", { class: "boton suave", href: verUrl(e.id, puerto), target: "_blank", rel: "noopener", "aria-label": "Ver la web de " + e.persona }, icono("red"), "Ver");
  return [cabeza, barra, !filas ? h("p", { class: "tenue" }, "Cargando…") : !es.length ? vacio("Aquí no hay escritorios", "Este grupo no tiene escritorios con Linux.")
    : cuadro(["Persona", "Escritorio", filas.web && "Web", filas.ssh && "Terminal"].filter(Boolean), es.map((e) => [h("span", {}, e.persona, e.compartida && h("small", { class: "tenue debajo" }, `Su clase ve el puerto ${e.compartida}`)), e.nombre, filas.web && web(e),
      filas.ssh && (e.limitado ? no() : h("div", { class: "orden-ssh" }, h("code", {}, `ssh -p ${filas.ssh} ${e.ssh}@${location.hostname}`), h("button", { class: "suave", "aria-label": "Copiar la orden para entrar en el de " + e.persona, onclick: (ev) => copiar(`ssh -p ${filas.ssh} ${e.ssh}@${location.hostname}`, ev.target) }, "Copiar")))].filter((x) => x !== false && x !== 0 && x != null)))];
}
ganchos.vistas.push({ id: "entradas-clase", titulo: "Entrar en la clase", icono: "red", rol: "docente", seccion: "Docencia", orden: 25, si: () => hay("web") || hay("ssh"), al_entrar: () => { escuchan = null; cargar(); }, ver: verClase });

// Alumnado: las webs que el docente deja ver
let companeros = null;
const pedirCompaneros = async () => { try { companeros = await api("entradas/companeros"); pintar(true); } catch (e) { avisar(e.message, true); } };
ganchos.vistas.push({ id: "webs", titulo: "Webs de la clase", icono: "red", rol: "alumno", seccion: "", orden: 25, si: () => yo.rol === "alumno" && datos?.entradas?.companeros > 0, al_entrar: pedirCompaneros, ver: () => {
  if (!companeros) pedirCompaneros();
  return [cinta("Webs de la clase", "Lo que han hecho tus compañeros y compañeras"), !companeros ? h("p", { class: "tenue" }, "Cargando…") : !companeros.length ? vacio("Ahora no hay ninguna", "Aparecerán cuando tu docente lo permita.")
    : h("div", { class: "rejilla-webs" }, companeros.map((e) => h("article", { class: "caja" }, h("h2", {}, e.persona), h("p", { class: "tenue" }, e.nombre), e.estado === "listo" ? h("a", { class: "boton", href: verUrl(e.id, e.puerto), target: "_blank", rel: "noopener", "aria-label": "Ver la web de " + e.persona }, "Ver su web") : h("p", { class: "tenue" }, "Su escritorio está parado."))))];
} });

// Administración
let ajustes = null;
const pedirAjustes = async () => { try { ajustes = await api("ajustes/entradas"); pintar(true); } catch (e) { avisar(e.message, true); } };
const NOMBRE = { todos: () => "todo el mundo", rol: (v) => ({ alumno: "todo el alumnado", docente: "docentes", gestor: "gestión" })[v], categoria: (v) => datos.categorias.find((c) => c.id === v)?.nombre || v, grupo: (v) => v.split("/").slice(1).join("/"), persona: (v) => datos.personas.find((p) => p.id === +v)?.nombre || "una persona" };
ganchos.vistas.push({ id: "entradas", titulo: "SSH y webs", icono: "enlace", rol: "admin", seccion: "Gestión", orden: 61, al_entrar: pedirAjustes, ver: () => {
  const cabeza = cinta("SSH y webs", "Entrar en los escritorios sin abrir su pantalla, desde dentro del centro");
  if (!ajustes) { pedirAjustes(); return [cabeza, h("p", { class: "tenue" }, "Cargando…")]; }
  const a = ajustes, pon = async (d) => { try { await api("ajustes/entradas", "POST", d); avisar("Guardado."); } catch (e) { avisar(e.message, true); } await pedirAjustes(); refrescar(); };
  const uno = (q, titulo, texto, donde) => { const x = a[q], quien = x.quien.map((c) => NOMBRE[c.con](c.valor)).join(", ");
    return h("div", { class: "ajuste-v" }, h("label", { class: "casilla" }, h("input", { type: "checkbox", "data-k": "en-" + q, checked: x.activa && x.puede, disabled: !x.puede, onchange: (ev) => pon({ [q]: ev.target.checked }) }), titulo),
      h("p", { class: "tenue" }, x.puede ? texto : "Falta indicar su puerto en el servicio del portal. " + texto), x.puede && h("p", { class: "tenue" }, donde),
      x.puede && x.activa && h("p", {}, "Además del profesorado: ", h("strong", {}, quien || "nadie"), ". ", h("button", { class: "suave", onclick: () => compartir("Quién puede usarlo", x.quien, (l) => pon({ quien: { [q]: l } })) }, "Elegir"))); };
  return [cabeza, h("div", { class: "caja ajustes-v" }, uno("ssh", "Entrar por SSH", "Terminal, copia de archivos y túneles hacia el propio escritorio, con la clave de cada persona. Sin contraseñas.", `Usa el puerto ${a.puerto_ssh}.`),
    uno("web", "Ver las webs de los escritorios", "Cada persona ve la suya; el profesorado, la de su alumnado. Hace falta haber entrado en Pupitre.", a.puertos_web && `Usa los puertos del ${a.puertos_web[0]} al ${a.puertos_web[1]}.`)),
  a.web.activa && !a.nombre && h("p", { class: "nota guia aparte" }, "Las webs del alumnado se ven con el mismo nombre de servidor que Pupitre. Están aisladas, pero es mejor darles un nombre aparte: en LEEME.md, «Entradas»."),
  h("p", { class: "tenue" }, "Los escritorios que ya están en marcha lo admiten la próxima vez que se inicien. Esos puertos tienen que ser accesibles desde el aula y nunca desde internet.")];
} });
