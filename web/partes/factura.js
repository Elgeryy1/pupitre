import { alMenos, api, avisar, boton, dialogo, h, pedir } from "../nucleo.js";
// La factura de mentira: lo que habrían costado los escritorios. Las cuentas las hace el servidor; aquí solo se enseñan.
const num = (x, min = 0, max = 2) => x.toLocaleString("es-ES", { minimumFractionDigits: min, maximumFractionDigits: max, useGrouping: "always" });
const euros = (centimos) => num(centimos / 100, 2) + " €";
const precio = (milesimas) => num(milesimas / 1000, 3, 3) + " €";
const energia = (wh) => num(wh / 1000, 0, 2) + " kWh";
const nombres = (l) => l.map((x) => `«${x}»`).join(", ");
const dia = (d) => d.toLocaleDateString("sv-SE"), legible = (s) => s.split("-").reverse().join("/");

const PERIODOS = [["mes", "Este mes"], ["anterior", "El mes pasado"], ["30", "Los últimos 30 días"], ["otro", "Elegir fechas"]];
function fechas(cual) {
  const hoy = new Date(), a = hoy.getFullYear(), m = hoy.getMonth();
  if (cual === "anterior") return { desde: dia(new Date(a, m - 1, 1)), hasta: dia(new Date(a, m, 0)) };
  if (cual === "30") return { desde: dia(new Date(a, m, hoy.getDate() - 29)), hasta: dia(hoy) };
  return { desde: dia(new Date(a, m, 1)), hasta: dia(hoy) };
}

const UNIDAD = { cpu: "Procesadores", ram: "Memoria", disco: "Disco" };
function cuenta(l) {
  if (l.que === "disco") return `${num(l.gb)} GB × ${num(l.dias / 100, 2)} días × ${precio(l.precio)}`;
  const cuanto = l.que === "cpu" ? `${l.cpu} ${l.cpu === 1 ? "procesador" : "procesadores"}` : `${num(l.mib / 1024, 0, 3)} GB`;
  return `${num(l.horas / 100, 2)} h × ${cuanto} × ${precio(l.precio)}`;
}
const SIN_DISCO = {
  eliminado: "Ya está eliminado: no se guarda su tamaño de disco, así que el disco no se cuenta.",
  ajeno: "Ahora es de otra persona, o no alcanzas a verlo: el disco no se cuenta aquí.",
  "no consta": "No consta el tamaño de su disco, así que no se cuenta.",
};
function tarjeta(e) {
  return h("section", { class: "caja escritorio-fa" },
    h("div", { class: "entre" }, h("h3", {}, e.titulo), h("strong", {}, euros(e.centimos))),
    h("p", { class: "chapas-fa" }, e.encendido && h("span", { class: "chapa listo" }, "Sigue encendido: cuenta hasta ahora"),
      e.eliminado && h("span", { class: "chapa" }, "Eliminado"), e.papelera && h("span", { class: "chapa paso" }, "En la papelera: el disco sigue contando")),
    h("ul", {}, e.lineas.map((l) => h("li", {}, h("span", { class: "que" }, UNIDAD[l.que]), h("span", { class: "cuenta-fa" }, cuenta(l)), h("span", { class: "importe" }, euros(l.centimos))))),
    !e.horas && h("p", { class: "tenue" }, "No hay horas encendido apuntadas en estas fechas."),
    e.sin_disco && h("p", { class: "tenue" }, SIN_DISCO[e.sin_disco]),
    e.horas > 0 && h("p", { class: "tenue" }, `Energía estimada: ${energia(e.wh)}. No se cobra aparte.`));
}
function consejo(r) {
  const c = r.consejo, l = [];
  if (c.encendidos.length) l.push(h("p", {}, `${c.encendidos.length === 1 ? "Sigue encendido" : "Siguen encendidos"} ${nombres(c.encendidos)}. Cada hora así suma ${precio(c.milesimas_hora)}, y 12 horas más serían ${euros(Math.round(c.milesimas_hora * 12 / 10))}. Si no se está usando, conviene pararlo.`));
  if (c.largos && c.ahorro) l.push(h("p", {}, `En estas fechas, ${c.largos === 1 ? "una vez un escritorio pasó" : `${c.largos} veces un escritorio pasó`} más de ${c.seguidas} horas seguidas encendido. Parándolo al cumplir las ${c.seguidas} horas se habrían ahorrado unos ${euros(c.ahorro)}. El portal no sabe si en ese rato se estaba usando.`));
  return l.length > 0 && h("div", { class: "nota guia consejo-fa" }, h("strong", {}, "Para gastar menos"), l);
}
function calculo(r) {
  const p = r.precios, v = r.vatios;
  return h("details", {}, h("summary", { class: "enlace" }, "Con qué se ha calculado"), h("ul", {},
    h("li", {}, `Precios inventados, los de hoy: ${precio(p.cpu)} por procesador y hora, ${precio(p.ram)} por GB de memoria y hora, y ${precio(p.disco)} por GB de disco y día.`),
    h("li", {}, "Las horas salen del registro del portal: el tiempo con el escritorio encendido, con el tamaño que tenía al encenderlo."),
    h("li", {}, "El disco es el tamaño asignado hoy, no lo que ocupa, desde que se creó el escritorio y aunque esté apagado. No se guarda cuánto medía antes ni de quién era. Las plantillas, las copias y las imágenes no se cuentan."),
    h("li", {}, `La energía no se mide: se supone que cada procesador gasta ${num(v.cpu)} W y cada GB de memoria ${num(v.gb)} W mientras está encendido. No es lo que consume el servidor.`),
    h("li", {}, "Las horas y los días se redondean a dos decimales, y cada línea al céntimo una sola vez. El total es la suma de las líneas."),
    h("li", {}, `Las horas de uso se borran a los ${r.conservar} días.`)));
}

// De quién: nada, la propia. periodo: el que ya estaba elegido en «Horas de uso».
export function verFactura(persona, periodo) {
  let cual = periodo ? "otro" : "mes", rango = periodo || fechas("mes"), turno = 0;
  const zona = h("div", { class: "zona-fa", "aria-live": "polite" });
  const elegir = h("select", { "aria-label": "Fechas de la factura", class: "elige", onchange: () => {
    cual = elegir.value; libres.hidden = cual !== "otro";
    if (cual !== "otro") { rango = fechas(cual); desde.value = rango.desde; hasta.value = rango.hasta; cargar(); }
  } }, PERIODOS.map(([v, t]) => h("option", { value: v, selected: v === cual }, t)));
  const cambia = () => { if (desde.value && hasta.value) { rango = { desde: desde.value, hasta: hasta.value }; cargar(); } };
  const desde = h("input", { type: "date", "aria-label": "Desde", value: rango.desde, onchange: cambia }), hasta = h("input", { type: "date", "aria-label": "Hasta", value: rango.hasta, onchange: cambia });
  const libres = h("span", { class: "fila fechas-fa", hidden: cual !== "otro" }, desde, hasta);
  async function cargar() {
    const mio = ++turno, q = new URLSearchParams(rango);
    if (persona) q.set("persona", persona);
    zona.replaceChildren(h("p", { class: "cargando" }, "Cargando…"));
    try {
      const r = await api("factura?" + q);
      if (mio === turno) zona.replaceChildren(...pintado(r));
    } catch (e) { if (mio === turno) zona.replaceChildren(h("p", { class: "nota mal", role: "alert" }, e.message)); }
  }
  function cambiarPrecios(p) {
    const n = (k, t) => [k, t, { type: "number", min: 0, max: 100, step: 0.001, value: p[k] / 1000 }];
    pedir("Precios inventados", "En euros. Sirven para todas las facturas de mentira, también las de fechas pasadas.", [n("cpu", "Un procesador durante una hora"), n("ram", "1 GB de memoria durante una hora"), n("disco", "1 GB de disco durante un día")], "Guardar", async (d) => {
      await api("factura/precios", "POST", Object.fromEntries(Object.entries(d).map(([k, v]) => [k, Math.round(v * 1000)])));
      avisar("Precios guardados."); cargar();
    });
  }
  function pintado(r) {
    const dato = (t, v) => h("div", { class: "caja cifra" }, h("span", { class: "tenue" }, t), h("strong", {}, v));
    return [
      h("p", {}, h("strong", {}, r.persona.nombre), `, del ${legible(r.desde)} al ${legible(r.hasta)}.`, !r.persona.propia && " Solo cuenta lo que tú puedes ver de esta persona."),
      r.borrado_antes && h("p", { class: "nota" }, `Las horas anteriores al ${legible(r.borrado_antes)} ya se han borrado: falta esa parte.`),
      ...(r.escritorios.length ? [
        h("div", { class: "cifras" }, dato("Habría costado", euros(r.total)), dato("Horas encendido", num(r.horas / 100, 0, 2)), dato("Energía estimada", energia(r.wh))),
        ...r.escritorios.map(tarjeta), consejo(r)].filter(Boolean)
        : [h("p", { class: "tenue" }, "En estas fechas no hay horas apuntadas ni discos que contar.")]),
      calculo(r),
      alMenos("admin") && h("p", {}, boton("reloj", "Cambiar los precios", "suave", () => cambiarPrecios(r.precios))),
    ].filter(Boolean);
  }
  const d = dialogo("Factura de mentira",
    h("p", { class: "nota" }, h("strong", {}, "No hay que pagar nada. "), "Los precios son inventados para aprender cuánto cuesta una nube, y la energía es una estimación."),
    // Elegir fechas no es escribir: que Escape cierre sin preguntar.
    h("div", { class: "util", oninput: (ev) => ev.stopPropagation() }, elegir, libres), zona,
    h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
  d.classList.add("ancho");
  cargar();
}
