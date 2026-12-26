import { api, avisar, dialogo, formulario, h, refrescar } from "../nucleo.js";
// Asistente para guardar las copias de seguridad en un NAS, otro equipo o un disco externo. El portal enseña las órdenes; las ejecuta quien administra.
const tam = (b) => (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: b < 10 * 2 ** 30 ? 1 : 0 }) + " GB";
export const donde = (s) => ({
  red: `Las copias se guardan en otro equipo${s.equipo ? ` (${s.equipo})` : ""}.`,
  otro: "Las copias se guardan en otro disco de este mismo equipo. Si se estropea un disco, el otro se salva. Contra un robo o un incendio, guárdalas en otro equipo.",
  mismo: "Las copias están en el mismo disco que los escritorios: si se rompe ese disco, se pierden las dos cosas. Guárdalas en otro equipo.",
  memoria: "La carpeta de las copias está en la memoria del servidor y se borra al apagarlo.",
  desconocido: "No se ha podido saber en qué disco está la carpeta de las copias. Asegúrate de que no es el de los escritorios.",
}[s.donde]);
const FORMAS = [["smb", "Un NAS o un equipo con Windows", "Lo normal: una carpeta compartida con usuario y contraseña."], ["nfs", "Un NAS por NFS", "Solo si ya usas NFS en el centro."],
  ["disco", "Un disco externo", "Conectado por USB a este servidor."], ["ya", "Ya tengo la carpeta conectada", "Escribe dónde está y la probamos."]];

export function otroEquipo(r) {
  const cuerpo = h("div", { class: "fuera" }), d = dialogo("Guardar las copias en otro equipo", cuerpo);
  const pon = (...x) => { cuerpo.replaceChildren(...x.flat().filter(Boolean)); cuerpo.querySelector("input,select,button")?.focus(); };
  const volver = (f, texto = "Atrás") => h("button", { type: "button", class: "suave", onclick: f }, texto);

  function elegir() {
    pon(h("p", { class: "tenue" }, "Así, si el servidor se estropea o lo roban, las copias se salvan. ¿Dónde las quieres guardar?"),
      h("div", { class: "formas" }, FORMAS.map(([id, t, x]) => h("button", { class: "suave forma", onclick: () => id === "ya" ? probar(r.ajustes.carpeta) : detalles(id) }, h("strong", {}, t), h("span", { class: "tenue" }, x)))),
      h("div", { class: "fila pie" }, volver(() => d.close(), "Cancelar")));
  }
  async function detalles(tipo) {
    let campos;
    if (tipo === "disco") {
      let l; try { l = await api("copias/discos"); } catch (e) { return avisar(e.message, true); }
      if (!l.length) return pon(h("p", { class: "nota" }, "No hay ningún disco que se pueda usar. Conéctalo por USB y espera unos segundos. Si no sale, puede que no tenga formato o que ya esté en uso."),
        h("div", { class: "fila pie" }, volver(elegir), h("button", { onclick: () => detalles(tipo) }, "Volver a mirar")));
      campos = [["disco", "Disco", { opciones: l.map((x) => [x.id, `${x.nombre}, ${tam(x.tam)}`]), ayuda: "Lo que ya tenga dentro no se borra." }]];
    } else {
      campos = [["equipo", "Nombre o dirección del NAS", { placeholder: "192.168.1.20", spellcheck: "false", autocapitalize: "off" }],
        ["compartida", "Carpeta compartida", { placeholder: tipo === "nfs" ? "volume1/copias" : "copias", spellcheck: "false", ayuda: "Créala antes en el NAS, solo para esto" + (tipo === "nfs" ? ", y permite que este servidor escriba en ella." : ", con un usuario que pueda escribir en ella.") }]];
    }
    pon(formulario(campos, "Ver los pasos", async (v) => pasos(tipo, await api("copias/orden", "POST", { ...v, tipo })), volver(elegir)));
  }
  function pasos(tipo, x) {
    const copiar = (t) => navigator.clipboard && h("button", { type: "button", class: "suave", onclick: () => navigator.clipboard.writeText(t).then(() => avisar("Copiada."), () => avisar("Selecciónala y cópiala a mano.", true)) }, "Copiar");
    pon(h("p", { class: "tenue" }, "Abre una terminal en el servidor y ejecuta estas órdenes, de una en una. Pide la contraseña del servidor porque cambian el sistema: por eso no las ejecuta el portal."),
      h("ol", { class: "pasos-c" }, x.pasos.map((p) => h("li", {}, h("p", {}, p.texto), h("code", { class: "orden" }, p.orden), copiar(p.orden)))),
      h("div", { class: "fila pie" }, volver(() => detalles(tipo)), h("button", { onclick: () => probar(x.carpeta, () => pasos(tipo, x)) }, "Ya está, probar la carpeta")));
  }
  function probar(carpeta, atras = elegir) {
    const sale = h("div", { "aria-live": "polite" });
    const f = formulario([["carpeta", "Carpeta en este servidor", { value: carpeta || "/mnt/pupitre-copias", spellcheck: "false" }]], "Probar", async (v) => {
      sale.replaceChildren(h("p", { class: "tenue" }, "Probando…"));
      let x; try { x = await api("copias/mirar", "POST", v); } catch (e) { sale.replaceChildren(); throw e; }
      const caben = x.ocupa > 0 ? Math.floor(x.libre / x.ocupa) : 0, bien = x.donde === "red" || x.donde === "otro";
      sale.replaceChildren(h("p", { class: "nota " + (bien ? "guia" : x.donde === "memoria" ? "mal" : "") }, donde(x)), ...[
        x.donde === "mismo" && h("p", {}, "Si esperabas ver aquí tu NAS o tu disco externo, es que no está conectado. Repite los pasos."),
        !x.escribe && h("p", { class: "nota mal" }, "El portal no puede escribir en esa carpeta. Da permiso de escritura al usuario del NAS o repite el último paso."),
        x.escribe && h("p", {}, `Quedan ${tam(x.libre)}. Una copia entera ocupa unos ${tam(x.ocupa)}: `, caben > 100 ? "sobra sitio." : caben ? `${caben === 1 ? "cabe 1" : `caben unas ${caben}`}. Las siguientes suelen ocupar menos, porque lo que no cambia no se repite.` : "no cabe ninguna."),
        x.vale && h("div", { class: "fila pie" }, h("button", { onclick: (ev) => usar(ev.target, x) }, x.donde === "mismo" ? "Usarla de todos modos" : "Guardar aquí las copias"))].filter(Boolean));
    }, volver(atras));
    pon(f, sale);
  }
  async function usar(b, x) {
    b.disabled = true; const { activa, cada, dia, hora, conservar } = r.ajustes;
    try { await api("copias/ajustes", "POST", { activa: true, cada, dia, hora, conservar, carpeta: x.carpeta, estrenar: true }); } catch (e) { b.disabled = false; return avisar(e.message, true); }
    pon(h("p", { class: "nota guia" }, `Listo. Las copias se harán ${cada === "dia" ? "cada día" : "cada semana"} a las ${hora} en ${x.carpeta}.`), !activa && h("p", {}, "Las copias automáticas estaban desactivadas y se han activado."),
      h("p", { class: "tenue" }, "Las que ya tenías siguen en la carpeta de antes. Si la carpeta nueva se desconecta, el portal lo avisa y no copia nada en el disco del servidor."),
      h("div", { class: "fila pie" }, volver(() => d.close(), "Cerrar"), h("button", { onclick: async () => { try { await api("copias", "POST"); avisar("Copia en marcha."); } catch (e) { avisar(e.message, true); } d.close(); refrescar(); } }, "Hacer una copia ahora")));
    refrescar();
  }
  elegir();
}
