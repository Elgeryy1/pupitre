// Suspender: se guarda lo abierto y el escritorio deja de gastar memoria.
import { api, avisar, confirmar, dialogo, ganchos, h, intentar } from "../nucleo.js";

async function suspender(e) {
  let r;
  try { r = await api(`escritorios/${e.id}/suspender`); } catch (err) { return avisar(err.message, true); }
  if (r.motivo) {
    const d = dialogo("No se puede suspender", h("p", {}, r.motivo), h("p", { class: "tenue" }, "Puedes pararlo como siempre, guardando antes tu trabajo."),
      h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
    return;
  }
  confirmar(`Suspender «${e.nombre}»`, `Se guarda lo que hay abierto y el escritorio deja de gastar memoria. Al iniciarlo sigue donde estaba. Ocupa hasta ${r.gb} GB de disco. Las conexiones abiertas con otros sitios, como descargas o videollamadas, se cortarán.`,
    "Suspender", () => intentar(() => api(`escritorios/${e.id}/suspender`, "POST")));
}
const PIERDE = "Se pierde lo que quedó abierto sin guardar. Los archivos ya guardados se conservan.";
export const descartar = (e) => confirmar("Descartar lo abierto", PIERDE, "Descartar", () => intentar(() => api(`escritorios/${e.id}/descartar`, "POST")));
export const arrancarDeCero = (e) => confirmar("Arrancar normal", PIERDE, "Descartar e iniciar", () => intentar(async () => { await api(`escritorios/${e.id}/descartar`, "POST"); await api(`escritorios/${e.id}/encender`, "POST"); }));

ganchos.opciones.push((e) => e.estado === "listo" && !e.limitado ? [["Suspender", () => suspender(e)]] : e.estado === "suspendido" ? [["Descartar lo abierto", () => descartar(e), 1]] : []);
ganchos.informacion.push((e) => e.suspendido ? h("p", { class: "tenue" }, `Lo abierto está guardado y ocupa ${(e.suspendido.bytes / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 })} GB.`) : null);
