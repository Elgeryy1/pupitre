import { cuando, h } from "../nucleo.js";
// La tarea vista por el alumnado: en su página y en la consola, que no puede cargar app.js.
export const cuantos = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;
export const corta = (t) => new Date(t * 1000).toLocaleString("es-ES", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
export const vencida = (t) => t.limite && t.limite * 1000 < Date.now();

export function tareaAlumno(t, entregar) {
  const enCurso = ["pendiente", "copiando"].includes(t.entrega), hecho = !!t.entrega_cuando, cerrada = vencida(t) && hecho, falta = t.limite && !vencida(t) && !hecho ? (t.limite - Date.now() / 1000) / 3600 : null;
  return h("article", { class: "caja tarea", "data-id": t.id }, h("div", { class: "entre" }, h("h3", {}, t.titulo), t.recoge ? h("span", { class: "chapa " + (hecho ? "listo" : vencida(t) ? "error" : "paso") }, hecho ? "Entregada" : vencida(t) ? "Plazo terminado" : "Por entregar") : h("span", { class: "chapa" }, "Archivos")),
    t.detalle && h("p", {}, t.detalle), h("p", { class: "tenue" }, t.reparto === "hecho" ? `En tu escritorio, carpeta «${t.carpeta}»${t.recoge ? ". Guarda tu trabajo en «Entregar»." : "."}` : t.reparto === "error" ? "No ha podido llegar a tu escritorio. Avisa a tu docente." : "Llegará a tu escritorio cuando lo inicies."),
    t.limite && h("p", { class: falta != null && falta < 24 ? "apura" : "tenue" }, (vencida(t) ? "El plazo terminó el " : "Hasta el ") + corta(t.limite)), t.entrega_cuando && h("p", { class: "tenue" }, `${t.entrega_por === "alumno" ? "Entregaste" : "Se recogieron"} ${cuantos(t.n, "archivo", "archivos")} el ${cuando(t.entrega_cuando)}.`), t.entrega_aviso && h("p", { class: "nota" + (t.entrega === "error" ? " mal" : "") }, t.entrega_aviso),
    t.recoge && t.reparto === "hecho" && !cerrada && h("button", { class: hecho ? "suave" : null, disabled: enCurso, onclick: () => entregar(t) }, enCurso ? "Entregando…" : hecho ? "Volver a entregar" : "Entregar"));
}
