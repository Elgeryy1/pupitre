import { icono } from "../dibujos.js";
import { api, avisar, cinta, confirmar, cuando, datos, descargar, dialogo, dialogoFijo, formulario, ganchos, h, intentar, pintar, refrescar, yo, consultar } from "../nucleo.js";
import { COMO, ayudaDe, recordar, ultimo } from "./visores-ayuda.js";

const navegador = (e) => { recordar(yo.id, e.id, "navegador"); location.href = "/consola?id=" + encodeURIComponent(e.id); };
const abriendo = new Set();
async function programa(e, v) {
  if (abriendo.has(e.id)) return;
  abriendo.add(e.id);
  let d;
  try { d = await consultar(() => api(`visores/${e.id}/${v}`, "POST")); } finally { abriendo.delete(e.id); }
  if (!d) return;
  recordar(yo.id, e.id, v); descargar(d.nombre, d.contenido, d.tipo); ayudaDe(v, d.nombre); pintar();
}
const con = (e, v) => v === "navegador" ? navegador(e) : programa(e, v);
// «Abrir» usa el último visor que eligió esta persona para ese escritorio, en este equipo. En escritorios de otra persona, siempre el navegador.
const querido = (e) => { const u = ultimo(yo.id, e.id), l = e.visores || ["navegador"]; return e.limitado || e.dueno !== yo.id ? "navegador" : l.includes(u) ? u : l[0] || "navegador"; };
const tiene = (e) => ["navegador", "programa", "rdp"].filter((v) => (!e.limitado || v === "navegador") && (e.visores || []).includes(v) || v === "navegador" && e.dueno !== yo.id);
// Si el elegido aún no responde, se ofrece primero otro que sí. Sin noticias del servidor, se da por bueno.
const sirve = (e, v) => !e.abre?.[v] || e.abre[v] === "si";
const preferido = (e) => { const q = querido(e); return sirve(e, q) ? q : tiene(e).find((v) => sirve(e, v)) || q; };
const EN = { navegador: "en el navegador", programa: "con el programa", rdp: "por escritorio remoto" };
function mando(e) {
  if (e.estado !== "listo" || !e.abre) return [];
  const q = querido(e), v = preferido(e), mal = e.abre_mal?.[q];
  return [{ texto: v === q ? "Abrir" : "Abrir " + EN[v], espera: e.abre[v] === "espera",
    nota: mal || (v !== q && e.abre[q] === "espera" ? `${COMO[q]}: preparando…` : "") }];
}
ganchos.mando.push(mando);
// Quien usa un lector de pantalla se entera de que ya puede abrirlo, o de que algo falla, sin tener que buscarlo.
const voz = h("p", { role: "status", class: "fuera-de-vista" }), estaba = new Map();
document.body.append(voz);
ganchos.datos.push(() => {
  const dicho = [];
  for (const e of datos.escritorios.filter((x) => x.dueno === yo.id)) {
    const m = mando(e)[0];
    if (!m) { estaba.delete(e.id); continue; }
    const ahora = m.espera ? "…" : m.nota, antes = estaba.get(e.id);
    estaba.set(e.id, ahora);
    if (antes !== undefined && antes !== ahora && ahora !== "…") dicho.push(ahora ? `«${e.nombre}»: ${ahora}` : `«${e.nombre}» ya se puede abrir.`);
  }
  if (dicho.length) voz.textContent = dicho.join(" ");
});
ganchos.principal.push((e) => { const v = preferido(e); return v === "navegador" ? [] : [() => programa(e, v)]; });
ganchos.abrir.push((e) => { const l = tiene(e); return l.length > 1 ? l.map((v) => [COMO[v] + (v === preferido(e) ? " (al pulsar Abrir)" : ""), () => con(e, v), v]) : []; });
ganchos.chapas.push((e) => e.enlace ? [h("span", { class: "chapa con-enlace", title: "Se puede abrir con un enlace directo", role: "img", "aria-label": "Con enlace directo" }, icono("enlace"))] : []);
ganchos.informacion.push((e) => e.visores ? [h("p", { class: "tenue" }, "Se abre: " + (e.visores.map((v) => COMO[v].toLowerCase()).join(", ") || "de ninguna forma permitida ahora") + "."), e.enlace && h("p", { class: "tenue" }, "Tiene un enlace directo" + (e.enlace.caduca ? ` hasta el ${cuando(e.enlace.caduca)}.` : " sin fecha de fin."))] : []);
const cambia = (e) => yo.rol !== "alumno" || e.creador === yo.id;
ganchos.opciones.push((e) => e.limitado ? [] : [cambia(e) && ["Formas de abrirlo", () => formas(e)], (cambia(e) || e.con_enlaces) && datos.visores?.enlaces && ["Enlace directo", () => enlace(e)]].filter(Boolean));

async function formas(e) {
  const g = datos.visores, x = await consultar(() => api("visores/" + e.id)); if (!x) return;
  const f = formulario([["navegador", "En el navegador, sin instalar nada", { type: "checkbox", checked: x.navegador }],
    ...(g.programa && g.puede_programa ? [["programa", "Con un programa de escritorio: varias pantallas y USB", { type: "checkbox", checked: x.programa }],
      ["pantallas", "Pantallas en el programa de escritorio", { opciones: [1, 2, 3, 4].map((n) => [String(n), String(n)]), value: String(x.pantallas) }]] : []),
    ...(g.rdp && g.puede_rdp ? [["rdp", "Escritorio remoto (RDP), para Windows o Linux con xrdp", { type: "checkbox", checked: x.rdp }], ["rdp_usuario", "Usuario para el escritorio remoto", { required: false, maxlength: 64, autocomplete: "off", value: x.rdp_usuario, ayuda: "Opcional. La contraseña no se guarda: se pide al entrar." }]] : [])],
  "Guardar", async (d) => {
    const r = await api("visores/" + e.id, "POST", { navegador: d.navegador, programa: d.programa ?? x.programa, rdp: d.rdp ?? x.rdp, pantallas: +(d.pantallas ?? x.pantallas), rdp_usuario: d.rdp_usuario ?? x.rdp_usuario });
    dlg.close(); avisar(r.reiniciar ? "Guardado. Para verlo todo, para el escritorio y vuelve a iniciarlo." : "Guardado."); refrescar();
  }, h("button", { type: "button", class: "suave", onclick: () => dlg.close() }, "Cancelar"));
  const dlg = dialogo("Formas de abrirlo", h("p", { class: "tenue" }, "Elige cómo se puede abrir este escritorio."), f);
}

async function enlace(e) {
  const x = await consultar(() => api("visores/" + e.id)); if (!x) return;
  const hay = x.enlace, crear = async (d) => {
    const r = await api(`visores/${e.id}/enlace`, "POST", { dias: d.dias ? +d.dias : null }), url = location.origin + r.ruta; dlg.close(); refrescar();
    const campo = h("input", { readonly: true, value: url, "aria-label": "Enlace directo", onfocus: (ev) => ev.target.select() }), listo = h("span", { class: "tenue", role: "status" });
    const copiar = async () => { campo.select(); try { if (navigator.clipboard) await navigator.clipboard.writeText(url); else document.execCommand("copy"); listo.textContent = "Copiado."; } catch { listo.textContent = "Cópialo con Ctrl+C."; } };
    dialogoFijo("Ya lo he copiado", "Enlace directo creado", h("p", {}, "Cópialo ahora: no se vuelve a mostrar. Quien lo tenga entra sin cuenta."), h("div", { class: "copia" }, campo, h("button", { onclick: copiar }, "Copiar")), listo, h("div", { class: "fila pie" }));
    copiar();
  };
  const f = formulario([["dias", "Vale durante", { opciones: [["1", "1 día"], ["7", "7 días"], ["30", "30 días"], ["", "Hasta que lo quite"]], value: "7" }]], hay ? "Crear otro" : "Crear enlace", crear,
    h("button", { type: "button", class: "suave", onclick: () => dlg.close() }, "Cerrar"));
  const dlg = dialogo("Enlace directo", h("p", {}, "Abre este escritorio sin cuenta. Con él se puede iniciar, usar la pantalla y forzar el reinicio, nada más."),
    hay && h("p", { class: "nota guia" }, `Hay un enlace activo desde el ${cuando(hay.creado)}, ${hay.caduca ? "hasta el " + cuando(hay.caduca) : "sin fecha de fin"}. Si creas otro, ese deja de valer.`), f,
    hay && h("button", { class: "peligro", onclick: () => { dlg.close(); confirmar("Quitar el enlace", "Quien lo tenga deja de poder entrar y se corta su pantalla si la tiene abierta.", "Quitar", () => intentar(() => api(`visores/${e.id}/enlace`, "DELETE"), "Enlace quitado.")); } }, "Quitar el enlace"));
}

// Lo que permite administración en todo el portal
ganchos.vistas.push({ id: "visores", titulo: "Visores", icono: "abrir", rol: "admin", seccion: "Gestión", orden: 60, ver: () => {
  const g = datos.visores, pon = (d) => intentar(() => api("ajustes/visores", "POST", d), "Guardado.");
  const marca = (k, t, sub, puede = true) => h("div", { class: "ajuste-v" }, h("label", { class: "casilla" }, h("input", { type: "checkbox", "data-k": "v-" + k, checked: g[k] && puede, disabled: !puede, onchange: async (ev) => { await pon({ [k]: ev.target.checked }); pintar(); } }), t), h("p", { class: "tenue" }, puede ? sub : "Falta indicar su puerto en el servicio del portal. " + sub));
  return [cinta("Visores", "Cómo se abren los escritorios en todo el portal"), h("div", { class: "caja ajustes-v" },
    h("h2", {}, "Formas de abrir"), marca("navegador", "En el navegador", "Sin instalar nada. Lo normal en clase."), marca("programa", "Programa de escritorio (SPICE)", "Con virt-viewer: varias pantallas, sonido y USB.", g.puede_programa),
    marca("rdp", "Escritorio remoto (RDP)", "Para escritorios con Windows o Linux con xrdp. Se activa en cada escritorio.", g.puede_rdp), marca("enlaces", "Enlaces directos", "Entrar en un escritorio sin cuenta. Si los desactivas, los que hay dejan de valer; si vuelves a activarlos, valen otra vez."),
    h("h2", {}, "Dispositivos"), marca("sonido", "Sonido", "Los escritorios ya encendidos lo notan al volver a iniciarlos."), marca("usb", "USB en el programa de escritorio", "Conectar al escritorio una memoria o un aparato del equipo de quien lo usa."),
    h("h2", {}, "Certificado del escritorio remoto"), h("label", { for: "cert" }, "Si no se puede comprobar"), h("select", { id: "cert", "data-k": "v-cert", onchange: (ev) => pon({ rdp_certificado: +ev.target.value }) }, [["2", "Avisar y dejar elegir"], ["0", "Conectar sin avisar"], ["1", "No conectar"]].map(([v, t]) => h("option", { value: v, selected: +v === g.rdp_certificado }, t)))),
  h("p", { class: "tenue" }, "Los cambios valen para lo que se abra a partir de ahora.")];
} });
