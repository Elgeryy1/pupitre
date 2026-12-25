// Apagado automático por tipo de cuenta, grupo y persona, y qué regla se aplica a cada escritorio.
import { api, avisar, boton, confirmar, cuadro, datos, h, intentar, pedir, pintar, yo } from "../nucleo.js";

const TIPOS = [["alumno", "Alumnado"], ["docente", "Docentes"], ["gestor", "Gestión"], ["admin", "Administración"]];
const TIEMPOS = [30, 60, 120, 240, 480, 720, 1440];
export const duracion = (m) => m === 1440 ? "1 día" : m === 60 ? "1 hora" : m % 60 ? `${m} minutos` : `${m / 60} horas`;
let reglas = null;                  // sin cargar; false si este portal no las tiene
export async function cargarReglas() {
  try { reglas = (await api("apagado/reglas")).reglas; } catch { reglas = false; }
  pintar(true);
}
export const olvidarReglas = () => { reglas = null; };

const categoria = (id) => datos.categorias.find((c) => c.id === id)?.nombre || id;
const nombre = (r) => r.ambito === "rol" ? TIPOS.find(([k]) => k === r.clave)?.[1] || r.clave : r.ambito === "grupo" ? `Grupo ${r.clave}` : r.persona || "Cuenta eliminada";
function opciones(actual) {
  const l = [...TIEMPOS, ...(actual > 0 && !TIEMPOS.includes(actual) ? [actual] : [])].sort((a, b) => a - b);
  return [["", "Como la regla general"], ["0", "Sin límite propio"], ...l.map((m) => [String(m), duracion(m)])];
}
const enviar = (categoria, ambito, clave, inactivo, tras, prorroga = null, veces = null) => api("apagado/regla", "POST", { categoria, ambito, clave, inactivo, tras, prorroga, veces });
const numero = (v) => v === "" ? null : +v;
const plazos = (r) => [["inactivo", "Si nadie lo usa durante", { opciones: opciones(r?.inactivo), value: String(r?.inactivo ?? ""), required: false }],
  ["tras", "Tiempo máximo encendido", { opciones: opciones(r?.tras), value: String(r?.tras ?? ""), required: false }],
  ["prorroga", "Quien lo usa puede prorrogar", { opciones: prorrogas(r?.prorroga), value: String(r?.prorroga ?? ""), required: false }],
  ["veces", "Cuántas veces cada vez que se enciende", { opciones: veces(r?.veces).map((n) => [String(n), n === 1 ? "1 vez" : `${n} veces`]), value: String(r?.veces || 1) }]];
const con = (l, actual) => actual > 0 && !l.includes(actual) ? [...l, actual].sort((a, b) => a - b) : l;
const prorrogas = (actual) => [["", "Como la regla general"], ["0", "No"], ...con([15, 30, 60, 120], actual).map((m) => [String(m), `${duracion(m)} cada vez`])];
const veces = (actual) => con([1, 2, 3, 5, 10], actual);
async function guardar(categoria, ambito, clave, v) {
  if (v.inactivo === "" && v.tras === "" && v.prorroga === "") throw new Error("Elige al menos un plazo o si se puede prorrogar.");
  await enviar(categoria, ambito, clave, numero(v.inactivo), numero(v.tras), numero(v.prorroga), +v.prorroga > 0 ? +v.veces : null);
  await cargarReglas();
}

// Todo lo que puede tener regla, en una sola lista: «categoría|ámbito|clave».
function destinos() {
  const varias = datos.categorias.length > 1, en = (c) => varias ? ` (${categoria(c)})` : "";
  return [
    ...datos.categorias.flatMap((c) => TIPOS.filter(([k]) => yo.rol === "admin" || k !== "admin").map(([k, t]) => [`${c.id}|rol|${k}`, t + en(c.id)])),
    ...datos.grupos.map((g) => [`${g.categoria}|grupo|${g.nombre}`, `Grupo ${g.nombre}${en(g.categoria)}`]),
    ...datos.personas.filter((p) => yo.rol === "admin" || p.rol !== "admin").map((p) => [`${p.categoria}|persona|${p.id}`, `${p.nombre} · ${p.usuario}`]),
  ];
}
function nueva() {
  pedir("Nueva regla de apagado", "Vale también para lo que ya está en marcha, con un cuarto de hora de margen y aviso antes de parar.",
    [["para", "Para", { opciones: destinos() }], ...plazos()], "Guardar", (v) => {
      const [c, a, ...clave] = v.para.split("|");
      return guardar(c, a, clave.join("|"), v);
    });
}
const prorroga = (r) => r.prorroga == null ? "—" : r.prorroga === 0 ? "No" : `${duracion(r.prorroga)}, ${r.veces === 1 ? "1 vez" : `${r.veces} veces`}`;
const texto = (m, tope) => m == null ? "—" : m === 0 ? "Sin límite propio" : duracion(m) + (tope > 0 && m > tope ? ` (se queda en ${duracion(tope)})` : "");

export function reglasApagado() {
  if (reglas === null) cargarReglas();
  if (!reglas) return null;
  const varias = datos.categorias.length > 1, tope = (r, k) => datos.apagados[r.categoria]?.[k] || 0;
  return h("section", { class: "reglas-apagado", "aria-labelledby": "h-reglas" },
    h("h2", { id: "h-reglas" }, "Por tipo de cuenta, grupo y persona"),
    h("div", { class: "util" }, h("p", { class: "tenue" }, "Manda lo más concreto: persona, grupo y tipo de cuenta. Con varios grupos, el plazo más corto. Nunca se pasa del límite de la categoría, y estas reglas no paran lo que se está usando."),
      boton("mas", "Nueva regla", null, nueva, { "data-k": "regla-nueva" })),
    !reglas.length ? h("p", { class: "tenue" }, "No hay ninguna: se aplica solo lo de arriba.") :
      cuadro(["Para", varias && "Categoría", "Sin uso", "Tiempo máximo", "Prórroga", ""].filter((t) => t !== false), reglas.map((r) => {
        const quien = nombre(r);
        return [h("strong", {}, quien), varias && categoria(r.categoria), texto(r.inactivo, tope(r, "inactivo")), texto(r.tras, tope(r, "tras")), prorroga(r),
          h("div", { class: "fila" },
            h("button", { class: "suave", "aria-label": `Cambiar la regla de ${quien}`, "data-k": `rc${r.categoria}${r.ambito}${r.clave}`, onclick: () => pedir(`Regla de ${quien}`, null, plazos(r), "Guardar", (v) => guardar(r.categoria, r.ambito, r.clave, v)) }, "Cambiar"),
            h("button", { class: "suave", "aria-label": `Quitar la regla de ${quien}`, "data-k": `rq${r.categoria}${r.ambito}${r.clave}`, onclick: () => confirmar(`Quitar la regla de ${quien}`, "Volverá a aplicarse la regla más general. No se borra nada de sus escritorios.", "Quitar",
              () => intentar(async () => { await enviar(r.categoria, r.ambito, r.clave, null, null); await cargarReglas(); }, "Regla quitada.")) }, "Quitar"))].filter((x) => x !== false);
      })));
}

// En «Información»: qué se le aplica y de dónde viene.
export function reglaDe(e) {
  const dato = (k, v) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v)), lista = h("dl", { class: "mas-datos" });
  const pinta = (tras, inactivo, exento, mas) => {
    const de = (p) => p.de ? ` · ${p.de}` : "";
    lista.replaceChildren(...[inactivo.minutos > 0 && dato("Sin uso", `Se para tras ${duracion(inactivo.minutos)}${de(inactivo)}`),
      tras.minutos > 0 && dato("Tiempo máximo", duracion(tras.minutos) + de(tras)),
      mas && (inactivo.minutos > 0 || tras.minutos > 0) && dato("Prórroga", mas.minutos ? `${duracion(mas.minutos)}, ${mas.veces === 1 ? "1 vez" : `${mas.veces} veces`} cada vez que se enciende` : "No se puede"),
      !inactivo.minutos && !tras.minutos && (inactivo.de || tras.de) && dato("Apagado automático", `No se para solo · ${inactivo.de || tras.de}`),
      exento && (inactivo.minutos > 0 || tras.minutos > 0) && dato("Ahora no se para", exento)].filter(Boolean));
  };
  api(`equipos/${e.id}/apagado`).then((r) => pinta(r.tras, r.inactivo, r.exento, r.prorroga))
    .catch((err) => { pinta({ minutos: e.apagar_tras }, { minutos: e.apagar_inactivo }); if (!/no existe|No se ha podido/i.test(err.message)) avisar(err.message, true); });
  return lista;
}
