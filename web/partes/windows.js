// Windows: controladores que pone administración, el CD de preparación y en qué punto está cada escritorio.
import { api, avisar, boton, datos, ganchos, h, intentar, refrescar, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";

let subiendo = false;
const quieto = (e) => ["apagado", "error"].includes(e.estado);

async function subir(archivo) {
  subiendo = true; refrescar();
  try {
    const r = await fetch("/api/windows/controladores", { method: "PUT", body: archivo }), d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || "No se ha podido subir.");
    avisar("El CD «Preparar este Windows» ya está listo.");
  } catch (e) { avisar(e.message, true); }
  subiendo = false; refrescar();
}

// En «Medios», mientras falten. Se hace una sola vez en cada servidor.
ganchos.encima.push(() => {
  const w = datos?.windows;
  if (!w || w.cd || yo.rol !== "admin" || location.hash.slice(1).split("/")[0] !== "medios") return [];
  const archivo = h("input", { type: "file", accept: ".exe", "aria-label": "Archivo de controladores", hidden: true, onchange: () => { const x = archivo.files[0]; archivo.value = ""; if (x) subir(x); } }), espera = w.bajando || subiendo;
  return [h("section", { class: "caja win-falta" }, h("div", { class: "win-ico" }, icono("ventana")), h("div", {},
    h("strong", {}, "Para usar Windows faltan sus controladores"),
    h("p", { class: "tenue" }, `Con ellos el portal prepara un CD que deja cada Windows rápido y con portapapeles, archivos, tareas y plantillas. Son del proyecto virtio-win, de Fedora: software libre, unos 31 MB. Solo hay que hacerlo una vez.`),
    w.fallo && h("p", { class: "nota mal", role: "alert" }, w.fallo),
    h("div", { class: "fila" }, h("button", { disabled: espera, onclick: () => intentar(() => api("windows/controladores", "POST")) }, espera ? "Preparando el CD…" : "Descargarlos"),
      h("button", { class: "suave", disabled: espera, onclick: () => archivo.click() }, "Subir el archivo"), archivo),
    h("p", { class: "tenue corto" }, `Si el servidor no tiene internet, descarga «${w.archivo}» ${w.version} de la página de virtio-win y súbelo.`)))];
});

ganchos.chapas.push((e) => e.windows && !e.windows.preparado && e.editable ? [h("span", { class: "chapa", title: "Falta usar el CD «Preparar este Windows»" }, "Sin preparar")] : []);
ganchos.opciones.push((e) => e.windows && !e.windows.preparado && !e.windows.cd && !e.limitado && e.editable && datos.windows.cd
  ? [["Conectar el CD de preparación", () => quieto(e) ? intentar(async () => { await api(`windows/${e.id}/cd`, "POST"); avisar("Conectado. Inicia el escritorio y abre el CD."); }) : avisar("Para el escritorio antes de conectar el CD.", true)]] : []);
ganchos.informacion.push((e) => e.windows ? [h("dl", { class: "mas-datos" }, h("div", { class: "dato" }, h("dt", {}, "Windows"), h("dd", {}, e.windows.preparado ? "Preparado: con agente y controladores rápidos" : "Sin preparar. Sin eso no hay portapapeles, archivos ni plantillas")))] : []);
