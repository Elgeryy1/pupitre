import { api, avisar, boton, compartir, datos, dialogo, h, intentar, pedir, yo } from "../nucleo.js";
// Redes del centro: las crea administración, y las usa aquel con quien las comparta. Van dentro de la vista de redes.
const cual = (puente, vlan) => `Puente ${puente}` + (vlan ? `, VLAN ${vlan}` : "");
export const chapasCentro = (r) => [h("span", { class: "chapa" }, r.puente ? cual(r.puente, r.vlan) : "Aislada"), r.compartida && h("span", { class: "chapa" + (r.compartida.length ? "" : " paso") }, r.compartida.length ? "Compartida" : "Sin compartir")];
export const compartirCentro = (r, leer) => compartir(`Quién puede usar «${r.nombre}»`, r.compartida, async (con) => {
  const x = await api(`redes/${r.id}/compartir`, "POST", { con });
  if (x.pierden) avisar(`${x.pierden === 1 ? "1 escritorio dejará de tenerla al volver a iniciarse. Se ha avisado a su dueño." : `${x.pierden} escritorios dejarán de tenerla al volver a iniciarse. Se ha avisado a sus dueños.`}`, true);
  leer();
});
const texto = ["nombre", "Nombre", { maxlength: 40 }], detalle = (v = "") => ["detalle", "Descripción", { maxlength: 140, required: false, value: v }];
export const camposCentro = (r) => [[texto[0], texto[1], { ...texto[2], value: r.nombre }], detalle(r.detalle)];

async function nueva(leer) {
  let x; try { x = await api("redes-puentes"); } catch (e) { return avisar(e.message, true); }
  const tipos = [["aislada", "Aislada: solo entre los escritorios que la usen"], ...x.permitidos.filter((p) => p.esta).map((p) => [`${p.vlan}/${p.puente}`, cual(p.puente, p.vlan)])];
  pedir("Nueva red del centro", "Después eliges con quién se comparte. Una red aislada no llega al servidor, al portal ni a otras redes.", [texto, detalle(),
    ["tipo", "Clase de red", { opciones: tipos, ayuda: "Para unirla a la red del centro, permite antes un puente en «Puentes»." }],
    ["rango", "Rango de direcciones", { required: false, placeholder: "Automático" }], ["dhcp", "Dar direcciones automáticamente", { type: "checkbox", checked: true }]], "Crear red", async (v) => {
    const [vlan, ...puente] = v.tipo.split("/"), r = await api("redes", "POST", { ...v, centro: true, ...(v.tipo === "aislada" ? {} : { tipo: "puente", puente: puente.join("/"), vlan: +vlan }) });
    await leer(); const n = { id: r.id, nombre: v.nombre, compartida: [] }; setTimeout(() => compartirCentro(n, leer), 0);
  });
  // Lo que solo tiene sentido en una aislada se quita de en medio al elegir un puente.
  const tipo = document.getElementById("c-tipo"), suyos = [document.getElementById("c-rango").parentElement, tipo.form.elements.dhcp.closest("label")];
  tipo.onchange = () => suyos.forEach((e) => { e.hidden = tipo.value !== "aislada"; });
}

async function puentes() {
  let x; try { x = await api("redes-puentes"); } catch (e) { return avisar(e.message, true); }
  const aviso = "lleva la red del propio servidor: quien use una red unida a él llegará también al servidor.";
  const d = dialogo("Puentes permitidos", h("p", { class: "tenue" }, "Son los puentes del servidor que se pueden usar en una red del centro. Pupitre no los crea ni los cambia."),
    x.permitidos.length > 0 && h("ul", { class: "lista-puentes" }, x.permitidos.map((p) => h("li", {}, h("div", {}, h("strong", {}, cual(p.puente, p.vlan)), h("small", { class: "tenue" }, !p.esta ? "No está en el servidor." : p.redes.length ? `Lo usa: ${p.redes.join(", ")}` : "Sin redes."), p.servidor && h("small", { class: "tenue" }, `Ojo: ${aviso}`)),
      h("button", { class: "suave", "aria-label": `Quitar ${cual(p.puente, p.vlan)}`, onclick: () => intentar(() => api("redes-puentes", "POST", { puente: p.puente, vlan: p.vlan, quitar: true }), "Ya no está permitido.").then(() => { d.close(); puentes(); }) }, "Quitar")))),
    x.hay.length ? h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"), h("button", { onclick: () => { d.close(); permitir(x.hay, aviso); } }, "Permitir un puente"))
      : [h("p", { class: "nota" }, "El servidor no tiene ningún puente que se pueda usar. Se crean en su sistema."), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar"))]);
}
const permitir = (hay, aviso) => pedir("Permitir un puente", hay.filter((p) => p.servidor).map((p) => `Ojo: ${p.nombre} ${aviso}`).join(" ") || null, [["puente", "Puente", { opciones: hay.map((p) => [p.nombre, p.nombre + (p.servidor ? " (red del servidor)" : "")]) }],
  ["vlan", "VLAN", { type: "number", min: 1, max: 4094, required: false, placeholder: "Sin etiqueta", ayuda: "Solo en puentes que filtran VLAN." }]], "Permitir", async (v) => { await api("redes-puentes", "POST", v); avisar("Permitido."); setTimeout(puentes, 0); });

// El apartado de la vista: lista las que ya pinta la vista de redes y, para administración, cómo crear más.
export function apartadoCentro(tarjetas, leer) {
  const admin = yo.rol === "admin";
  if (!admin && !tarjetas.length) return [];
  return [h("div", { class: "util centro-redes" }, h("h2", {}, "Redes del centro"), h("span", { class: "hueco" }), admin && boton("enlace", "Puentes", "suave", puentes), admin && boton("mas", "Nueva red del centro", "suave", () => nueva(leer))),
    tarjetas.length ? h("div", { class: "redes-p" }, tarjetas) : h("p", { class: "tenue" }, "Redes con nombre que compartes con quien quieras: aisladas o unidas a un puente o VLAN del servidor.")];
}
// En los formularios y el menú de una plantilla.
export const delCentro = () => (datos.redes_usables || []).filter((r) => r.centro);
export function campoPlantilla(p) {
  const l = delCentro(), ya = String(datos.redes_plantillas?.[p.id] ?? "");
  // Sin cambiarla no se manda: puede llevar una que quien edita no ve.
  return { campos: l.length ? [["red", "Red del centro de sus escritorios", { opciones: [["", "Ninguna"], ...l.map((r) => [String(r.id), r.nombre])], value: ya }]] : [], envio: (d) => d.red === ya ? { ...d, red: undefined } : d };
}
