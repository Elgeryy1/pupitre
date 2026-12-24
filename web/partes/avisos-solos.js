// Avisos que salen solos: papelera, cuota y cuentas de administración nuevas. Se pintan como los demás avisos.
import { api, datos, ganchos, h, intentar } from "../nucleo.js";
import { nota } from "./acceso.js";

const correo = (recibe) => h("p", { class: "tenue" }, recibe ? "También te llega por correo. " : "No te llega por correo. ",
  h("button", { type: "button", class: "enlace", onclick: () => intentar(() => api("avisos/solos/correo", "POST", { recibe: !recibe })) }, recibe ? "Dejar de recibirlo" : "Recibirlo"));

ganchos.encima.push(() => {
  const l = (datos.solos || []).map((a) => nota(a, () => intentar(() => api(`avisos/solos/${a.id}/visto`, "POST"))));
  return l.length && datos.solos_correo !== undefined ? [...l, correo(datos.solos_correo)] : l;
});
