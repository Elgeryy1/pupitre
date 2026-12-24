// Lo que pasará al borrar algo, contado por el servidor, y la confirmación que lo enseña.
import { h, api, avisar, dialogo } from "../nucleo.js";

const COSAS = {
  cuenta: ["cuenta", "cuentas"], plantilla: ["plantilla", "plantillas"], escritorio: ["escritorio", "escritorios"], punto: ["punto de recuperación", "puntos de recuperación"], tirado: ["escritorio de la papelera", "escritorios de la papelera"],
  medio: ["medio", "medios"], despliegue: ["despliegue", "despliegues"], tarea: ["tarea", "tareas"], practica: ["práctica", "prácticas"],
  reparto: ["práctica repartida", "prácticas repartidas"], resultado: ["corrección", "correcciones"], nota: ["nota publicada", "notas publicadas"], propuesta: ["propuesta", "propuestas"],
  examen: ["examen", "exámenes"], grabacion: ["grabación de examen", "grabaciones de examen"], recogida: ["recogida de máquinas", "recogidas de máquinas"], entrega: ["máquina entregada", "máquinas entregadas"],
  red: ["red", "redes"], horario: ["horario", "horarios"], reserva: ["reserva", "reservas"], docente: ["docente", "docentes"], compartido: ["cosa", "cosas"],
};
const FRASES = [["siempre", "Se pierde para siempre"], ["papelera", "Va a la papelera"], ["pasa_a", "Pasa"], ["pasa", "Pasa a ser tuyo"], ["sin_cuenta", "Se conserva, ya sin cuenta"],
  ["sin_grupo", "Se queda sin grupo"], ["pierde", "Deja de llevarlo"], ["sin_compartir", "Deja de compartirse con el grupo"], ["sin_plantilla", "Se queda sin plantilla para escritorios nuevos"],
  ["desconecta", "Se le quita a"], ["queda", "Se queda, con sus notas"]];
const CAMBIADO = "Ha cambiado lo que se va a borrar";

// Con un portal que no sepa contarlo se queda el texto de siempre.
export const loQueSeBorra = (orden, datos = {}) => api("efecto", "POST", { orden, datos }).catch(() => null);
export const visto = (ruta, e) => e ? `${ruta}?visto=${e.huella}` : ruta;
export const cambiado = (x) => x.message.startsWith(CAMBIADO);

const hasta = (horas) => new Date(Date.now() + horas * 36e5).toLocaleString("es-ES", { day: "numeric", month: "long", ...(horas < 48 ? { hour: "2-digit", minute: "2-digit" } : {}) });
function cosa({ que, n, nombres }) {
  const resto = n - nombres.length, lista = nombres.map((x) => `«${x}»`).join(", ");
  return `${n} ${(COSAS[que] || [que, que])[n === 1 ? 0 : 1]}${nombres.length ? ` (${lista}${resto ? ` y ${resto} más` : ""})` : ""}`;
}
export function loQuePasa(e) {
  if (!e) return null;
  const orden = Object.keys(COSAS), grupos = FRASES.flatMap(([a, frase]) => [...new Set(e.lineas.filter((l) => l.a === a).map((l) => l.horas))].map((horas) => [
    a === "pasa_a" ? `Pasa a ${e.destino}` : horas ? `${frase}, hasta el ${hasta(horas)}` : frase, e.lineas.filter((l) => l.a === a && l.horas === horas).sort((x, y) => orden.indexOf(x.que) - orden.indexOf(y.que))]));
  return h("div", { class: "efecto" }, grupos.map(([frase, l]) => h("p", {}, h("strong", {}, frase + ": "), l.map(cosa).join(", ") + ".")),
    e.personas > 1 && h("p", { class: "tenue" }, `Afecta a ${e.personas} personas.`));
}
// `antes`: el texto si no se puede calcular. `nota`: lo que acompaña a las cifras. `hacer` recibe la ruta que borra.
export async function confirmarBorrado(titulo, orden, datos, [antes, nota], boton, hacer) {
  const e = await loQueSeBorra(orden, datos), hay = e?.lineas.length;
  const d = dialogo(titulo, hay ? loQuePasa(e) : h("p", {}, antes), hay ? nota && h("p", { class: "tenue" }, nota) : null,
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { class: "fuerte", onclick: async () => {
      d.close();
      try { await hacer(visto(orden, e)); } catch (x) { avisar(x.message, true); if (cambiado(x)) confirmarBorrado(titulo, orden, datos, [antes, nota], boton, hacer); }
    } }, boton)));
}
