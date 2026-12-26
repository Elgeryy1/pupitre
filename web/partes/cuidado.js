import { alMenos, api, avisar, boton, cuadro, cuando, datos, ganchos, h, intentar, pedir, pintar } from "../nucleo.js";
// Lo que va mal en el servidor, la comprobación diaria, los avisos por correo y la versión. Todo dentro de «Servidor».
let x = null, reloj = 0, hora = 0;
const aqui = () => location.hash.slice(1).split("/")[0];
async function leer() {
  clearTimeout(reloj); reloj = 0;
  if (aqui() !== "servidor" || !alMenos("admin")) return;
  try { const antes = JSON.stringify(x); x = await api("cuidado"); hora = Date.now(); if (JSON.stringify(x) !== antes) pintar(true); } catch (e) { if (!x) avisar(e.message, true); }
  reloj = setTimeout(leer, x?.comprobando ? 2000 : 20000);
}
const DONDE = { disco_danado: ["almacenamiento", "Ver discos"], copia_carpeta: ["copias", "Ver copias"], certificado: ["acceso", "Ver acceso"], error: ["", "Ver escritorios"], pausa: ["almacenamiento", "Liberar sitio"], disco: ["almacenamiento", "Liberar sitio"], disco_lleno: ["almacenamiento", "Liberar sitio"], disco_prevision: ["almacenamiento", "Liberar sitio"] };
const enlace = (k, defecto) => { const [a, t] = DONDE[k] || (k.startsWith("copia_") ? ["copias", "Ver copias"] : defecto) || []; return t && a !== aqui() ? h("a", { href: "#" + a }, t) : null; };
const AL_MOMENTO = ["disco", "memoria", "temperatura", "procesador", "asignada"];     // ya salen arriba, con las cifras de ahora mismo

// Arriba, en cualquier página. Las copias ya tienen su propio aviso y el disco también, en «Escritorios».
ganchos.encima.push(() => {
  const c = datos?.cuidado; if (!c || aqui() === "servidor") return [];
  const l = c.problemas.filter((p) => !["copia_fallo", "copia_falta"].includes(p.clave) && !(p.clave === "disco" && aqui() === "") && !(p.clave === "disco" && c.problemas.some((y) => y.clave === "disco_lleno")));
  return [l.length === 1 ? h("p", { class: "nota mal arriba" }, l[0].texto, " ", enlace(l[0].clave, ["servidor", "Ver el servidor"])) : l.length > 1 && h("p", { class: "nota mal arriba" }, `Hay ${l.length} problemas en el servidor. `, h("a", { href: "#servidor" }, "Ver cuáles")),
    aqui() === "" && c.sin_correo && h("div", { class: "nota arriba sin-correo" }, h("span", {}, c.sin_correo === "servidor" ? "Si algo va mal en el servidor, nadie se entera hasta que entra aquí: falta configurar el correo. " : "Nadie de administración recibe los avisos del servidor por correo. ",
      h("a", { href: c.sin_correo === "servidor" ? "#acceso" : "#servidor" }, c.sin_correo === "servidor" ? "Configurar el correo" : "Elegir quién los recibe")), h("button", { class: "suave", onclick: () => intentar(() => api("cuidado/avisos", "POST", { callado: true })) }, "No recordar más"))];
});

const RES = { bien: ["listo", "Bien"], mal: ["error", "Ha fallado"], luego: ["paso", "Aplazada"] };
const chapa = (r) => h("span", { class: "chapa " + RES[r][0] }, RES[r][1]), duro = (s) => s < 1 ? "–" : s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
const apartado = (color, titulo, sub, botones, ...cuerpo) => h("section", { class: "grupo " + color }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, titulo), h("span", { class: "tenue" }, sub)), botones), ...cuerpo);

function comprobacion() {
  const c = x.comprobacion, m = x.comprobando, l = x.historial;
  return apartado("c5", "Comprobación diaria", c.activa ? `Cada día a las ${c.hora}, si el servidor está tranquilo` : "Desactivada", [
    h("button", { class: "suave", onclick: () => pedir("Comprobación diaria", "Crea un escritorio de prueba, lo enciende, mira que dé imagen y lo borra. No quita sitio a nadie: si no sobra memoria, lo deja para más tarde.",
      [["activa", "Comprobar el servidor cada día", { type: "checkbox", checked: c.activa }], ["hora", "Hora", { type: "time", value: c.hora, ayuda: "Mejor antes de la primera clase." }],
        ["copia", "Una vez por semana, probar también la última copia de seguridad", { type: "checkbox", checked: c.copia, ayuda: "Recupera un escritorio en una máquina aparte, sin red, y mira que arranca. No toca el de nadie." }]], "Guardar", async (v) => { await api("cuidado/comprobacion", "POST", v); avisar("Guardado."); leer(); }) }, "Cambiar"),
    h("button", { disabled: !!m, onclick: () => intentar(() => api("cuidado/comprobar", "POST")).then(leer) }, "Comprobar ahora"),
    h("button", { class: "suave", disabled: !!m, onclick: () => intentar(() => api("cuidado/comprobar", "POST", { copia: true })).then(leer) }, "Probar la última copia")],
  m && h("p", { class: "nota guia", role: "status" }, m.paso),
  l.length ? cuadro(["Cuándo", "Resultado", "Qué ha pasado", "Ha tardado"], l.slice(0, 7).map((f) => [h("span", { class: "junto" }, cuando(f.cuando)), chapa(f.resultado), f.texto, duro(f.segundos)])) : !m && h("p", { class: "tenue" }, "Aún no se ha hecho ninguna."));
}
function correo() {
  const c = x.correo;
  return apartado("c4", "Avisos por correo", "Uno cuando algo empieza a ir mal y otro cuando se arregla", c.servidor && h("button", { class: "suave", onclick: () => intentar(async () => { const r = await api("cuidado/avisos/probar", "POST"); avisar(r.enviados < r.de ? `Ha llegado a ${r.enviados} de ${r.de}.` : "Enviado. Mira el buzón."); }).then(leer) }, "Enviar una prueba"),
    !c.servidor ? h("p", { class: "nota" }, "El correo no está configurado, así que los avisos solo se ven aquí. ", h("a", { href: "#acceso" }, "Configurar el correo")) : c.fallo && h("p", { class: "nota mal" }, `No se pudo enviar el último aviso (${cuando(c.fallo_cuando)}). ${c.fallo} Se volverá a intentar.`),
    h("div", { class: "caja" }, h("p", { class: "tenue" }, "Avisa si se llena el disco, falla o falta una copia de seguridad, caduca el certificado, un escritorio queda con error o en pausa, falla la comprobación diaria o una copia no se puede recuperar. Nunca lleva nombres."),
      c.personas.map((p) => h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: !!p.avisos && !!p.correo, disabled: !p.correo, onchange: (ev) => intentar(() => api("cuidado/avisos", "POST", { persona: p.id, recibe: ev.target.checked })).then(leer) }),
        h("span", {}, p.nombre, h("small", { class: "tenue" }, " " + (p.correo || "sin correo en su cuenta")))))));
}
function versiones() {
  const v = x.version, u = v.ultimo_cambio;
  return apartado("c1", "Versión", "No se busca en internet: se actualiza a mano", null, h("div", { class: "caja" }, h("dl", { class: "ficha-s" }, [["Instalada", `Pupitre ${v.version}`], ["Puesta el", v.instalada ? cuando(v.instalada) : "No consta"], ["Guardadas para volver", v.anteriores.length ? v.anteriores.map((a) => `${a.version} (hasta el ${cuando(a.hasta)})`).join(", ") : "Ninguna"]]
    .map(([k, t]) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, t)))),
  u && !u.bien && h("p", { class: "nota mal" }, `El ${cuando(u.cuando)} se intentó pasar a la ${u.a} y se volvió atrás. ${u.motivo}`),
  h("details", {}, h("summary", {}, "Cómo actualizar"), h("p", {}, "Copia la versión nueva al servidor y ejecuta en una terminal, dentro de la carpeta del portal:"), h("p", {}, h("code", { class: "orden" }, "bash actualizar.sh carpeta-o-archivo-de-la-versión-nueva")),
    h("p", { class: "tenue" }, "Los escritorios no se apagan. Si la versión nueva no funciona, vuelve sola a esta con sus datos."), h("p", {}, "Para volver a la anterior a mano:"), h("p", {}, h("code", { class: "orden" }, "bash actualizar.sh --volver")),
    h("p", { class: "tenue" }, "Con contenedores: \"bash contenedores/actualizar.sh\" para actualizar y \"bash contenedores/actualizar.sh volver\" para volver."))));
}
ganchos.servidor.push(() => {
  if (!reloj && Date.now() - hora > 1000) reloj = setTimeout(leer, x ? 20000 : 0);
  if (!x) return [];
  const l = x.problemas.filter((p) => !AL_MOMENTO.includes(p.clave));
  return [l.length > 0 && apartado("c1", "Por arreglar", "Se mira cada minuto, aunque no haya nadie en esta página", null, h("ul", { class: "por-arreglar" }, l.map((p) => h("li", { class: "nota" + (p.nivel === "mal" ? " mal" : "") }, h("strong", {}, p.texto), h("span", {}, p.hacer, " ", enlace(p.clave)), h("small", {}, `Desde el ${cuando(p.desde)}`))))),
    comprobacion(), correo(), versiones()];
});
