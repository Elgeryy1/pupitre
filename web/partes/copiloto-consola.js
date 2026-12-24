// Conductor y copiloto en la consola. El servidor dice quién tiene el teclado; aquí solo se pinta y se pide.
import { cuidar, h } from "../nucleo.js";
import { icono } from "../dibujos.js";

const CADA = [["0", "Cuando queramos"], ["2", "Cada 2 minutos"], ["5", "Cada 5 minutos"], ["10", "Cada 10 minutos"]];
const elige = (valor, mas) => h("select", mas, CADA.map(([v, t]) => h("option", { value: v, selected: v === String(valor) }, t)));

export function chapas(s, chapa) {
  const p = s.pareja;
  if (!p) return [];
  if (p.papel === "fuera") return [chapa("personas", `Copiloto: ${p.copiloto}${p.aceptada ? "" : " (invitado)"}`)];
  if (!p.aceptada) return [chapa("personas", `Esperando a ${p.copiloto}…`)];
  const otro = p.papel === "dueno" ? p.copiloto : p.dueno;
  return [chapa(p.mando ? "puntero" : "ojo", p.mando ? "Tienes el teclado" : `Teclea ${otro}`, "viva"),
    ...(p.pide ? [chapa("mano", p.mando ? `${otro} pide el teclado` : "Has pedido el teclado", "viva")] : [])];
}

export function botones(c, s, orden) {
  const p = s.pareja;
  if (!p) return s.invitar ? [h("button", { onclick: () => invitar(c, orden) }, icono("personas"), "Copiloto")] : [];
  const haz = (que, cuerpo) => orden(`copiloto/${p.id}/${que}`, cuerpo);
  const boton = (t, que, mas = {}) => h("button", { onclick: () => haz(que), ...mas }, t);
  if (p.papel === "fuera") return [boton("Cortar copiloto", "cortar")];
  if (p.papel === "copiloto") return [p.mando ? boton("Devolver teclado", "ceder") : boton("Pedir teclado", "pedir", { "aria-pressed": String(p.pide) }), boton("Salir", "salir")];
  if (!p.aceptada) return [boton("Cancelar invitación", "cortar")];
  return [p.mando ? boton("Ceder teclado", "ceder", { "aria-pressed": String(p.pide) }) : boton("Recuperar teclado", "recuperar"), boton("Cortar", "cortar", { title: `Echar a ${p.copiloto}` }),
    elige(p.cada, { "aria-label": "Cambio de turno", class: "turnos", onchange: (ev) => haz("ritmo", { cada: +ev.target.value }) })];
}

async function invitar(c, orden) {
  let r;
  try { r = await c.api(`escritorios/${encodeURIComponent(c.id)}/copiloto`); } catch (e) { return c.decir(e.message); }
  const quien = h("select", { id: "copiloto-quien" }, r.companeros.map((q) => h("option", { value: q.id }, q.nombre))), cada = elige(0, { id: "copiloto-cada" }), no = r.motivo || !r.companeros.length && "No hay nadie más en tu clase.";
  const cerrar = h("button", { type: "button", class: "suave", onclick: () => d.close() }, no ? "Cerrar" : "Cancelar");
  const d = cuidar(h("dialog", { "aria-label": "Invitar a un copiloto" }, h("h2", {}, "Invitar a un copiloto"), no ? [h("p", {}, no), h("div", { class: "fila pie" }, cerrar)] :
    h("form", { onsubmit: async (ev) => { ev.preventDefault(); d.close(); await orden(`escritorios/${encodeURIComponent(c.id)}/copiloto`, { persona: +quien.value, cada: +cada.value }); } },
      h("p", {}, "Verá tu pantalla cuando acepte. El teclado y el ratón los tiene solo uno: tú, hasta que se los pases."),
      h("p", { class: "tenue" }, "Quien los tenga puede hacer dentro lo mismo que tú, también borrar archivos o apagar el escritorio. Puedes recuperarlos o cortar cuando quieras. Funciona solo en el navegador: con SPICE o RDP no se puede repartir."),
      h("label", { for: "copiloto-quien" }, "A quién"), quien, h("label", { for: "copiloto-cada" }, "Cambiar de turno"), cada,
      h("div", { class: "fila pie" }, cerrar, h("button", { type: "submit" }, "Invitar")))), () => c.rfb?.focus());
  document.body.append(d); d.showModal();
}
