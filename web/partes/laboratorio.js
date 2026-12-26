// Borradores de práctica que ha preparado un asistente: verlos, aprobarlos, cambiarlos o descartarlos.
import { api, confirmar, cuando, dialogo, h, intentar, consultar } from "../nucleo.js";
import { puntos, senal } from "./practica.js";

export const cargarBorradores = async () => (await api("laboratorio")).borradores.filter((x) => x.pendiente);

const estado = (x) => x.validando ? ["paso", "Validando…"] : x.validada ? ["listo", "Validada"] : x.vigente ? ["error", "La validación no ha salido bien"] : ["paso", "Sin validar"];
const chapa = (x) => { const [clase, texto] = estado(x); return h("span", { class: "chapa " + clase }, texto); };
const GUION = { romper: "Cómo se estropea", puesta: "Cómo se ve si está estropeada", arreglar: "La solución", medias: "El arreglo a medias", limpiar: "Cómo se limpia" };
const PASADA = { maquina: "La que se reparte", rota: "La copia, estropeada", resuelta: "Con la solución", medias: "A medias" };

// La tabla de las pasadas: una columna por cada vez que se ha comprobado.
function resultado(x) {
  const v = x.validacion;
  if (!v) return h("p", { class: "tenue" }, x.validando ? "El portal lo está comprobando. Tarda unos minutos." : "Todavía no se ha validado. Pídeselo a tu asistente.");
  const de = (p, id) => p.criterios.find((c) => c.id === id);
  return h("div", {}, !x.vigente && h("p", { class: "nota" }, "Algo ha cambiado desde que se comprobó (los criterios, los guiones o la máquina): hay que volver a validarlo."),
    v.aviso && h("p", { class: "nota mal" }, v.aviso),
    v.pasadas.length > 0 && h("div", { class: "tabla clase-pp" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Criterio"), v.pasadas.map((p) => h("th", { class: "c" }, PASADA[p.nombre] || p.nombre)))),
      h("tbody", {}, x.criterios.map((c, n) => h("tr", {}, h("td", { class: "persona" }, `${n + 1}. ${c.texto}`), v.pasadas.map((p) => {
        const r = de(p, c.id);
        return h("td", { class: "c" }, r ? [senal(r.pasa, r.dice), r.espera !== null && r.pasa !== r.espera && h("div", { class: "pista" }, "No debía")] : "–");
      })))))),
    h("p", { class: "tenue" }, `Comprobado por el portal: ${cuando(v.cuando)}. Estropeada tienen que fallar ${x.fallan.join(", ")}; con la solución tienen que pasar todos; a medias tiene que fallar ${x.medias_fallan.join(", ")}.`));
}

async function ver(id, { editar, recargar }) {
  const x = await consultar(() => api("laboratorio/" + id)); if (!x) return;
  const hacer = async (ruta, metodo, bien) => { d.close(); await intentar(() => api(ruta, metodo), bien); recargar(); };
  const d = dialogo(x.titulo,
    h("p", {}, chapa(x), " ", h("span", { class: "tenue" }, `La ha preparado un asistente${x.clave ? ` (clave «${x.clave}»)` : ""} el ${cuando(x.creado)}. No llega al alumnado hasta que la apruebes y la repartas.`)),
    h("h3", {}, "Lo que lee el alumnado"), h("p", { class: "escrito" }, x.enunciado),
    h("h3", {}, "Qué se comprueba"), h("ol", {}, x.criterios.map((c) => h("li", {}, h("strong", {}, c.texto), " ", h("span", { class: "tenue" }, puntos(c.puntos)),
      c.comprobacion.tipo === "orden" && h("details", {}, h("summary", {}, "Ver la orden"), h("code", { class: "salida orden-ver" }, c.comprobacion.orden))))),
    h("h3", {}, `Qué se rompe en «${x.escritorio_nombre || "un escritorio que ya no está"}»`), h("p", { class: "tenue" }, "Estos guiones se ejecutan con todos los permisos: léelos. El alumnado no los ve."),
    Object.entries(GUION).map(([k, titulo]) => h("details", {}, h("summary", {}, titulo), h("pre", { class: "salida", tabindex: 0 }, x.guiones[k]))),
    h("h3", {}, "Resultado de la validación"), resultado(x),
    h("div", { class: "fila pie" },
      h("button", { class: "peligro", onclick: () => confirmar(`Descartar «${x.titulo}»`, "Se borra el borrador. Los escritorios se quedan como están.", "Descartar", () => hacer("practicas/" + id, "DELETE", "Descartada.")) }, "Descartar"),
      h("button", { class: "suave", disabled: x.validando, onclick: () => { d.close(); editar(id); } }, "Cambiar"),
      x.copia && h("button", { class: "suave", disabled: x.validando, onclick: () => hacer(`laboratorio/${id}/validar`, "POST", "Validando. Tarda unos minutos.") }, "Volver a validar"),
      h("button", { disabled: !x.validada || x.validando, onclick: () => hacer(`laboratorio/${id}/aprobar`, "POST", "Aprobada. Se está guardando su plantilla; después, repártela.") }, "Aprobar")));
  d.classList.add("ancho", "borrador");
}

export const borradores = (lista, acciones) => lista?.length > 0 && [h("h2", { class: "titulo-pp" }, "Borradores de tu asistente"),
  h("div", { class: "rejilla practicas" }, lista.map((x) => h("div", { class: "caja practica" }, h("div", { class: "fila" }, h("strong", {}, x.titulo), chapa(x)),
    h("p", { class: "tenue" }, [x.averia && `Avería: ${x.averia}`, x.aprobado && "La plantilla no se ha guardado: revísala y apruébala otra vez", cuando(x.creado)].filter(Boolean).join(" · ")),
    h("div", { class: "fila" }, h("button", { onclick: () => ver(x.id, acciones) }, "Revisar")))))];
