import RFB from "./novnc/core/rfb.js";
import "./partes/recursos-consola.js";
import "./partes/captura-consola.js";
import "./partes/equipos-consola.js";
import "./partes/practicas-consola.js";
import "./partes/red-viva-consola.js";
import "./partes/guardia-consola.js";
import "./partes/guia-consola.js";
import "./partes/windows-consola.js";
import "./partes/cuaderno-consola.js";
import Deflator from "./novnc/core/deflator.js";
import { icono } from "./dibujos.js";
import { deQuien } from "./borrador.js";
import { descargar, dialogo, h, avisoAparte, porQue } from "./nucleo.js";
import { preparar } from "./partes/consola.js";
import { Sonido } from "./partes/sonido.js";
import { apuntar } from "./partes/sesion.js";
import { escribir, pulsar, tactil } from "./partes/teclado.js";
import { COMO, ayudaDe, recordar } from "./partes/visores-ayuda.js";
const $ = (i) => document.getElementById(i);
// Dos formas de llegar: con cuenta (/consola?id=…) o con un enlace directo (/enlace#ficha), que solo deja encender, ver y reiniciar.
const libre = location.pathname === "/enlace", ficha = libre ? location.hash.slice(1) : "", id = new URLSearchParams(location.search).get("id") || "";
const base = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/` + (libre ? "enlace" : `escritorios/${encodeURIComponent(id)}`), protocolos = libre ? ["binary", "ficha." + ficha] : [];
let rfb = null, intento = 0, info = null, espera, cuenta, yo = null, manda = true, invitado = false;
const guardado = (k, d) => { try { return localStorage.getItem("consola-" + k) ?? d; } catch { return d; } }, guardar = (k, v) => { try { localStorage.setItem("consola-" + k, v); } catch { /* sin almacenamiento, no se recuerda */ } };

const oyentes = {}, avisa = (suceso) => (oyentes[suceso] || []).forEach((f) => { try { f(); } catch (e) { console.error(e); } });
async function pedir(ruta, opciones) {
  const r = await fetch(ruta, opciones);
  if (r.status === 401) { apuntar(yo?.id); location.href = libre || yo ? "/" : "/#ir/consola/" + encodeURIComponent(id); throw new Error("sesión"); }
  const d = await r.json();
  if (!r.ok) throw Object.assign(new Error(d.error || "No se ha podido completar."), { codigo: r.status });
  return d;
}
const api = (ruta, metodo = "GET", cuerpo) => pedir("/api/" + ruta, metodo === "GET" ? { signal: AbortSignal.timeout(10000) } : { method: metodo, headers: { "Content-Type": "application/json" }, body: metodo === "POST" ? JSON.stringify(cuerpo || {}) : undefined });
const accion = (que) => libre ? api("enlace/" + que, "POST", { ficha }) : api(`escritorios/${encodeURIComponent(id)}/${que}`, "POST");
const decir = (t) => { if ($("estado").textContent !== t) $("estado").textContent = t; };
// La cuenta atrás cambia cada segundo y no se lee en voz alta; el motivo se dice una vez.
const red = (que, segundos) => { if ($("red-que").textContent !== que) $("red-que").textContent = que; $("red-seg").textContent = segundos; };
// Enganche para otras partes: ver partes/consola.js
const paraPartes = { id, barra: $("extras"), pantalla: $("pantalla"), get rfb() { return rfb; }, get info() { return info; }, api, decir, mandar: (si) => { manda = si; aplicar(); }, al: (suceso, f) => { (oyentes[suceso] ||= []).push(f); } };

async function consultar() {
  if (libre) {
    try { info = await api("enlace/ver", "POST", { ficha }); } catch (e) { if (e.codigo !== 404) throw e; info = null; }
  } else {
    const d = await api("estado");
    info = d.escritorios.find((e) => e.id === id) || null;
    if (info) info.sonido = d.visores?.sonido !== false;
    // De copiloto solo hay pantalla, teclado y ratón.
    const x = !info && d.copiloto?.find((y) => y.escritorio === id && y.aceptada);
    if (x) { invitado = true; info = { id, nombre: x.nombre, estado: x.estado, visores: ["navegador"], mirando: 0 }; $("portapapeles").hidden = true; $("panel").hidden = true; }
    if (!yo) { yo = (await api("yo")).persona; deQuien(yo); }
  }
  if (info) {
    $("titulo").textContent = info.nombre; document.title = info.nombre;
    $("mirando").hidden = info.mirando < 2; $("mirando").replaceChildren(`${info.mirando}`, h("span", {}, " conexiones a la vez")); $("mirando").title = "Conexiones abiertas a este escritorio";
    $("sonido").hidden = !info.sonido; $("reinicio").hidden = !libre;
    otrasFormas();
    if (libre && manda === !!info.parada) { manda = !info.parada; aplicar(); decir(manda ? "Conectado" : "Tu docente ha parado la clase"); }
  }
  avisa("datos");
  return info;
}
const propio = () => libre || yo && info?.dueno === yo.id;
function corte(titulo, texto, boton, hacer) {
  $("corte").hidden = false; $("red").hidden = true; $("corte-titulo").textContent = titulo; $("corte-texto").textContent = texto;
  $("corte-boton").hidden = !boton; $("corte-boton").textContent = boton || ""; $("corte-boton").onclick = hacer;
}
async function conectar() {
  clearTimeout(espera); clearInterval(cuenta);
  if (rfb) return;
  const cerrado = (texto) => { decir(""); espera = setTimeout(conectar, 5000); corte("Ahora no se puede abrir", texto); };
  try { await consultar(); } catch (e) { return e.codigo === 409 ? cerrado(e.message) : reintentar(e.codigo ? e.message.replace(/\.$/, "") : "El portal no responde"); }
  if (rfb) return;                                    // mientras se preguntaba, otra pulsación ya la ha abierto
  if (!info) $("reinicio").hidden = true;
  if (!info && invitado) { $("pantalla").replaceChildren(); decir(""); espera = setTimeout(conectar, 5000); return corte("Ya no estás de copiloto", "Se ha acabado o lo han cortado. Para volver, te tienen que invitar otra vez."); }
  if (!info) return libre ? corte("Este enlace ya no sirve", "Ha caducado o lo han desactivado. Pide otro a quien te lo dio.") : corte("Este escritorio no está disponible", "Puede que se haya eliminado o que no sea tuyo.");
  if (info.no_abre) return cerrado(info.no_abre);
  if (info.estado === "suspendido") {
    decir("Suspendido");
    espera = setTimeout(conectar, 5000);
    return corte("El escritorio está suspendido", info.aviso || "Lo que tenías abierto está guardado.", "Reanudar", async () => {
      $("corte-boton").disabled = true;
      try { await accion("encender"); conectar(); } catch (e) { $("corte-texto").textContent = e.message; }
      $("corte-boton").disabled = false;
    });
  }
  if (info.estado === "apagado" || info.estado === "error") {
    decir("Parado");
    espera = setTimeout(conectar, 5000);
    const sigue = avisoAparte(info) || (libre ? "Puedes iniciarlo ahora." : info.temporal ? "Era de usar y tirar: se elimina al pararse." : "Tus archivos siguen guardados.");
    return corte("El escritorio está parado", [porQue(info.motivo_parada), sigue].filter(Boolean).join(" "), "Iniciar", async () => {
      $("corte-boton").disabled = true;
      try { await accion("encender"); conectar(); } catch (e) { $("corte-texto").textContent = e.message; }
      $("corte-boton").disabled = false;
    });
  }
  if (!["listo", "arrancando", "apagando"].includes(info.estado)) {      // al apagarse puede preguntar si se guarda lo que hay a medias
    const que = { creando: "Preparando el escritorio…", restaurando: "Restaurando…", guardando: "Guardando la plantilla…", borrando: "Eliminando…", suspendiendo: "Guardando lo que hay abierto…" }[info.estado];
    corte(que || "Un momento…", "Se abrirá solo."); espera = setTimeout(conectar, 1000); return;
  }
  if (propio() && info.visores && !info.visores.includes("navegador")) {
    const v = info.visores[0]; decir("");
    return corte("Este escritorio no se abre en el navegador", v ? "Ábrelo con el programa que permite." : "Pregunta a quien te lo dio cómo se abre.", v && COMO[v], () => abrirCon(v));
  }
  $("corte").hidden = true; if ($("red").hidden) decir(info.estado === "arrancando" ? "Arrancando…" : "Conectando…"); $("pantalla").replaceChildren();
  let entro = false; const esta = rfb = new RFB($("pantalla"), base + "/pantalla", { wsProtocols: protocolos });
  rfb.scaleViewport = true; rfb.background = "#10272d"; aplicar();
  for (const c of $("pantalla").querySelectorAll("canvas")) { c.setAttribute("role", "application"); c.setAttribute("aria-label", "Pantalla del escritorio. Para salir a los botones con el teclado: Control, Alt, Mayúsculas y M."); }
  rfb.addEventListener("connect", () => { entro = true; intento = 0; $("red").hidden = true; decir(info.estado === "apagando" ? "Apagando…" : "Conectado"); if (!panelAbierto()) rfb.focus(); if (sonido.quiere) sonido.conectar(); avisa("conectado"); });
  rfb.addEventListener("clipboard", (e) => { $("texto").value = e.detail.text; if (auto()) navigator.clipboard.writeText(ultimo = e.detail.text).catch(() => {}); });
  rfb.addEventListener("desktopsize", medir); rfb.addEventListener("capabilities", medir);
  rfb.addEventListener("disconnect", () => { if (rfb !== esta) return; rfb = null; avisa("cortado"); reintentar(entro ? "Se ha cortado la conexión" : info?.mirando >= 6 ? "Hay demasiadas conexiones a este escritorio" : "El portal responde, pero no deja abrir la pantalla"); });
}
// La espera crece hasta 10 s y siempre se ve, con un botón para no esperar.
function reintentar(que) {
  clearInterval(cuenta); clearTimeout(espera);
  let quedan = Math.min(10, 2 ** intento++); const pinta = () => red(`${que}.`, ` Reintento en ${quedan} s.`);
  decir("Sin conexión"); $("red").hidden = false; pinta();
  cuenta = setInterval(() => { if (--quedan > 0) return pinta(); clearInterval(cuenta); $("red-seg").textContent = " Conectando…"; conectar(); }, 1000);
}
$("red-ya").onclick = () => { intento = 0; $("red-seg").textContent = " Conectando…"; conectar(); };
addEventListener("online", () => { if (!rfb && !$("red").hidden) $("red-ya").click(); });

// Paneles: uno abierto cada vez
const PANELES = { portapapeles: "panel", opciones: "ajustes" }, panelAbierto = () => Object.values(PANELES).some((p) => !$(p).hidden);
function panel(boton, abre = $(PANELES[boton]).hidden) {
  for (const [b, p] of Object.entries(PANELES)) { const si = b === boton && abre; $(p).hidden = !si; $(b).setAttribute("aria-expanded", si); }
  if (abre) $(PANELES[boton]).querySelector("textarea,select").focus(); else rfb?.focus();
}
for (const b of Object.keys(PANELES)) $(b).onclick = () => panel(b);
// Escape cierra y devuelve el foco al botón que abrió. Dentro de la pantalla del escritorio todas las teclas son suyas: para salir de ella
// con el teclado (y para volver) está Ctrl+Alt+Mayús+M.
document.addEventListener("keydown", (ev) => {
  if (ev.ctrlKey && ev.altKey && ev.shiftKey && ev.code === "KeyM") {
    ev.preventDefault(); ev.stopPropagation();
    if ($("pantalla").contains(document.activeElement)) { if (document.fullscreenElement) document.body.classList.add("con-barra"); [$("volver"), $("portapapeles")].find((b) => !b.hidden).focus(); } else rfb?.focus();
    return;
  }
  if (ev.key !== "Escape" || document.querySelector("dialog[open]")) return;
  const abierto = Object.keys(PANELES).find((b) => !$(PANELES[b]).hidden);
  if (abierto) { ev.preventDefault(); ev.stopPropagation(); panel(abierto, false); $(abierto).focus(); }
  else if (!$("teclas").hidden && (document.activeElement === $("teclado") || $("teclas").contains(document.activeElement))) { ev.preventDefault(); ev.stopPropagation(); $("teclado").click(); $("teclado").focus(); }
}, true);
$("pantalla").addEventListener("pointerdown", () => { if (panelAbierto()) panel("portapapeles", false); }, true);

// Portapapeles
let ultimo = "";
// noVNC entrega el texto con finales de línea de Windows y un cero al final, y QEMU los pega tal cual en el escritorio. Se envía limpio.
RFB.messages.extendedClipboardProvide = (sock, _, [texto]) => {
  const t = new TextEncoder().encode(texto.replace(/\r\n?/g, "\n")), d = new Uint8Array(4 + t.length);
  new DataView(d.buffer).setUint32(0, t.length); d.set(t, 4);
  const z = new Deflator().deflate(d), m = new Uint8Array(4 + z.length); m[0] = 0x10; m[3] = 1; m.set(z, 4);
  RFB.messages.clientCutText(sock, m, true);
};
const TOPE = 500000, largo = "Es demasiado largo para el portapapeles. Pásalo en un archivo.";      // con más de 1 MB, el servidor corta la pantalla
let lee = false; navigator.permissions?.query({ name: "clipboard-read" }).then(() => { lee = true; }).catch(() => {});      // Firefox y Safari no dejan leerlo sin preguntar cada vez: allí se pega a mano
const auto = () => isSecureContext && !!navigator.clipboard && $("auto").checked && propio() && !$("mirar").checked;
$("auto").checked = guardado("auto", "1") === "1"; $("auto").onchange = () => guardar("auto", $("auto").checked ? "1" : "");
$("auto-caja").hidden = !isSecureContext; $("auto-no").hidden = isSecureContext;
async function traer() {       // al volver a la página, lo copiado fuera entra en el escritorio
  if (!rfb || !lee || !auto() || !document.hasFocus()) return;
  const t = await navigator.clipboard.readText().catch(() => ""); if (t && t !== ultimo) { ultimo = t; if (t.length > TOPE) return decir(largo); rfb?.clipboardPasteFrom(t); $("texto").value = t; }
}
addEventListener("focus", traer); $("pantalla").addEventListener("pointerenter", traer);
$("enviar").onclick = () => { if ($("texto").value.length > TOPE) return decir(largo); rfb?.clipboardPasteFrom($("texto").value); panel("portapapeles", false); decir("Texto enviado. Pégalo con Ctrl+V."); setTimeout(() => { if (rfb) decir("Conectado"); }, 4000); };

// Imagen y tamaño
const CALIDAD = { nitida: [9, 2], normal: [7, 1], fluida: [2, 6] };
$("calidad").value = guardado("calidad", "normal"); $("tamano").value = guardado("tamano", "ventana");
// Con las teclas abiertas en una pantalla táctil, o con el teclado del teléfono fuera, el escritorio solo se ve más pequeño:
// cambiar de resolución recolocaría las ventanas.
const teclasEnTactil = () => !$("teclas").hidden && matchMedia("(pointer:coarse)").matches;
function aplicar() {
  if (!rfb) return;
  [rfb.qualityLevel, rfb.compressionLevel] = CALIDAD[$("calidad").value] || CALIDAD.normal;
  rfb.viewOnly = $("mirar").checked || !manda; rfb.resizeSession = !tapado && !teclasEnTactil() && $("tamano").value === "ventana" && !rfb.viewOnly && !!propio();      // el tamaño lo pone la ventana de su dueño
  document.body.classList.toggle("solo-mira", rfb.viewOnly);
}
// El teclado del teléfono tapa la página sin encogerla. La consola se queda en lo que se ve.
let tapado = false;
visualViewport?.addEventListener("resize", () => {
  const v = visualViewport; tapado = v.scale === 1 && v.height < innerHeight - 1;
  aplicar(); document.body.classList.toggle("tapado", tapado); document.body.style.height = tapado ? v.height + "px" : "";
});
// Girar el móvil sí cambia la resolución, con las teclas fuera o sin ellas, y se pide aquí: noVNC no pide nada mientras espera
// respuesta a otra petición, y si el servidor contesta «petición reenviada» no vuelve a preguntar, así que la del giro se perdía.
// Se espera a que la ventana se quede quieta, y con las teclas o el teclado del teléfono fuera se mide un momento sin ellos.
let anchoVentana = innerWidth, trasGiro;
addEventListener("resize", () => {
  if (innerWidth === anchoVentana) return;
  anchoVentana = innerWidth;
  clearTimeout(trasGiro); trasGiro = setTimeout(pedirVentana, 300);
});
function pedirVentana() {
  if (!rfb?._supportsSetDesktopSize || rfb.viewOnly || !propio() || $("tamano").value !== "ventana") return;
  const c = document.body.classList, alto = document.body.style.height;
  c.add("midiendo"); c.remove("tapado"); document.body.style.height = "";
  const r = $("pantalla").getBoundingClientRect();
  c.remove("midiendo"); c.toggle("tapado", tapado); document.body.style.height = alto;
  RFB.messages.setDesktopSize(rfb._sock, Math.floor(r.width), Math.floor(r.height), rfb._screenID, rfb._screenFlags);
}
// noVNC solo sabe ajustar a la ventana. Para un tamaño fijo se manda la misma orden con otras medidas.
function medir() {
  const m = /^(\d+)x(\d+)$/.exec($("tamano").value), c = $("pantalla").querySelector("canvas");
  if (!m || !rfb?._supportsSetDesktopSize || rfb.viewOnly || !propio() || c.width === +m[1] && c.height === +m[2]) return;
  RFB.messages.setDesktopSize(rfb._sock, +m[1], +m[2], rfb._screenID, rfb._screenFlags);
}
$("calidad").onchange = () => { guardar("calidad", $("calidad").value); aplicar(); };
$("tamano").onchange = () => { guardar("tamano", $("tamano").value); aplicar(); medir(); };
$("mirar").onchange = () => { aplicar(); medir(); };

// Sonido. En un escritorio propio empieza con el primer clic o tecla; en el de otra persona, solo si se pide.
const sonido = new Sonido(base + "/sonido", protocolos);
sonido.vol = +guardado("volumen", "80") / 100; $("volumen").value = sonido.vol * 100;
const pintarSonido = () => { const si = sonido.quiere && sonido.vol > 0; $("altavoz").replaceChildren(icono(si ? "sonido" : "mudo"), h("span", {}, "Sonido")); $("altavoz").setAttribute("aria-pressed", si); $("altavoz").title = si ? "Silenciar" : "Activar el sonido"; };
sonido.alCambiar = pintarSonido; pintarSonido();
$("altavoz").onclick = () => { const si = !(sonido.quiere && sonido.vol > 0); if (si) { if (!sonido.vol) { sonido.volumen(0.8); $("volumen").value = 80; } sonido.encender(); } else sonido.apagar(); guardar("sonido", si ? "1" : ""); pintarSonido(); rfb?.focus(); };
$("volumen").oninput = () => { sonido.volumen($("volumen").value / 100); guardar("volumen", $("volumen").value); if (sonido.vol && !sonido.quiere) sonido.encender(); pintarSonido(); };
const gesto = (ev) => { if (!rfb || ev.target.closest?.("#sonido")) return; for (const t of ["pointerup", "keydown"]) removeEventListener(t, gesto, true); if (propio() && info?.sonido && guardado("sonido", "1") && !sonido.quiere) { sonido.encender(); pintarSonido(); } };
for (const t of ["pointerup", "keydown"]) addEventListener(t, gesto, true);

// Teclas especiales. Las de sujetar se quedan puestas hasta la siguiente tecla.
const sujetas = new Set(), SUJETAR = [["Ctrl", "ControlLeft"], ["Alt", "AltLeft"], ["Mayús", "ShiftLeft"], ["AltGr", "AltRight"], ["Windows", "MetaLeft"]];
const soltar = () => { sujetas.clear(); pintarTeclas(); }, dar = (...codes) => { if (!rfb) return; pulsar(rfb, [...sujetas, ...codes]); soltar(); };
const tecla = (t, f, mas = {}) => h("button", { ...mas, onpointerdown: (ev) => ev.preventDefault(), onclick: f }, t);      // sin perder el foco, para que no se cierre el teclado táctil
function pintarTeclas() {
  const una = (t, c = t) => tecla(t, () => dar(c)), grupo = (t, ...l) => h("div", { class: "fila", role: "group", "aria-label": t }, l);
  $("teclas").replaceChildren(
    grupo("Sujetar", tecla([icono("teclado"), "Escribir"], () => $("tactil").focus(), { class: "escribe" }), SUJETAR.map(([t, c]) => tecla(t, () => { if (!sujetas.delete(c)) sujetas.add(c); pintarTeclas(); }, { "aria-pressed": String(sujetas.has(c)) }))),
    grupo("Teclas", una("Esc", "Escape"), una("Tab"), una("Supr", "Delete"), una("Inicio", "Home"), una("Fin", "End"), una("RePág", "PageUp"), una("AvPág", "PageDown"), [["←", "ArrowLeft", "Izquierda"], ["↑", "ArrowUp", "Arriba"], ["↓", "ArrowDown", "Abajo"], ["→", "ArrowRight", "Derecha"]].map(([t, c, n]) => tecla(t, () => dar(c), { "aria-label": n }))),
    grupo("Funciones", [...Array(12)].map((_, i) => una("F" + (i + 1)))),
    grupo("Combinaciones que se queda el navegador", [["Ctrl+Alt+Supr", "ControlLeft", "AltLeft", "Delete"], ["Alt+Tab", "AltLeft", "Tab"], ["Alt+F4", "AltLeft", "F4"], ["Ctrl+W", "ControlLeft", "KeyW"], ["Ctrl+T", "ControlLeft", "KeyT"], ["Ctrl+N", "ControlLeft", "KeyN"], ["Ctrl+Mayús+Esc", "ControlLeft", "ShiftLeft", "Escape"], ["Impr Pant", "PrintScreen"]].map(([t, ...c]) => tecla(t, () => { sujetas.clear(); dar(...c); }))));
}
$("teclado").onclick = () => { const abre = $("teclas").hidden; $("teclas").hidden = !abre; $("teclado").setAttribute("aria-expanded", abre); if (abre) { pintarTeclas(); if (matchMedia("(pointer:coarse)").matches) $("tactil").focus(); } else { sujetas.clear(); rfb?.focus(); } aplicar(); };
tactil($("tactil"), (t) => { if (!rfb || rfb.viewOnly) return; escribir(rfb, t, [...sujetas]); if (sujetas.size) soltar(); });

// Otras formas de abrir
function otrasFormas() {
  const l = libre ? [] : (info.visores || []).filter((v) => v !== "navegador");
  if ($("otros-botones").childElementCount !== l.length) $("otros-botones").replaceChildren(...l.map((v) => h("button", { class: "suave", onclick: () => abrirCon(v) }, COMO[v])));
  $("otros").hidden = !l.length;
}
async function abrirCon(v) {
  try { const d = await api(`visores/${encodeURIComponent(id)}/${v}`, "POST"); descargar(d.nombre, d.contenido, d.tipo); recordar(yo.id, id, v); panel("opciones", false); ayudaDe(v, d.nombre); }
  catch (e) { const d = dialogo("No se ha podido abrir", h("p", {}, e.message), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar"))); }
}
$("reinicio").onclick = () => {
  const d = dialogo("Forzar el reinicio", h("p", {}, "Se corta la corriente y el escritorio vuelve a arrancar. Se pierde lo que no esté guardado."), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"),
    h("button", { class: "fuerte", onclick: async () => { d.close(); try { await accion("reiniciar"); decir("Arrancando…"); } catch (e) { decir(e.message); } } }, "Reiniciar")));
};

$("completa").hidden = !document.fullscreenEnabled;       // en un iPhone no existe
$("completa").onclick = async () => {
  if (document.fullscreenElement) return document.exitFullscreen();
  await document.documentElement.requestFullscreen(); navigator.keyboard?.lock?.().catch(() => {}); rfb?.focus();
};
document.addEventListener("fullscreenchange", () => { const si = !!document.fullscreenElement; document.body.classList.toggle("completa", si); document.body.classList.remove("con-barra"); $("asoma").hidden = !si; });
$("asoma").onclick = () => { document.body.classList.toggle("con-barra"); };

for (const b of document.querySelectorAll("[data-ico]")) { const t = b.textContent; b.title = t; b.replaceChildren(icono(b.dataset.ico), h("span", {}, t)); }
// En un móvil la barra ocupa varias filas: lo que va debajo de ella se coloca según lo que mida, para no taparle los botones.
new ResizeObserver(([x]) => document.body.style.setProperty("--alto-barra", x.target.offsetHeight + "px")).observe(document.querySelector(".barra"));
document.documentElement.dataset.tema = localStorage.getItem("tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
if (libre) { $("volver").hidden = $("corte-volver").hidden = true; addEventListener("hashchange", () => location.reload()); }
// Si el portal no contesta tres veces seguidas, la imagen está parada aunque el navegador no se haya enterado del corte.
let fallos = 0;
setInterval(() => { if (rfb) consultar().then((e) => { fallos = 0; if (e?.estado === "apagando") decir("Apagando…"); if (e?.estado === "listo" && $("estado").textContent === "Arrancando…") decir("Conectado"); })
  .catch((e) => { if (e.codigo || !rfb || ++fallos < 3) return; fallos = 0; const v = rfb; rfb = null; avisa("cortado"); v.disconnect(); reintentar("Se ha cortado la conexión"); }); }, 5000);
if (!libre) try { preparar(paraPartes); } catch (e) { console.error(e); }
conectar();
