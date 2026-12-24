import { api, gb, h, pintar } from "../nucleo.js";
// «¿Cabe la clase de mañana?»: la cuenta la hace el portal; aquí solo se pinta.
let dia = "", dato = null, fallo = "", pedido = "", cuando = 0;
export const olvidar = () => { cuando = 0; };
const dos = (n) => String(n).padStart(2, "0"), fecha = (d) => `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}`;
const reloj = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
const ESTADO = { si: ["listo", "Cabe"], quiza: ["paso", "Puede que no quepa"], no: ["error", "No cabe"] };

async function cargar() {
  const clave = dia;
  if (pedido === clave && Date.now() - cuando < 30000) return;
  pedido = clave; cuando = Date.now();
  try { const r = await api("reservas/cabe" + (clave ? "?dia=" + clave : "")); if (pedido === clave) { dato = r; fallo = ""; pintar(true); } } catch (e) { if (pedido === clave) { fallo = e.message; dato = null; pintar(true); } }
}
const partes = (x) => [x.reservado && `${gb(x.reservado)} reservados`, x.programado && `${gb(x.programado)} más que inicia un horario`, x.posible && `hasta ${gb(x.posible)} más si se encienden todos`].filter(Boolean).join(", ");
function tramo(t, capacidad) {
  const [clase, texto] = ESTADO[t.cabe], medianoche = new Date(t.hasta * 1000).getHours() === 0 && new Date(t.hasta * 1000).getMinutes() === 0;
  return h("li", {}, h("div", { class: "cabe-cual" }, h("strong", {}, `${reloj(t.desde)}–${medianoche ? "24:00" : reloj(t.hasta)}`), h("span", { class: "chapa " + clase }, t.falta ? `${texto}: faltan ${gb(t.falta)}` : texto),
    h("span", { class: "tenue" }, `${gb(t.seguro)}${t.total > t.seguro ? ` (hasta ${gb(t.total)})` : ""} de ${gb(capacidad)}`)),
  h("ul", {}, t.clases.map((x) => h("li", {}, h("strong", {}, x.nombre), x.mia && [" ", h("span", { class: "chapa" }, "Tuya")], ` ${partes(x)}`)),
    t.otras.map((x) => h("li", { class: "tenue" }, "Otra clase: ", partes(x)))));
}

export function cabe() {
  cargar();
  const hoy = new Date(), manana = new Date(hoy); manana.setDate(hoy.getDate() + 1);
  const valor = dia || fecha(manana), mal = dato?.tramos.filter((t) => t.cabe !== "si") || [];
  return h("section", { class: "caja cabe", "aria-labelledby": "cabe-titulo" },
    h("div", { class: "cabe-cabeza" }, h("h2", { id: "cabe-titulo" }, !dia || dia === fecha(manana) ? "¿Cabe la clase de mañana?" : "¿Cabe la clase?"),
      h("input", { type: "date", "aria-label": "Día que quieres mirar", "data-k": "cabe-dia", value: valor, min: fecha(hoy), onchange: (ev) => { const v = ev.target.value; if (!v || v < fecha(hoy)) return; dia = v; dato = null; fallo = ""; pintar(true); } })),
    fallo ? h("p", { class: "nota mal", role: "alert" }, fallo) : !dato ? h("p", { class: "cargando" }, "Calculando…") : [
      h("p", { class: "cabe-resumen" + (mal.some((t) => t.cabe === "no") ? " nota mal" : mal.length ? " nota" : ""), role: "status" }, dato.resumen),
      dato.topes.map((t) => h("p", { class: "nota" }, t)),
      dato.tramos.length > 0 && h("details", { class: "mas", "data-k": "cabe-detalle" }, h("summary", {}, `Ver por horas (${dato.tramos.length === 1 ? "1 tramo" : dato.tramos.length + " tramos"})`), h("ol", {}, dato.tramos.map((t) => tramo(t, dato.capacidad))),
        h("p", { class: "tenue" }, "Cuenta las reservas, los horarios y los despliegues de los grupos con reserva. No sabe quién encenderá un escritorio por su cuenta."))]);
}
