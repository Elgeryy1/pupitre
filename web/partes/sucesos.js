// Sucesos en directo: quien da clase provoca un fallo a propósito y lo deshace. El alumnado solo sabe que puede pasar.
import { ROLES, alMenos, api, avisar, boton, cinta, datos, ganchos, h, intentar, pintar, vacio, yo } from "../nucleo.js";
import { ambitos, dentro, elegirAmbito } from "./aula.js";

const QUE = [["cable", "Cable cortado", "No pasa nada por sus redes de prácticas."], ["lenta", "Red lenta", "Sus redes de prácticas van con retraso y pierden tramas."], ["disco", "Disco que falla", "Le aparece un disco aparte de 64 MB que da errores. Sus discos no se tocan."]];
const LENTAS = [["150,2", "Algo lenta: 150 ms y 2 % perdido"], ["500,10", "Muy lenta: 500 ms y 10 % perdido"], ["1500,30", "Casi no va: 1500 ms y 30 % perdido"]];
const nombre = (t) => QUE.find((x) => x[0] === t)?.[1] || t;
const nueva = () => ({ ambito: "", tipo: "cable", lenta: LENTAS[0][0], todos: true, elegidos: new Set(), en: 0, minutos: 10, saltados: [] });
let lista = null, pide = nueva(), visto = 0, preparados = false, desfase = 0;

async function mirar(ya) {
  if (!yo || (!ya && Date.now() - visto < 3500)) return;
  if (!alMenos("docente") && !datos?.escritorios.some((e) => e.dueno === yo.id)) return;
  visto = Date.now();
  let x; try { x = await api("sucesos"); } catch { return; }
  const huella = () => JSON.stringify([lista, preparados, lista?.map((l) => falta(l.acaba) + falta(l.empieza))]), antes = huella();
  if (alMenos("docente")) { lista = x.sucesos; desfase = x.ahora - Date.now() / 1000; } else preparados = x.preparados;
  if (antes !== huella()) pintar(true);
}
ganchos.datos.push(() => mirar());
ganchos.salir.push(() => { lista = null; preparados = false; visto = 0; pide = nueva(); });

const vivos = (l) => l.puestos.filter((p) => p.fase !== "fin");
const falta = (t) => { const s = Math.max(0, Math.round(t - Date.now() / 1000 - desfase)); return s < 90 ? `${s} s` : `${Math.round(s / 60)} min`; };
const deshacer = async (l) => { await intentar(() => api(`sucesos/${l.lote}/deshacer`, "POST"), "Deshecho."); await mirar(true); };

ganchos.encima.push(() => {
  if (!yo) return [];
  if (!alMenos("docente")) return preparados && h("p", { class: "nota", role: "status" }, "En tu clase puede haber sucesos preparados: si algo falla, quizá sea a propósito. Investígalo.");
  const n = (lista || []).filter((l) => l.mio && vivos(l).length);
  return n.length > 0 && location.hash.slice(1) !== "sucesos" && h("p", { class: "nota", role: "status" }, n.length === 1 ? "Tienes un suceso en marcha o preparado. " : `Tienes ${n.length} sucesos en marcha o preparados. `, h("a", { href: "#sucesos" }, "Ver"));
});

function suceso(l) {
  const activos = vivos(l), espera = activos.length > 0 && activos.every((p) => p.fase === "preparado");
  const estado = !activos.length ? "Terminado" : espera ? "Empieza en " + falta(l.empieza) : activos.every((p) => p.fase === "quitando") ? "Quitando…" : "En marcha, quedan " + falta(l.acaba);
  return h("section", { class: "caja su-uno", "data-k": "su-" + l.lote }, h("div", { class: "titular" },
    h("div", {}, h("h2", {}, nombre(l.tipo)), h("div", { class: "fila" }, h("span", { class: "chapa" + (activos.length ? espera ? " paso" : " error" : "") }, estado), h("span", { class: "tenue" }, `«${l.clase}»${l.mio ? "" : " · " + l.de}${l.tipo === "lenta" ? ` · ${l.retardo} ms, ${l.perdida} %` : ""}`))),
    activos.length > 0 && h("button", { "data-k": "su-d-" + l.lote, onclick: () => deshacer(l) }, espera ? "Anular" : "Deshacer")),
    h("ul", {}, l.puestos.map((p) => h("li", {}, h("strong", {}, p.dueno), ` · ${p.nombre}`, p.fase === "fin" && p.aviso && h("span", { class: "tenue" }, " — " + p.aviso), p.fase === "poniendo" && h("span", { class: "tenue" }, " — poniéndolo…")))));
}

function formularioSuceso() {
  const l = ambitos();
  if (!l.length) return vacio("Aún no hay clases", "Prepara una clase y aquí podrás provocar sucesos en ella.");
  if (!l.some(([v]) => v === pide.ambito)) { pide.ambito = l[0][0]; pide.elegidos.clear(); }
  const i = pide.ambito.indexOf(":"), ambito = { tipo: pide.ambito.slice(0, i), valor: pide.ambito.slice(i + 1) };
  const suyos = datos.escritorios.filter((e) => e.dueno !== yo.id && dentro(pide.ambito, e));
  const cambia = (k, numero) => (ev) => { pide[k] = numero ? Number(ev.target.value) : ev.target.value; pintar(true); };
  const elige = (k, opciones, numero) => h("select", { "data-k": "su-" + k, id: "su-" + k, onchange: cambia(k, numero) }, opciones.map(([v, t]) => h("option", { value: v, selected: v === pide[k] }, t)));
  const campo = (titulo, k, opciones, numero) => h("div", {}, h("label", { for: "su-" + k }, titulo), elige(k, opciones, numero));
  const marca = (texto, marcada, al, k) => h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: marcada, "data-k": k, onchange: (ev) => { al(ev.target.checked); pintar(true); } }), texto);
  const lanzar = () => intentar(async () => {
    const [retardo, perdida] = pide.lenta.split(",").map(Number);
    const x = await api("sucesos", "POST", { ambito, tipo: pide.tipo, escritorios: pide.todos ? "todos" : suyos.filter((e) => pide.elegidos.has(e.id)).map((e) => e.id), en: pide.en, minutos: pide.minutos, ...(pide.tipo === "lenta" ? { retardo, perdida } : {}) });
    pide.saltados = x.saltados;
    avisar(x.hechos === 1 ? "Lanzado en 1 escritorio." : `Lanzado en ${x.hechos} escritorios.`);
    await mirar(true);
  });
  return h("section", { class: "caja" }, h("h2", {}, "Provocar un suceso"),
    h("div", { class: "dos" }, h("div", {}, h("label", {}, "Clase"), elegirAmbito(pide.ambito, (v) => { pide.ambito = v; pide.elegidos.clear(); pide.saltados = []; pintar(true); })), campo("Qué pasa", "tipo", QUE.map(([v, t]) => [v, t]))),
    h("p", { class: "tenue" }, QUE.find((x) => x[0] === pide.tipo)[2]),
    pide.tipo === "lenta" && campo("Cuánto", "lenta", LENTAS),
    h("fieldset", {}, h("legend", {}, "A quién"), marca(`Toda la clase (${suyos.length})`, pide.todos, (v) => { pide.todos = v; }, "su-todos"),
      !pide.todos && h("div", { class: "comparte" }, suyos.map((e) => marca(`${e.dueno_nombre} · ${e.nombre}${e.estado === "listo" ? "" : " (parado)"}`, pide.elegidos.has(e.id), (v) => pide.elegidos[v ? "add" : "delete"](e.id), "su-e-" + e.id)))),
    h("div", { class: "dos" }, campo("Cuándo", "en", [[0, "Ahora"], [1, "En 1 minuto"], [5, "En 5 minutos"], [10, "En 10 minutos"], [15, "En 15 minutos"], [30, "En 30 minutos"]], true), campo("Cuánto dura", "minutos", [1, 5, 10, 20, 30, 60].map((n) => [n, n === 1 ? "1 minuto" : n + " minutos"]), true)),
    pide.saltados.length > 0 && h("div", { class: "nota", role: "status" }, h("strong", {}, "Sin lanzar en:"), h("ul", {}, pide.saltados.map((x) => h("li", {}, `${x.dueno} · ${x.nombre}: ${x.motivo}`)))),
    h("p", { class: "tenue" }, "Se quita solo al cumplirse el tiempo, si cierras Pupitre, si se para el escritorio o si el portal se reinicia. No se lanza en un examen ni con una entrega en curso."),
    boton("campana", "Provocar", "fuerte", lanzar, { "data-k": "su-lanzar", ...(!pide.todos && !suyos.some((e) => pide.elegidos.has(e.id)) ? { disabled: true } : {}) }));
}

ganchos.vistas.push({ id: "sucesos", titulo: "Sucesos", icono: "campana", rol: ROLES[1], seccion: "Docencia", orden: 12, al_entrar: () => { pide.saltados = []; mirar(true); },
  ver: () => [cinta("Sucesos en directo", "Provoca un fallo en clase, y deshazlo con un botón"), h("div", { class: "su" }, formularioSuceso(), (lista || []).map(suceso))] });
