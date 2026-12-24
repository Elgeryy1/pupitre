// Gráficas que se ceden enteras. Van dentro de «Servidor».
import { api, avisar, compartir, cuadro, datos, ganchos, h, pintar } from "../nucleo.js";
let x = null, pidiendo = false;
async function leer() {
  if (pidiendo) return; pidiendo = true;
  try { const [g, r] = await Promise.all([api("graficas"), api("recursos")]); x = { tarjetas: g.tarjetas, recurso: r.recursos.find((y) => y.id === "tarjeta") }; pintar(true); }
  catch (e) { avisar(e.message, true); }
  pidiendo = false;
}
const conQuien = (l) => !l.length ? "Solo administración" : l.map((y) => y.con === "todos" ? "todo el mundo" : y.con === "rol" ? { alumno: "alumnado", docente: "docentes", gestor: "gestión", admin: "administración" }[y.valor] : y.con === "persona" ? datos.personas.find((p) => p.id === +y.valor)?.nombre || "una persona" : y.con === "categoria" ? datos.categorias.find((c) => c.id === y.valor)?.nombre || y.valor : y.valor.split("/").pop()).join(", ");
const elegir = () => { const r = x.recurso; compartir("Quién puede usar las gráficas", r.compartida, async (con) => { await api("recursos/tarjeta", "POST", { nombre: r.nombre, detalle: r.detalle, obligatoria: !!r.obligatoria, activo: !!r.activo, con }); await leer(); }); };
function ver() {
  if (!x) { leer(); return h("p", { class: "cargando" }, "Cargando…"); }
  const hay = x.tarjetas.some((t) => !t.motivo);
  return h("section", { class: "grupo c2 graficas-c" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Gráficas"), h("span", { class: "tenue" }, "Una tarjeta entera para un escritorio. Solo las apartadas al encender el servidor")), h("button", { class: "suave", onclick: leer }, "Volver a mirar")),
    x.tarjetas.length ? cuadro(["Tarjeta", "¿Se puede ceder?", "Ahora"], x.tarjetas.map((t) => [h("div", {}, h("strong", {}, t.nombre), t.van.length > 1 && h("div", { class: "tenue" }, `Van juntas: ${t.van.join(", ")}`)),
      h("div", {}, h("span", { class: "chapa" + (t.motivo ? " paso" : " listo") }, t.motivo ? "No" : "Sí"), t.motivo && h("div", { class: "tenue" }, t.motivo)),
      t.escritorio ? `La tiene «${t.escritorio}», de ${t.de}` : t.motivo ? "–" : "Libre"])) : h("p", { class: "tenue" }, "Este servidor no tiene ninguna tarjeta gráfica a la vista."),
    h("div", { class: "fila" }, x.recurso && h("span", { class: "tenue" }, `Las usa: ${conQuien(x.recurso.compartida)}.`), x.recurso && h("button", { class: "suave", onclick: elegir }, "Elegir quién"), (!hay || x.tarjetas.some((t) => t.motivo)) && h("a", { href: "#ayuda/grafica" }, "Cómo apartar una tarjeta")));
}
// Se vuelve a mirar cada vez que se entra en «Servidor».
addEventListener("hashchange", () => { x = null; });
ganchos.servidor.push(ver);
