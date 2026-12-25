import { api, h } from "../nucleo.js";
// Lo que depende de una plantilla, plegado, y cuánto sitio libera eliminarla. Lo calcula el servidor ensayando el borrado.

const peso = (b) => b >= 2 ** 30 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.ceil(b / 2 ** 20).toLocaleString("es-ES") + " MB";
const varios = (n, uno, muchos) => `${n} ${n === 1 ? uno : muchos}`;
const escritorios = (n) => varios(n, "escritorio", "escritorios");

// Pide el dato una vez y rellena cada hueco con lo que le toque.
export function conArbol(id, ...partes) {
  const dato = api(`plantillas/${id}/arbol`);
  return partes.map((parte) => {
    const caja = h("div", { "aria-live": "polite" }, h("p", { class: "cargando" }, "Calculando…"));
    dato.then((x) => caja.replaceChildren(...[parte(x)].flat().filter(Boolean)), (e) => caja.replaceChildren(h("p", { class: "nota mal" }, e.message)));
    return caja;
  });
}

function motivo(q) {
  const l = [];
  if (q.escritorios) l.push(`cuando se ${q.escritorios === 1 ? "elimine del todo el escritorio que lo usa" : `eliminen del todo estos ${escritorios(q.escritorios)}`}` + (q.papelera ? ` (${q.papelera} ya en la papelera)` : ""));
  const otras = [...q.plantillas.map((n) => `«${n}»`), q.otras_plantillas && varios(q.otras_plantillas, "plantilla de otra persona", "plantillas de otras personas")].filter(Boolean);
  if (otras.length) l.push(`cuando se ${q.plantillas.length + q.otras_plantillas === 1 ? "elimine la plantilla" : "eliminen las plantillas"} ${otras.join(", ")}`);
  return l.join(" y ");
}

export function cuanto(x) {
  const { bytes, sin_tamano } = x.libera;
  return [
    h("p", {}, h("strong", {}, x.bloqueada ? "Ahora no se puede eliminar, así que no se libera nada." : `Al eliminarla se liberan ${peso(bytes)}${x.horas ? " cuando salga de la papelera" : ""}.`)),
    sin_tamano > 0 && h("p", { class: "tenue" }, `No se sabe lo que ocupa${sin_tamano === 1 ? " 1 disco" : `n ${sin_tamano} discos`}: no está contado.`),
    x.queda.length > 0 && h("ul", { class: "queda" }, x.queda.map((q) => h("li", {}, `${q.bytes == null ? "Un disco de tamaño desconocido" : peso(q.bytes)}${q.anterior ? " de una versión anterior" : ""}: se liberaría ${motivo(q) || "cuando deje de usarse"}.`))),
  ];
}

const rama = (titulo, ...hijos) => h("li", {}, h("details", {}, h("summary", {}, titulo), h("ul", {}, ...hijos)));
const hoja = (texto) => h("li", { class: "hoja" }, texto);

// Por clase; quien no tiene, por persona. Así cien escritorios son unas pocas líneas.
function porGrupo(l) {
  const m = new Map();
  for (const e of l) { const k = e.grupo ? "Clase " + e.grupo : e.dueno_nombre; (m.get(k) || m.set(k, []).get(k)).push(e); }
  return [...m].sort((a, b) => a[0].localeCompare(b[0], "es", { numeric: true })).map(([k, v]) => rama(`${k} · ${escritorios(v.length)}`, v.map((e) => hoja(e.grupo ? `${e.dueno_nombre}: ${e.nombre}` : e.nombre))));
}

const nacidas = (l, otras) => [
  ...l.map((t) => {
    const titulo = `${t.nombre} · ${escritorios(t.escritorios)}${t.comparte ? " · comparte disco" : ""}`;
    return t.hijas.length || t.hijas_otras ? rama(titulo, nacidas(t.hijas, t.hijas_otras)) : hoja(titulo);
  }),
  otras > 0 && hoja(varios(otras, "plantilla de otra persona", "plantillas de otras personas")),
];

export function arbol(nombre, x) {
  const versiones = [...new Set([x.version, ...x.escritorios.map((e) => e.version)])].sort((a, b) => b - a);
  const hijas = x.hijas.length + x.hijas_otras;
  return h("ul", { class: "arbol", "aria-label": `Lo que depende de «${nombre}»` }, h("li", {}, h("strong", {}, nombre), h("ul", {},
    versiones.map((v) => {
      const l = x.escritorios.filter((e) => e.version === v), titulo = `Versión ${v}${v === x.version ? " (actual)" : " (anterior)"} · ${escritorios(l.length)}`;
      return l.length ? rama(titulo, porGrupo(l)) : hoja(titulo);
    }),
    x.otros > 0 && hoja(`${escritorios(x.otros)} de personas que no gestionas`),
    x.papelera > 0 && hoja(`${escritorios(x.papelera)} en la papelera`),
    x.sueltos > 0 && hoja(`${x.sueltos === 1 ? "1 escritorio suelto: ya no depende" : `${x.sueltos} escritorios sueltos: ya no dependen`} de su disco`),
    hijas > 0 && rama(`Plantillas que nacen de ella · ${hijas}`, nacidas(x.hijas, x.hijas_otras)))));
}
