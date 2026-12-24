// El menú de quien da clase o administra: pocas puertas y, dentro de cada una, lo demás con su título. El alumnado ve el suyo de siempre.
// Las direcciones no cambian: cada pantalla sigue siendo una vista con su nombre; aquí solo se dice por dónde se llega.
import { icono } from "../dibujos.js";
import { alMenos, cinta, ganchos, h, yo } from "../nucleo.js";
import { pendientes } from "./manual-primera.js";

// Sección -> apartados [título, [vista, para qué]]. Lo primero que tenga cada cual manda: quien administra encuentra «Personas» en Administración; el profesorado, en Clases.
const SECCIONES = {
  clases: [["En el aula", [["aula", "Las pantallas de la clase, en directo"], ["asistencia", "Quién ha entrado y cuándo"], ["entradas-clase", "SSH y webs de los escritorios"]]],
    ["Trabajo del alumnado", [["tareas", "Repartir archivos y recogerlos"], ["practicas", "Ejercicios que se corrigen solos"], ["entregas", "Máquinas y archivos entregados"], ["examenes", "Exámenes en un equipo vigilado"]]],
    ["Preparar", [["despliegues", "Los mismos escritorios para todo un grupo"], ["plantillas", "Los ordenadores modelo"], ["medios", "Discos de instalación"], ["redes", "Redes entre los escritorios"], ["moodle", "Cursos y notas de Moodle"]]],
    ["Alumnado", [["personas", "Cuentas, grupos y contraseñas"], ["claves", "Para que se apunten solos"], ["avisos", "Mensajes para la clase"], ["actividad", "Qué se ha hecho y cuándo"]]],
    ["Lo tuyo", [["almacenamiento", "Cuánto ocupa cada cosa"], ["papelera", "Recuperar lo eliminado"], ["api", "Claves para programas y asistentes"]]]],
  reservas: [["Reservas", [["reservas", "Apartar sitio para una hora"], ["horarios", "Cuándo se inicia y se para cada clase"]]]],
  administracion: [["Personas y acceso", [["personas", "Cuentas, grupos y cuotas"], ["claves", "Para que cada cual cree su cuenta"], ["acceso", "Correo, dirección y formas de entrar"], ["avisos", "Mensajes para quien entra"], ["actividad", "Qué se ha hecho y cuánto se usa"]]],
    ["Servidor", [["servidor", "Estado, límites, comprobación y versión"], ["apagado", "Parar solo lo que no se usa"]]],
    ["Discos y copias", [["almacenamiento", "Cuánto queda y en qué se va"], ["copias", "Guardar y recuperar el portal"], ["papelera", "Recuperar lo eliminado"]]],
    ["Conexiones", [["visores", "Formas de abrir los escritorios"], ["entradas", "Entrar por SSH y ver sus webs"], ["moodle", "Cursos y notas de Moodle"], ["api", "Claves para programas y asistentes"]]]],
};
const PUERTAS = ["portada", "", "clases", "reservas", "administracion"], PORTADAS = ["clases", "administracion"];
const hayPuertas = () => alMenos("docente");
const rolDe = { clases: "docente", reservas: "docente", administracion: "gestor" };
const suya = (s) => alMenos(rolDe[s]), enLista = (s, id) => SECCIONES[s].some(([, l]) => l.some(([v]) => v === id));
// En qué puerta está cada vista. Lo que aún no esté en la lista (una parte nueva) no se pierde: va a «Más».
export function lugar(id) {
  if (PUERTAS.includes(id) && id !== "reservas") return id;
  if (id === "ayuda") return id;
  return ["administracion", "clases", "reservas"].find((s) => suya(s) && enLista(s, id)) || (alMenos("gestor") ? "administracion" : "clases");
}
// Los apartados de una puerta con las vistas que esta persona ve ahora.
function apartados(s, vistas) {
  const de = (id) => vistas.find((v) => v.id === id && lugar(id) === s);
  const l = SECCIONES[s].map(([t, x]) => [t, x.map(([id, para]) => de(id) && [de(id), para]).filter(Boolean)]);
  const sueltas = vistas.filter((v) => !PUERTAS.includes(v.id) && v.id !== "ayuda" && lugar(v.id) === s && !enLista(s, v.id));
  return [...l, ["Más", sueltas.map((v) => [v, ""])]].filter(([, x]) => x.length);
}
const enlace = (v, donde, actual) => h("a", { href: "#" + v.id, title: v.titulo, "data-k": donde + v.id, "aria-current": actual }, icono(v.icono), h("span", {}, v.titulo));
// La barra lateral. «todas» son las vistas que ya puede ver, en su orden.
export function barra(todas, ruta, secciones) {
  if (!hayPuertas()) return secciones.map((s) => { const l = todas.filter((x) => x.seccion === s); return l.length > 0 && [s && h("div", { class: "seccion" }, s), l.map((x) => enlace(x, "nav-", x.id === ruta ? "page" : null))]; });
  return PUERTAS.map((id) => todas.find((v) => v.id === id)).filter(Boolean).map((v) => enlace(v, "nav-", v.id === ruta ? "page" : lugar(ruta) === lugar(v.id) ? "true" : null));
}
// Para el profesorado y administración, la ayuda va al pie: no es una puerta más.
export const ayudaAlPie = (ruta) => hayPuertas() && h("a", { class: "ayuda-lado", href: "#ayuda", "data-k": "nav-ayuda", title: "Ayuda", "aria-current": ruta === "ayuda" ? "page" : null }, icono("ayuda"), h("span", {}, "Ayuda"));
// Encima de cada pantalla de dentro: dónde está y lo que tiene al lado. No es un <nav> para no heredar el aspecto del menú.
export function migas(todas, ruta) {
  if (!hayPuertas() || PUERTAS.includes(ruta) && ruta !== "reservas" || ruta === "ayuda") return null;
  const s = lugar(ruta), grupo = apartados(s, todas).find(([, l]) => l.some(([v]) => v.id === ruta)), puerta = PORTADAS.includes(s) && todas.find((v) => v.id === s);
  if (!grupo || (!puerta && grupo[1].length < 2)) return null;
  return h("div", { class: "migas", role: "navigation", "aria-label": puerta ? `${puerta.titulo}: ${grupo[0]}` : grupo[0] },
    puerta && h("a", { class: "volver", href: "#" + puerta.id, "data-k": "miga-puerta" }, puerta.titulo), grupo[1].map(([v]) => h("a", { href: "#" + v.id, "data-k": "miga-" + v.id, "aria-current": v.id === ruta ? "page" : null }, v.titulo)));
}

let deVistas = () => [];
export const conVistas = (f) => { deVistas = f; };
function portada(s, titulo, sub) {
  return () => [cinta(titulo, sub), h("div", { class: "puertas" }, apartados(s, deVistas()).map(([t, l], i) => h("section", { "aria-labelledby": `${s}-${i}` }, h("h2", { id: `${s}-${i}` }, t),
    h("ul", {}, l.map(([v, para]) => h("li", {}, h("a", { href: "#" + v.id, "data-k": "ir-" + v.id }, icono(v.icono), h("span", {}, h("strong", {}, v.titulo), para && h("small", {}, para)))))))))];
}
const inicio = () => [cinta("Inicio", `Hola, ${yo.nombre.split(" ")[0]}`), pendientes() || h("p", { class: "cargando" }, "Cargando…")];

// Van detrás de «Escritorios» (orden 0), que sigue siendo donde acaba una dirección que no se conoce.
ganchos.vistas.push({ id: "portada", titulo: "Inicio", icono: "actividad", rol: "admin", seccion: "", orden: 1, ver: inicio },
  { id: "clases", titulo: "Clases", icono: "clase", rol: "docente", seccion: "", orden: 2, ver: portada("clases", "Clases", "Todo lo de tus grupos") },
  { id: "administracion", titulo: "Administración", icono: "escudo", rol: "gestor", seccion: "", orden: 3, ver: portada("administracion", "Administración", "Cuentas, servidor, copias y conexiones") });
