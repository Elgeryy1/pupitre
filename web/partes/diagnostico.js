// «¿Por qué no me va?»: el navegador prueba su conexión y el portal, el escritorio. Se dice lo que falla, qué hacer y lo que no se ha mirado.
import { api, dialogo, ganchos, h, yo } from "../nucleo.js";
import { COMO, ultimo } from "./visores-ayuda.js";

const TOPE = 5000, MARCA = { bien: "Bien", aviso: "Ojo", mal: "Fallo", sin: "Sin comprobar" };
const paso = (id, como, titulo, texto) => ({ id, como, titulo, texto });
// Un texto para copiar y enseñar: sin direcciones de equipos ni de páginas.
const limpio = (t) => t.replace(/\b[a-z]+:\/\/\S+/gi, "[dirección]").replace(/\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b/g, "[dirección]").replace(/\b([0-9a-f]{1,4}:){3,}[0-9a-f:]+/gi, "[dirección]");

// Cinco peticiones pequeñas seguidas: cuánto tardan en ir y volver y cuántas se pierden.
async function conexion() {
  const t = "La conexión con el portal";
  if (!navigator.onLine) return paso("red", "mal", t, "Este equipo no tiene red. Revisa el cable o el wifi.");
  const ms = [];
  let cortes = 0;
  for (let n = 0; n < 5; n++) {
    const antes = performance.now();
    try { const r = await fetch("/api/yo", { cache: "no-store", signal: AbortSignal.timeout(TOPE) }); if (!r.ok) throw new Error(); ms.push(performance.now() - antes); } catch { cortes++; }
    if (cortes > 1 && !ms.length) break;            // no insistir en lo que no responde
  }
  if (!ms.length) return paso("red", "mal", t, "No se llega al portal. Comprueba la red; si otras páginas sí abren, avisa a quien administra Pupitre.");
  const medio = Math.round(ms.sort((a, b) => a - b)[Math.floor(ms.length / 2)]);
  if (cortes) return paso("red", "aviso", t, `Se corta: ${cortes} de ${ms.length + cortes} intentos no han llegado. Acércate al punto wifi o usa cable.`);
  if (medio > 300) return paso("red", "aviso", t, `Va lenta: ${medio} ms en ir y volver. La pantalla irá a tirones; en «Pantalla» puedes elegir «Más fluida».`);
  return paso("red", "bien", t, `${medio} ms en ir y volver, sin cortes en cinco intentos.`);
}

// La pantalla en el navegador va por WebSocket: algunas redes y proxis lo cortan.
function enchufe(id) {
  const t = "Conexión continua (WebSocket)";
  return new Promise((listo) => {
    let ws;
    const fin = (como, texto) => { clearTimeout(tope); if (ws) { ws.onmessage = ws.onclose = null; ws.close(); } listo(paso("ws", como, t, texto)); };
    const falla = () => fin("mal", "No se abre. La red o un proxy la cortan, y sin ella no se ve la pantalla en el navegador. Prueba desde otra red o pide que la permitan.");
    const tope = setTimeout(falla, TOPE);
    try { ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/escritorios/${encodeURIComponent(id)}/aula`); } catch { return falla(); }
    ws.onmessage = () => fin("bien", "Se abre y llegan datos.");
    ws.onclose = falla;
  });
}

// El visor con el que lo abre esta persona, y lo que de él se puede saber desde aquí.
function visor(id, d, enConsola) {
  const t = "Con qué se abre", permitidos = d.permitidos, guardado = d.propio ? ultimo(yo?.id, id) : null;
  const v = enConsola ? "navegador" : permitidos.includes(guardado) ? guardado : d.propio ? permitidos[0] : "navegador";
  if (!v || !permitidos.includes(v) && d.propio) return paso("visor", "mal", t, v ? `Este escritorio no se abre así. Usa: ${permitidos.map((x) => COMO[x]).join(", ") || "nada, ahora no se permite"}.` : "Ahora no se permite abrirlo de ninguna forma. Pregunta a tu docente o a quien administra Pupitre.");
  if (v === "navegador") return paso("visor", "bien", t, `${COMO[v]}, y está permitido.`);
  if (d.maquina[v] === false) return paso("visor", "mal", t, `${COMO[v]}: la máquina no lo ofrece ahora. ${v === "rdp" ? "Activa el escritorio remoto dentro del escritorio." : "Páralo y vuelve a iniciarlo."}`);
  return paso("visor", "sin", t, `${COMO[v]}: desde el navegador no se puede saber si tu equipo llega hasta él ni si tiene el programa. Si no abre, prueba «En el navegador».`);
}

export function resumen(pasos) {
  const primero = (como) => pasos.find((p) => p.como === como);
  if (primero("mal")) return `Hay un fallo en «${primero("mal").titulo}».`;
  if (primero("aviso")) return `Puede haber un problema en «${primero("aviso").titulo}».`;
  return primero("sin") ? "No se ha visto ningún fallo en lo comprobado, pero hay cosas sin comprobar." : "No se ha visto ningún fallo en lo que se ha comprobado.";
}

async function probar(id, enConsola, apunta) {
  const pasos = [], pon = (p) => { pasos.push(p); apunta(pasos); };
  pon(await conexion());
  const ws = await enchufe(id);
  try {
    const d = await api(`escritorios/${encodeURIComponent(id)}/diagnostico`, "POST");
    // Si la clase o un examen lo tienen cerrado, que no se abra no dice nada de la red.
    pon(ws.como === "mal" && d.pasos.some((p) => p.id === "clase" && p.como === "mal") ? paso("ws", "sin", ws.titulo, "No se ha podido comprobar en este escritorio mientras esté limitado.") : ws);
    for (const p of d.pasos) pon(p);
    pon(visor(id, d, enConsola));
    return { nombre: d.nombre, pasos };
  } catch (e) {
    pon(ws);
    pon(paso("portal", "sin", "El portal y el escritorio", `No se han podido comprobar: ${e.message}`));
    return { nombre: "", pasos };
  }
}

export function porQue(id, enConsola = false) {
  const lista = h("ul", { class: "diagnostico", "aria-live": "polite" }), titular = h("p", { class: "nota guia", role: "status" }, "Comprobando…");
  const copia = h("textarea", { readonly: true, rows: 6, hidden: true, "aria-label": "Resumen para pedir ayuda" }), listo = h("span", { class: "tenue", role: "status" });
  const otra = h("button", { class: "suave", disabled: true }, "Repetir"), copiar = h("button", { disabled: true }, "Copiar el resumen");
  const d = dialogo("¿Por qué no me va?", titular, lista, copia, listo, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"), otra, copiar));
  const pinta = (pasos) => lista.replaceChildren(...pasos.map((p) => h("li", { class: p.como, "data-paso": p.id }, h("span", { class: "marca-paso" }, MARCA[p.como]), h("div", {}, h("strong", {}, p.titulo), h("p", {}, p.texto)))));
  async function ir() {
    otra.disabled = copiar.disabled = true; copia.hidden = true; listo.textContent = ""; titular.textContent = "Comprobando…"; lista.replaceChildren();
    const r = await probar(id, enConsola, pinta);
    titular.textContent = resumen(r.pasos);
    copia.value = limpio(["Pupitre · ¿Por qué no me va? · " + new Date().toLocaleString("es-ES"), r.nombre && "Escritorio: " + r.nombre, titular.textContent, ...r.pasos.map((p) => `- ${p.titulo}: ${MARCA[p.como]}. ${p.texto}`)].filter(Boolean).join("\n"));
    copiar.disabled = false;
    setTimeout(() => { otra.disabled = false; }, 5000);       // que no se repita a golpe de clic
  }
  otra.onclick = ir;
  copiar.onclick = async () => {
    copia.hidden = false; copia.select();
    try { if (navigator.clipboard) await navigator.clipboard.writeText(copia.value); else if (!document.execCommand("copy")) throw new Error(); listo.textContent = "Copiado."; } catch { listo.textContent = "Cópialo con Ctrl+C."; }
  };
  ir();
}

ganchos.opciones.push((e) => e.dueno === yo.id ? [["¿Por qué no me va?", () => porQue(e.id)]] : []);
