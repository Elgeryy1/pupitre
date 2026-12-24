import { api, cuando, dialogo, ganchos, h } from "../nucleo.js";
// «¿Qué ha cambiado?»: lo que tiene un escritorio de distinto de su plantilla. Los nombres los pone quien usa ese escritorio:
// entran siempre como texto.
const tam = (b) => b < 1024 ? `${b} B` : b < 1048576 ? `${Math.round(b / 1024)} KB` : `${(b / 1048576).toLocaleString("es-ES", { maximumFractionDigits: 1 })} MB`;
const espera = () => new Promise((r) => setTimeout(r, 1500));

/** Pide hasta que haya respuesta o se cierre. */
async function pide(ruta, cuerpo, d) {
  for (let n = 0; n < 300 && d.isConnected; n++) {
    const r = await api(ruta, "POST", cuerpo);
    if (r.estado !== "mirando") return r;
    cuerpo = { ...cuerpo, otra: false };
    await espera();
  }
  throw new Error("Está tardando demasiado. Vuelve a abrirlo en un rato.");
}

function diferencias(e, ruta, d) {
  const caja = h("div", { class: "cambiado-diff", hidden: true, "aria-live": "polite" });
  const b = h("button", { class: "suave", "aria-expanded": "false", "aria-label": "Ver los cambios de " + ruta, onclick: async () => {
    const abrir = caja.hidden;
    caja.hidden = !abrir; b.setAttribute("aria-expanded", String(abrir)); b.textContent = abrir ? "Ocultar los cambios" : "Ver los cambios";
    if (!abrir || caja.childElementCount) return;
    caja.replaceChildren(h("p", { class: "cargando" }, "Leyendo el archivo…"));
    try {
      const r = await pide(`escritorios/${e.id}/cambios/archivo`, { ruta }, d);
      if (r.estado === "fallo") throw new Error(r.error);
      caja.replaceChildren(r.lineas.length
        ? h("pre", { tabindex: "0", role: "region", "aria-label": "Líneas cambiadas de " + ruta }, r.lineas.map((l) => h("span", { class: l[0] === "+" ? "pone" : l[0] === "-" ? "quita" : "" }, l)))
        : h("p", { class: "tenue" }, "El texto es el mismo que en la plantilla."));
    } catch (x) { caja.replaceChildren(h("p", { class: "nota mal" }, x.message)); caja.hidden = false; setTimeout(() => caja.replaceChildren(), 8000); }
  } }, "Ver los cambios");
  return [b, caja];
}

const grupo = (e, g, d) => h("details", {}, h("summary", {}, `${g.titulo} (${g.cortado ? "al menos " : ""}${g.total})`),
  h("ul", {}, g.items.map((x) => h("li", {}, h("strong", {}, x.nombre), " ",
    h("span", { class: "tenue" }, [x.detalle, x.bytes != null && tam(x.bytes), x.fecha && cuando(x.fecha)].filter(Boolean).join(" · ")),
    x.diff && diferencias(e, x.nombre, d)))),
  g.total > g.items.length && h("p", { class: "tenue" }, `y ${g.total - g.items.length} más.`));

function informe(e, r, d, pinta) {
  const otra = h("button", { class: "suave", onclick: () => pinta({ otra: true }) }, "Volver a mirar");
  const referencia = r.puede_guardar_foto && h("button", { class: "suave", onclick: () => pinta({}, true) }, r.foto ? "Volver a guardar la referencia" : "Guardar como referencia de la plantilla");
  const pie = h("div", { class: "fila pie" }, referencia, otra, h("button", { onclick: () => d.close() }, "Cerrar"));
  if (r.estado === "fallo") return [h("p", { class: "nota mal", role: "alert" }, r.error), pie];
  return [h("p", { class: "cambiado-resumen" }, r.resumen),
    !r.foto && h("p", { class: "nota" }, `No hay foto de la plantilla «${r.plantilla}», así que no se sabe qué traía. `,
      r.puede_guardar_foto ? "Si no has cambiado nada en este escritorio, puedes guardarlo como referencia."
        : "Quien da clase puede guardarla: que cree un escritorio con ella, lo inicie y, sin tocarlo, abra aquí mismo «¿Qué ha cambiado?»."),
    r.foto && h("p", { class: "tenue" }, `Comparado con la plantilla «${r.plantilla}», foto del ${cuando(r.foto)}. Mirado el ${cuando(r.cuando)}.`),
    r.sin_comparar.length > 0 && h("p", { class: "tenue" }, `No se ha podido comparar: ${r.sin_comparar.join(", ")}.`),
    r.grupos.map((g) => grupo(e, g, d)),
    h("p", { class: "nota guia" }, "Esto lo cuenta el propio escritorio. Quien tenga permisos de administrador dentro puede falsearlo: sirve de ayuda, no de prueba."),
    pie];
}

export function verCambios(e) {
  const cuerpo = h("div", { class: "cambiado" });
  const d = dialogo(`¿Qué ha cambiado en «${e.nombre}»?`, cuerpo);
  const pinta = async (datos, foto) => {
    cuerpo.replaceChildren(h("p", { class: "cargando", role: "status" }, foto ? "Guardando la referencia. Puede tardar unos minutos." : "Mirando el escritorio. Puede tardar un par de minutos. Puedes cerrar y volver luego."));
    try {
      if (foto) await api(`escritorios/${e.id}/cambios/foto`, "POST");
      const r = await pide(`escritorios/${e.id}/cambios`, datos, d);
      cuerpo.replaceChildren(...informe(e, r, d, pinta).flat(2).filter(Boolean));
    } catch (x) {
      cuerpo.replaceChildren(h("p", { class: "nota mal", role: "alert" }, x.message), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
    }
  };
  pinta({});
}

ganchos.opciones.push((e) => e.estado === "listo" && !String(e.so || "").startsWith("win") ? [["¿Qué ha cambiado?", () => verCambios(e)]] : []);
