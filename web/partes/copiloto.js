// Conductor y copiloto en el portal: la invitación, las etiquetas y el corte.
import { api, confirmar, datos, ganchos, h, intentar, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";

const abrir = (x) => { location.href = "/consola?id=" + encodeURIComponent(x.escritorio); };
const haz = (x, que, bien) => intentar(() => api(`copiloto/${x.id}/${que}`, "POST"), bien);
ganchos.encima.push(() => (datos?.copiloto || []).map((x) => h("div", { class: "nota guia franjas", role: "status" }, icono("personas"),
  h("span", { class: "hueco" }, x.aceptada ? `Eres copiloto de ${x.dueno} en «${x.nombre}».` : `${x.dueno} te invita a su escritorio «${x.nombre}» como copiloto.`),
  h("button", { class: "suave", onclick: () => haz(x, "salir") }, x.aceptada ? "Salir" : "No, gracias"),
  h("button", { onclick: async () => { if (x.aceptada || await haz(x, "aceptar")) abrir(x); } }, x.aceptada ? "Entrar" : "Aceptar"))));
ganchos.chapas.push((e) => e.copiloto ? [h("span", { class: "chapa", title: e.copiloto.aceptada ? "Hay dos personas en este escritorio" : "Aún no ha contestado" }, icono("personas"), `Copiloto: ${e.copiloto.copiloto}`)] : []);
ganchos.opciones.push((e) => e.copiloto ? [["Cortar al copiloto", () => haz(e.copiloto, "cortar", "Copiloto cortado.")]] : []);

export function permiso(d) {
  const poner = (si) => intentar(() => api(`despliegues/${d.id}/copiloto`, "POST", { permitir: si }), si ? "Ya pueden invitar a un copiloto." : "Copiloto desactivado.");
  if (d.copiloto) return ["Quitar el copiloto", () => poner(false)];
  return ["Permitir copiloto", () => confirmar("Permitir copiloto", "Cada persona podrá invitar a alguien de su clase a su escritorio de este despliegue, en el navegador y por turnos. Lo verás en cada escritorio y podrás cortarlo. Nunca durante un examen.", "Permitir", () => poner(true))];
}
export const marca = (e) => yo && e.copiloto ? h("span", { class: "chapa", title: e.copiloto.copiloto }, "Copiloto") : null;
