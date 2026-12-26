import { api, boton, cinta, confirmar, datos, ganchos, h, intentar, pintar, vacio, yo } from "../nucleo.js";
import { abrir } from "../app.js";
import { num, puntos, senal } from "./practica.js";
// Taller de averías: se elige un escritorio propio, se estropea, se arregla y se comprueba. El resultado solo vive en esta página.

let averias = null, fallo = "", elegido = "", mirado = "", puesta = null, resultado = null, ocupado = "";
const aqui = () => location.hash.slice(1).split("/")[0] === "taller";
const mios = () => datos.escritorios.filter((e) => e.dueno === yo.id && !e.windows && !e.edita);
const actual = () => { const l = mios(); return l.find((e) => e.id === elegido) || l.find((e) => e.estado === "listo") || l[0]; };
const ruta = (a, e, que = "") => `taller/${a.id}/${e.id}${que}`;

async function cargar() {
  if (!yo || !datos?.taller || !aqui()) return;
  try { averias ||= (await api("taller")).averias; } catch (x) { fallo = x.message; return pintar(true); }
  const e = actual(), a = averias[0], cual = e?.estado === "listo" ? e.id : "";
  if (cual === mirado || ocupado) return;
  mirado = cual; puesta = null; resultado = null; fallo = "";
  if (cual) try { const r = await api(ruta(a, e)); if (mirado === cual) puesta = r.puesta; } catch (x) { if (mirado === cual) fallo = x.message; }
  pintar(true);
}
ganchos.datos.push(cargar);
const deNuevo = () => { mirado = null; fallo = ""; cargar(); };

async function hacer(que, f, bien) {
  ocupado = que; pintar(true);
  await intentar(async () => { try { await f(); } finally { ocupado = ""; } }, bien);
  pintar(true);
}
const crear = (a, e) => hacer("crear", async () => { await api(ruta(a, e, "/empezar"), "POST"); puesta = true; resultado = null; }, "La avería está puesta. A por ella.");
const comprobar = (a, e) => hacer("comprobar", async () => { resultado = null; resultado = await api(ruta(a, e, "/comprobar"), "POST"); });
const quitar = (a, e) => hacer("quitar", async () => { await api(ruta(a, e), "DELETE"); puesta = false; resultado = null; }, "La avería se ha quitado.");
const SE_VA = "Se borra lo que hayas hecho en este ejercicio y se cierra el programa que use el puerto 8085. El resto del escritorio no se toca.";

function estado(a, e) {
  if (e.estado !== "listo") return h("p", { class: "nota" }, "Inicia este escritorio y espera a que esté listo.");
  if (fallo) return h("div", {}, h("p", { class: "nota mal", role: "alert" }, fallo), h("button", { class: "suave", onclick: deNuevo }, "Volver a mirar"));
  if (puesta === null) return h("p", { class: "tenue", role: "status" }, "Mirando el escritorio…");
  const mas = { disabled: !!ocupado };
  return h("div", { class: "fila" }, !puesta ? h("button", { ...mas, "data-k": "taller-crear", onclick: () => crear(a, e) }, ocupado ? "Un momento…" : "Crear la avería") : [
    h("button", { ...mas, "data-k": "taller-comprobar", onclick: () => comprobar(a, e) }, ocupado === "comprobar" ? "Comprobando…" : "Comprobar"),
    boton("abrir", "Abrir", "suave", () => abrir(e), mas),
    boton("repite", "Empezar de nuevo", "suave", () => confirmar("Empezar de nuevo", SE_VA + " La avería vuelve a estar como al principio.", "Empezar de nuevo", () => crear(a, e)), mas),
    boton("papelera", "Quitar la avería", "suave", () => confirmar("Quitar la avería", SE_VA, "Quitar la avería", () => quitar(a, e)), mas)]);
}
function nota(r) {
  return h("div", { class: "nota guia", role: "status" }, h("p", {}, h("strong", {}, r.arreglada ? "Arreglado. " : "Todavía no. "), `Nota propuesta: ${num(r.propuesta)} de 10.`),
    h("p", {}, "No se guarda ni se envía. La nota de verdad la decide tu docente."), r.dudas > 0 && h("p", {}, "Lo que lleva «?» no se ha podido mirar. Espera un momento y repite."));
}
function ficha(a) {
  const l = mios(), e = actual(), r = resultado && new Map(resultado.criterios.map((c) => [c.id, c]));
  return h("article", { class: "caja practica" }, h("h2", {}, a.titulo), h("p", { class: "escrito" }, a.enunciado),
    h("div", {}, h("label", { for: "taller-cual" }, "Escritorio"), h("select", { id: "taller-cual", "data-k": "taller-cual", disabled: !!ocupado, onchange: (ev) => { elegido = ev.target.value; deNuevo(); } }, l.map((x) => h("option", { value: x.id, selected: x.id === e.id }, x.nombre)))),
    estado(a, e), resultado && nota(resultado),
    h("div", {}, h("h3", {}, "Qué se comprueba"), h("ul", { class: "criterios" }, a.criterios.map((c) => { const x = r?.get(c.id); return h("li", {}, x ? senal(x.pasa, x.dice) : h("span", { class: "senal-pp", "aria-hidden": "true" }, "·"),
      h("span", { class: "hueco" }, c.texto, x?.pista && h("span", { class: "pista" }, "Pista: " + x.pista)), h("span", { class: "tenue" }, puntos(c.puntos))); }))));
}
function ver() {
  const arriba = cinta("Taller de averías", "Estropea un escritorio tuyo, encuentra el fallo y arréglalo");
  if (!averias) return [arriba, h("p", { class: fallo ? "nota mal" : "tenue", role: "status" }, fallo || "Cargando…")];
  return [arriba, mios().length ? averias.map(ficha) : vacio("No tienes ningún escritorio con Linux", "Crea uno o pídeselo a tu docente. Cuando lo tengas, vuelve aquí.")];
}
ganchos.vistas.push({ id: "taller", titulo: "Averías", ver, si: () => datos?.taller, icono: "ajustes", rol: "alumno", seccion: "", orden: 7, al_entrar: deNuevo });
