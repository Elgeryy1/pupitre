// Escritorios que nadie usa: administración los ve y decide; a su dueño se le avisa antes de tirarlos.
import { api, avisar, boton, cinta, datos, ganchos, h, intentar, pedir, pintar, vacio, yo } from "../nucleo.js";

const DIAS = [30, 90, 180, 365, 730];
const plazo = (d) => d % 365 ? `${d} días` : d === 365 ? "1 año" : `${d / 365} años`;
const peso = (b) => b >= 2 ** 30 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.ceil(b / 2 ** 20).toLocaleString("es-ES") + " MB";
const dia = (t) => new Date(t * 1000).toLocaleDateString("es-ES");
const varios = (l) => `${l.length} ${l.length === 1 ? "escritorio" : "escritorios"} (${peso(l.reduce((n, e) => n + e.ocupa, 0))})`;

let info = null, mal = "", hora = 0, pidiendo = false, elegido = 0, falta = false;   // falta: este portal no lo tiene
const aqui = () => location.hash.slice(1).split("/")[0] === "desuso";
async function cargar() {
  if (pidiendo) return;
  pidiendo = true;
  const antes = JSON.stringify([info && { ...info, ahora: 0 }, mal]);
  try { info = await api("desuso"); mal = ""; } catch (e) { mal = e.message; falta = !info; }
  hora = Date.now(); pidiendo = false;
  if (datos && antes !== JSON.stringify([info && { ...info, ahora: 0 }, mal])) pintar(true);
}
ganchos.datos.push(() => { if (yo.rol === "admin" && !falta && (!info || aqui() && Date.now() - hora > 10000)) cargar(); });
ganchos.salir.push(() => { info = null; falta = false; elegido = 0; });

const sinUso = (dias) => info.lista.filter((e) => e.ultimo < info.ahora - dias * 86400);
function ajustar() {
  const a = info.ajustes, dias = elegido || a.dias, tocan = sinUso(dias).filter((e) => !e.protegido);
  pedir(a.activo ? "Cambiar la limpieza" : "Activar la limpieza",
    `Ahora serían ${varios(tocan)}. A cada dueño se le avisa con una fecha; pasada, su escritorio se manda a la papelera y deja de verlo entre los suyos. ` +
    "Sus archivos no se borran y se puede recuperar, pero quien vacíe la papelera lo borra del todo. Usarlo o pulsar «Lo sigo necesitando» lo salva." +
    (info.correo ? "" : " No hay correo configurado: el aviso solo se verá al entrar en el portal."),
    [["dias", "Sin usar desde hace (días)", { type: "number", min: 30, max: 1095, value: String(dias) }],
      ["aviso", "Días de aviso antes de tirarlo", { type: "number", min: 7, max: 90, value: String(a.aviso) }],
      ["tope", "Como mucho, escritorios al día", { type: "number", min: 1, max: 50, value: String(a.tope) }]],
    a.activo ? "Guardar" : "Activar", async (v) => {
      await api("desuso", "POST", { activo: true, dias: +v.dias, aviso: +v.aviso, tope: +v.tope });
      elegido = 0; await cargar();
    });
}
const apagar = () => intentar(async () => { const a = info.ajustes; await api("desuso", "POST", { ...a, activo: false }); await cargar(); }, "Desactivada. Se han retirado los avisos.");
const proteger = (e) => intentar(async () => { await api("desuso/proteger", "POST", { id: e.id, si: !e.protegido }); await cargar(); });

function ver() {
  const cabeza = cinta("Sin usar", "Escritorios que nadie usa desde hace tiempo");
  if (!info) { cargar(); return [cabeza, h("p", { class: mal ? "nota mal" : "cargando" }, mal || "Cargando…")]; }
  const a = info.ajustes, dias = elegido || a.dias, l = sinUso(dias).sort((x, y) => x.ultimo - y.ultimo);
  return [cabeza,
    info.atrasado && h("p", { class: "nota mal", role: "alert" }, "El reloj del servidor marca antes que la última vez: no se avisa ni se tira nada. Pon bien la hora."),
    mal && h("p", { class: "nota mal" }, mal),
    h("div", { class: "util con-texto" },
      h("p", { class: "tenue" }, a.activo ? `Activa: tras ${plazo(a.dias)} sin usar se avisa y, ${a.aviso} días después, van a la papelera. Como mucho ${a.tope} al día.` : "Desactivada: no se avisa a nadie ni se toca nada."),
      boton("ajustes", a.activo ? "Cambiar" : "Activar", a.activo ? "suave" : null, ajustar, { "data-k": "desuso-ajustes" }),
      a.activo && h("button", { class: "suave", "data-k": "desuso-no", onclick: apagar }, "Desactivar")),
    h("div", { class: "util" }, h("label", { for: "desuso-dias" }, "Ver los que no se usan desde hace"),
      h("select", { id: "desuso-dias", "data-k": "desuso-dias", onchange: (ev) => { elegido = +ev.target.value; pintar(true); } },
        [...new Set([...DIAS, a.dias, dias])].sort((x, y) => x - y).map((d) => h("option", { value: String(d), selected: d === dias }, plazo(d))))),
    l.length ? h("p", {}, h("strong", {}, varios(l))) : vacio("No hay ninguno", "Todos los que están parados se han usado en ese tiempo, o no se pueden tocar."),
    l.length > 0 && h("ul", { class: "desuso" }, l.map((e) => h("li", { class: "caja" },
      h("div", {}, h("strong", {}, e.nombre), h("div", { class: "tenue" }, `${e.dueno} · usado el ${dia(e.ultimo)} · ${peso(e.ocupa)}`)),
      h("span", {}, e.protegido ? "Nada: está protegido" : e.fecha ? `A la papelera a partir del ${dia(e.fecha)}` : a.activo && e.ultimo < info.ahora - a.dias * 86400 ? "Se avisará" : "Nada por ahora"),
      h("button", { class: "suave", "data-k": "desuso-p" + e.id, "aria-label": `${e.protegido ? "Dejar de proteger" : "Proteger"} «${e.nombre}» de ${e.dueno}`, onclick: () => proteger(e) }, e.protegido ? "Dejar de proteger" : "Proteger")))),
    h("p", { class: "tenue" }, "No salen los encendidos o suspendidos, los de una clase, examen, entrega o reserva, los compartidos, los de cuentas desactivadas, las plantillas ni aquellos de los que depende otro."),
    info.sin_datos > 0 && h("p", { class: "tenue" }, `De ${info.sin_datos} no consta cuándo se usaron por última vez: no se tocan.`)];
}
ganchos.vistas.push({ id: "desuso", titulo: "Sin usar", icono: "reloj", rol: "admin", seccion: "Gestión", orden: 65, si: () => !!info, ver, al_entrar: () => { elegido = 0; hora = 0; } });

// En la tarjeta de su dueño.
export function avisoDesuso(e) {
  if (!e.desuso) return null;
  return h("div", { class: "nota apaga" }, h("span", {}, `Hace tiempo que no lo usas. A partir del ${dia(e.desuso)} irá a la papelera; se podrá recuperar.`),
    h("button", { class: "suave", "data-k": "necesito" + e.id, onclick: () => intentar(async () => { await api(`equipos/${e.id}/necesito`, "POST"); delete e.desuso; hora = 0; avisar("Se queda donde está."); }) }, "Lo sigo necesitando"));
}
