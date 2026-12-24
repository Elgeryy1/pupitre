// La bandeja, los servicios y el parte de la guardia. Lo usan la vista del portal y el panel de al lado del escritorio.
import { h } from "../nucleo.js";

export const minutos = (s) => s < 60 ? "menos de 1 min" : `${Math.round(s / 60)} min`;
const PRIORIDAD = { alta: ["Prioridad alta", "error"], media: ["Prioridad media", "paso"], baja: ["Prioridad baja", ""] };
export const prioridad = (p) => h("span", { class: "chapa " + PRIORIDAD[p][1] }, PRIORIDAD[p][0]);

export const semaforo = (s) => {
  const [t, c, texto] = s.bien === true ? ["✓", "si", "En marcha"] : s.bien === false ? ["✗", "no", "Caído"] : ["?", "duda", "Sin datos"];
  return h("li", {}, h("span", { class: "senal-pp " + c, "aria-hidden": "true" }, t), h("span", { class: "hueco" }, h("strong", {}, s.nombre), ": ", texto),
    s.caido > 0 && h("span", { class: "tenue" }, `${minutos(s.caido)} caído`));
};
export const servicios = (l) => h("ul", { class: "criterios", "aria-label": "Servicios que se vigilan" }, l.map(semaforo));

export const reloj = (t) => t.estado === "terminado" ? "Turno terminado" : `${t.estado === "pausado" ? "En pausa. " : ""}Minuto ${Math.floor(t.corrido / 60)} de ${t.minutos}`;

function situacion(t, m) {
  if (m.resuelta != null) return h("span", { class: "chapa listo" }, m.comprobada ? "Resuelta y comprobada" : "Resuelta");
  if (m.marca === "resuelta") return h("span", { class: "chapa paso" }, "Comprobando si está resuelta");
  const queda = m.plazo * 60 - (t.corrido - m.entregada);
  return [h("span", { class: "chapa" }, m.marca === "curso" ? "En curso" : "Sin atender"), m.plazo > 0 && h("span", { class: queda < 0 ? "chapa error" : "tenue" }, queda < 0 ? "Fuera de plazo" : `Quedan ${minutos(queda)}`)];
}

const respuestas = (l) => l.length > 0 && h("ul", { class: "respuestas-gd" }, l.map(([, t]) => h("li", { class: "escrito" }, h("strong", {}, "Tú: "), t)));

// «borradores» guarda lo que se está escribiendo entre una actualización y la siguiente.
function mensaje(t, m, borradores, atender) {
  const clave = t.id + "/" + m.id, sigue = t.estado === "curso", hecha = m.resuelta != null;
  const caja = h("textarea", { id: "gd-" + clave, "data-k": "t" + clave, rows: 2, maxlength: 500, value: borradores.get(clave) || "", oninput: (ev) => borradores.set(clave, ev.target.value) });
  const boton = (texto, k, clase, marca) => h("button", { type: "button", class: clase, "data-k": k + clave, onclick: () => atender(t, m, { ...(marca === undefined ? {} : { marca }), respuesta: borradores.get(clave) || "" }, clave) }, texto);
  return h("article", { class: "caja mensaje-gd" + (hecha ? " hecha" : "") },
    h("div", { class: "fila" }, prioridad(m.prioridad), situacion(t, m)),
    h("h4", {}, m.asunto), h("div", { class: "tenue" }, `${m.quien || (m.de === "jefe" ? "Tu jefe" : "Un cliente")} · minuto ${Math.floor(m.entregada / 60)}`),
    h("p", { class: "escrito" }, m.texto), m.negada && h("p", { class: "nota", role: "alert" }, "Todavía no está resuelto. Revísalo."), respuestas(m.respuestas),
    sigue && h("div", {}, h("label", { for: "gd-" + clave }, "Tu respuesta"), caja,
      h("div", { class: "fila" }, boton("Responder", "r", "suave"), !hecha && m.marca !== "curso" && boton("En curso", "c", "suave", "curso"), !hecha && m.marca !== "resuelta" && boton("Resuelta", "s", null, "resuelta"))));
}

export function parte(p) {
  return h("div", { class: "parte-gd" },
    p.nota != null && h("p", { class: "nota guia" }, h("strong", {}, `Nota: ${p.nota.toLocaleString("es-ES")}. `), p.comentario),
    p.nota == null && p.comentario && h("p", { class: "nota guia escrito" }, p.comentario),
    h("p", {}, `Resueltas ${p.resueltas} de ${p.total}.`),
    h("ul", { class: "bloques-gd" }, p.incidencias.map((i) => h("li", {}, h("div", { class: "fila" }, prioridad(i.prioridad), h("strong", {}, i.asunto || "Avería sin aviso")),
      h("div", { class: "tenue" }, i.resuelta == null ? "Sin resolver." : `Resuelta en ${minutos(i.tarda)}${i.comprobada ? ", comprobada" : ", sin comprobar: es lo que marcó"}.`, i.en_plazo === true ? " Dentro de plazo." : i.en_plazo === false ? " Fuera de plazo." : ""),
      respuestas(i.respuestas)))),
    h("h4", {}, "Disponibilidad"), h("ul", { class: "criterios" }, p.servicios.map((s) => h("li", {}, h("span", { class: "hueco" }, s.nombre),
      h("span", { class: "tenue" }, s.disponible == null ? "Sin datos" : `${s.disponible} % (${minutos(s.caido)} caído de ${minutos(s.vigilado)} vigilados)`)))));
}

export function turno(t, borradores, atender) {
  return h("article", { class: "caja turno-gd" }, h("div", {}, h("h3", {}, t.empresa), h("div", { class: "tenue" }, `${t.titulo} · ${reloj(t)}`)),
    t.descripcion && h("p", { class: "escrito" }, t.descripcion), t.preparando && h("p", { class: "nota", role: "status" }, "Se está preparando tu equipo."),
    t.aviso && h("p", { class: "nota" }, t.aviso), t.parte ? parte(t.parte) : [h("h4", {}, "Servicios"), servicios(t.servicios), h("h4", {}, "Bandeja"),
      t.bandeja.length ? t.bandeja.map((m) => mensaje(t, m, borradores, atender)) : h("p", { class: "tenue" }, "Todavía no ha llegado nada.")]);
}
