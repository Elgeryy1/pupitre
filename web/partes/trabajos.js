import { alMenos, api, avisar, cinta, cuadro, cuando, ganchos, h, intentar, pintar, vacio } from "../nucleo.js";
// Lo que se le ha pedido al servidor y cómo va, y el puesto en la cola de lo que aún espera.
let x = null, copia = null, reloj = 0, visto = "";
const aqui = () => location.hash.slice(1).split("/")[0] === "trabajos";

async function leer() {
  clearTimeout(reloj); reloj = 0;
  if (!aqui()) return;
  try {
    x = await api("trabajos");
    // La copia de seguridad en marcha lleva la cuenta de lo que va: es el único progreso que se puede medir.
    copia = alMenos("admin") ? (await api("copias").catch(() => null))?.trabajo : null;
    const activo = copia || x.trabajos.some((t) => t.estado === "marcha" || t.estado === "espera"), nuevo = JSON.stringify([x.trabajos, copia]);
    if (activo || nuevo !== visto) { visto = nuevo; pintar(true); }
    if (aqui()) reloj = setTimeout(leer, activo ? 2000 : 5000);
  } catch (e) { if (!x) avisar(e.message, true); reloj = setTimeout(leer, 5000); }
}

const ESTADOS = { espera: ["En espera", "paso"], marcha: ["En marcha", "paso"], hecho: ["Hecho", "listo"], fallo: ["Ha fallado", "error"], cancelado: ["Cancelado", ""], perdido: ["Interrumpido", "error"] };
const chapa = (e) => h("span", { class: "chapa " + ESTADOS[e][1] }, ESTADOS[e][0]);
const rato = (s) => s < 90 ? `${Math.max(0, Math.round(s))} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`;
const mandar = (t, que, bien) => intentar(() => api(`trabajos/${t.id}/${que}`, "POST"), bien).then(leer);

function tiempo(t) {
  if (t.estado === "espera") return `Esperando ${rato(x.ahora - t.creado)}`;
  if (t.estado === "marcha") return `Lleva ${rato(x.ahora - t.empezado)}`;
  return h("span", {}, cuando(t.fin), t.empezado && t.fin ? h("div", { class: "tenue" }, `Ha tardado ${rato(t.fin - t.empezado)}`) : null);
}
const fila = (t) => [
  h("div", {}, h("strong", {}, t.que), h("div", { class: "tenue" }, t.mio ? t.nombre : `${t.nombre} · ${t.dueno_nombre}`)),
  h("div", {}, chapa(t.estado), t.puesto ? h("div", { class: "tenue" }, `Vas el ${t.puesto}.º`) : null, t.texto ? h("div", { class: "tenue" }, t.texto) : null, t.porque ? h("div", { class: "tenue" }, t.porque) : null),
  tiempo(t),
  h("div", { class: "fila" },
    t.cancelar && h("button", { class: "suave", "data-k": "tc" + t.id, "aria-label": `Cancelar: ${t.que} de ${t.nombre}`, onclick: () => mandar(t, "cancelar", "Cancelado.") }, "Cancelar"),
    t.reintentar && h("button", { class: "suave", "data-k": "tr" + t.id, "aria-label": `Reintentar: ${t.que} de ${t.nombre}`, onclick: () => mandar(t, "reintentar", "Pedido otra vez.") }, "Reintentar")),
];

// El progreso solo se enseña cuando hay una cuenta de verdad. Si no, «En marcha».
const deCopia = () => copia && h("div", { class: "caja", role: "status" }, h("strong", {}, "Copia de seguridad"), h("p", { class: "tenue" }, copia.texto),
  copia.total > 0 ? h("progress", { max: copia.total, value: copia.hecho, "aria-label": "Progreso de la copia" }) : chapa("marcha"));

// En el móvil cada trabajo va uno debajo de otro: con un porqué largo, en columnas no se lee y los botones quedan fuera.
const apilada = (c) => (c.classList.add("apilada"), c);

function ver() {
  if (!reloj) reloj = setTimeout(leer, 0);
  const cabeza = cinta("Trabajos", "Lo que se está haciendo, lo que espera y cómo ha acabado");
  if (!x) return [cabeza, h("p", { class: "tenue" }, "Cargando…")];
  return [cabeza, deCopia(), x.trabajos.length ? apilada(cuadro(["Trabajo", "Estado", "Tiempo", "Acciones"], x.trabajos.map(fila)))
    : !copia && vacio("No hay nada pendiente", "Aquí aparece lo que pidas: iniciar, parar, restaurar o guardar.")];
}

ganchos.vistas.push({ id: "trabajos", titulo: "Trabajos", ver, icono: "reloj", rol: "alumno", seccion: "", orden: 7, al_entrar: () => { x = null; visto = ""; leer(); } });
// En la tarjeta y en la tabla del escritorio que espera. No dice quién va delante.
ganchos.chapas.push((e) => e.cola ? h("span", { class: "chapa paso" }, `Vas el ${e.cola}.º`) : []);
