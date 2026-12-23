// Escritorio remoto (RDP) sin salir del navegador. El protocolo es de IronRDP; la contraseña va de aquí a la máquina y no se guarda en ningún sitio.
import { api, avisar, dialogo, formulario, h, puerta } from "./nucleo.js";

const id = new URLSearchParams(location.search).get("id") || "", $ = (x) => document.getElementById(x), lienzo = $("lienzo"), tela = $("pantalla");
document.documentElement.dataset.tema = localStorage.getItem("tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
let motor = null, sesion = null, saliendo = false;

// Lugar de cada tecla en el teclado (no la letra): la distribución se la dice a la máquina keyboardLayout.
const FILAS = { 0x01: "Escape Digit1 Digit2 Digit3 Digit4 Digit5 Digit6 Digit7 Digit8 Digit9 Digit0 Minus Equal Backspace Tab KeyQ KeyW KeyE KeyR KeyT KeyY KeyU KeyI KeyO KeyP BracketLeft BracketRight Enter ControlLeft KeyA KeyS KeyD KeyF KeyG KeyH KeyJ KeyK KeyL Semicolon Quote Backquote ShiftLeft Backslash KeyZ KeyX KeyC KeyV KeyB KeyN KeyM Comma Period Slash ShiftRight NumpadMultiply AltLeft Space CapsLock F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 - ScrollLock Numpad7 Numpad8 Numpad9 NumpadSubtract Numpad4 Numpad5 Numpad6 NumpadAdd Numpad1 Numpad2 Numpad3 Numpad0 NumpadDecimal - - IntlBackslash F11 F12",
  0xE047: "Home ArrowUp PageUp - ArrowLeft - ArrowRight - End ArrowDown PageDown Insert Delete" };
const TECLA = { NumpadEnter: 0xE01C, ControlRight: 0xE01D, NumpadDivide: 0xE035, PrintScreen: 0xE037, AltRight: 0xE038, NumLock: 0xE045, Pause: 0xE046, MetaLeft: 0xE05B, MetaRight: 0xE05C, ContextMenu: 0xE05D };
for (const [n, f] of Object.entries(FILAS)) f.split(" ").forEach((c, i) => { if (c !== "-") TECLA[c] = +n + i; });
const DISTRIBUCION = { en: 0x0409, "en-GB": 0x0809, fr: 0x040C, de: 0x0407, it: 0x0410, pt: 0x0816 }, ESPANOL = 0x040A;       // la 0C0A es la misma, pero xrdp no la conoce

const manda = (...l) => { if (!sesion || !l.length) return; const t = new motor.Backend.InputTransaction(); l.forEach((x) => t.addEvent(x)); try { sesion.applyInputs(t); } catch { /* se está cerrando */ } };
const D = () => motor.Backend.DeviceEvent;
const sitio = (ev) => { const r = tela.getBoundingClientRect(), x = (ev.clientX - r.left) * tela.width / r.width, y = (ev.clientY - r.top) * tela.height / r.height; return D().mouseMove(Math.max(0, Math.min(tela.width - 1, Math.round(x))), Math.max(0, Math.min(tela.height - 1, Math.round(y)))); };
const medida = () => ({ width: Math.max(640, Math.min(3840, lienzo.clientWidth)) & ~3, height: Math.max(480, Math.min(2160, lienzo.clientHeight)) & ~1 });

function tecla(ev) {
  const n = TECLA[ev.code];
  if (ev.ctrlKey && ev.code === "KeyV" && ev.type === "keydown" && !ev.repeat) return;       // deja que el navegador pegue: lo recoge «paste» y teclea después
  ev.preventDefault(); if (n) manda(ev.type === "keydown" ? D().keyPressed(n) : D().keyReleased(n));
}
function oir() {
  tela.addEventListener("keydown", tecla); tela.addEventListener("keyup", tecla);
  tela.addEventListener("blur", () => { try { sesion?.releaseAllInputs(); } catch { /* cerrada */ } });
  tela.addEventListener("focus", () => { navigator.clipboard?.readText?.().then(deAqui).catch(() => {}); });
  tela.addEventListener("pointermove", (ev) => manda(sitio(ev)));
  tela.addEventListener("pointerdown", (ev) => { ev.preventDefault(); tela.focus(); tela.setPointerCapture(ev.pointerId); manda(sitio(ev), D().mouseButtonPressed(ev.button)); });
  tela.addEventListener("pointerup", (ev) => { ev.preventDefault(); manda(sitio(ev), D().mouseButtonReleased(ev.button)); });
  tela.addEventListener("contextmenu", (ev) => ev.preventDefault());
  tela.addEventListener("wheel", (ev) => { ev.preventDefault(); const v = ev.deltaY !== 0; manda(D().wheelRotations(v, -(v ? ev.deltaY : ev.deltaX), ev.deltaMode)); }, { passive: false });
  document.addEventListener("paste", async (ev) => {
    if (!sesion || document.activeElement !== tela) return;
    ev.preventDefault(); await deAqui(ev.clipboardData.getData("text/plain")); manda(D().keyPressed(TECLA.KeyV), D().keyReleased(TECLA.KeyV));
  });
  let espera; new ResizeObserver(() => { clearTimeout(espera); espera = setTimeout(() => { const m = medida(); if (sesion && (m.width !== tela.width || m.height !== tela.height)) try { sesion.resize(m.width, m.height, 100); } catch { /* la máquina no cambia de tamaño: se ve ajustada */ } }, 400); }).observe(lienzo);
}
// Portapapeles. «aqui» es lo último que se sabe del de este equipo: solo pasa a la máquina cuando cambia, para no pisar lo que se ha copiado en ella.
const TOPE = 500000; let aqui = null, remoto = "", deElla = false;
async function deAqui(t) {
  if (!t || t === aqui) return;
  const suyo = deElla && aqui === null; aqui = t; deElla = false;
  if (!suyo) await pega(t);
}
function aEsteEquipo(t) {
  const bien = () => { aqui = t; deElla = false; }, viejo = () => {       // sin HTTPS no hay navigator.clipboard, pero sí esto, si se acaba de pulsar algo
    let hecho = false; const f = (ev) => { ev.clipboardData.setData("text/plain", t); ev.preventDefault(); hecho = true; };
    document.addEventListener("copy", f); try { document.execCommand("copy"); } catch { /* no se puede */ } document.removeEventListener("copy", f); hecho ? bien() : deElla = true;
  };
  navigator.clipboard ? navigator.clipboard.writeText(t).then(bien, viejo) : viejo();
}
async function pega(texto) {
  if (!sesion || !texto) return;
  if (texto.length > TOPE) return avisar("Es demasiado largo para el portapapeles. Pásalo en un archivo.", true);
  remoto = texto; const c = new motor.Backend.ClipboardData(); c.addText("text/plain", texto); await sesion.onClipboardPaste(c);
}
function copiado(c) { for (const x of c.items()) if (x.mimeType() === "text/plain") { remoto = x.value(); aEsteEquipo(remoto); } }
$("portapapeles").onclick = () => {
  const t = h("textarea", { rows: 6, "aria-label": "Texto del portapapeles" }), d = dialogo("Portapapeles", h("p", { class: "tenue" }, "Aquí está lo último que has copiado en el escritorio. Para llevar algo a él, pégalo aquí y envíalo."), t,
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"), h("button", { onclick: async () => { const x = t.value; if (!x) return d.close(); aEsteEquipo(x); await pega(x); d.close(); tela.focus(); avisar("Texto enviado. Pégalo con Ctrl+V."); } }, "Enviar al escritorio")));
  t.value = remoto; t.focus(); t.select();
};

const CODIGO = { 16386: "El escritorio remoto no responde. Espera un momento y vuelve a probar." };
function porque(e) {
  const k = e?.kind?.(), d = e?.rdcleanpathDetails?.();
  if (d?.errorCode && CODIGO[d.errorCode]) return CODIGO[d.errorCode];
  if ([1, 2].includes(k)) return "El usuario o la contraseña no son correctos.";
  if (k === 3) return "Ese usuario no puede entrar por escritorio remoto. En Windows tiene que estar en el grupo «Usuarios de escritorio remoto».";
  if (k === 6) return "La máquina y el navegador no se ponen de acuerdo en la seguridad. Usa el programa de escritorio remoto.";
  if (k === 5) return "Se ha cortado la conexión con Pupitre. Vuelve a probar.";
  console.warn(e?.backtrace?.() || e); return "No se ha podido entrar. Comprueba el usuario y la contraseña, y vuelve a probar.";
}

// Cada conexión lleva un billete nuevo de un solo uso: al volver a entrar se comprueba otra vez el permiso.
const cargar = async () => { x = { ...await api(`entradas/${encodeURIComponent(id)}/rdp`, "POST", {}), hasta: Date.now() + 45000 }; };
async function conectar({ usuario, clave = "" }) {
  try { if (!x.billete || Date.now() > x.hasta) await cargar(); } catch (e) { return preguntar(e.message, true); }
  const billete = x.billete; x.billete = "";
  if (!motor) { motor = await import("/web/ironrdp/iron-remote-desktop-rdp.js"); await motor.init("warn"); oir(); }
  $("app").hidden = true; $("remoto").hidden = false;
  const m = medida(), idioma = navigator.language || "es", [dominio, corto] = usuario.includes("\\") ? usuario.split("\\", 2) : ["", usuario];
  tela.width = m.width; tela.height = m.height; aqui = null; remoto = ""; deElla = false; saliendo = false;
  try {
    const con = new motor.Backend.SessionBuilder().username(corto).password(clave).serverDomain(dominio).destination("escritorio:3389").authToken(billete)
      .proxyAddress(`${location.origin.replace("http", "ws")}/api/entradas/${encodeURIComponent(id)}/rdp`).desktopSize(new motor.Backend.DesktopSize(m.width, m.height)).renderCanvas(tela)
      .setCursorStyleCallback((clase, url, x, y) => { tela.style.cursor = clase === "url" ? `url(${url}) ${x} ${y}, default` : clase === "none" ? "none" : "default"; }).setCursorStyleCallbackContext(null)
      .remoteClipboardChangedCallback(copiado).canvasResizedCallback(() => {})
      .extension(motor.enableCredssp(x.nla)).extension(motor.displayControl(true)).extension(motor.clientName("Pupitre")).extension(motor.keyboardLayout(DISTRIBUCION[idioma] || DISTRIBUCION[idioma.split("-")[0]] || ESPANOL));
    if (x.nla) con.extension(motor.credentialsCallback(() => ({ username: corto, password: clave, domain: dominio || undefined })));
    const s = await con.connect(); sesion = s; clave = ""; tela.focus();
    const fin = await s.run(); sesion = null;
    if (!saliendo) preguntar(`La sesión ha terminado. ${/logoff|logged off|user/i.test(fin.reason()) ? "" : "Puedes volver a entrar."}`.trim());
  } catch (e) { const dentro = sesion; sesion = null; if (!saliendo) preguntar(dentro ? "Se ha cortado la conexión con el escritorio. Vuelve a entrar." : porque(e), true); }
}

let x = null, ultimo = null;
function preguntar(aviso, mal) {
  $("remoto").hidden = true; $("app").hidden = false;
  // Sin autenticación de red (xrdp), quien pregunta el usuario y la contraseña es la propia máquina, en su pantalla.
  if (!x.nla) { if (!aviso) return conectar({ usuario: x.usuario }); return puerta(`Escritorio remoto de «${x.nombre}»`, aviso, h("div", { class: "fila" }, h("button", { onclick: () => conectar({ usuario: x.usuario }) }, "Volver a entrar"), h("a", { class: "boton suave", href: "/" }, "Volver a Pupitre"))); }
  const f = formulario([["usuario", "Usuario", { value: ultimo ?? x.usuario ?? "", autocomplete: "off", autocapitalize: "none", spellcheck: "false", maxlength: 200 }], ["clave", "Contraseña", { type: "password", autocomplete: "off", maxlength: 200 }]], "Entrar", async (d) => { ultimo = d.usuario; f.querySelector("[name=clave]").value = ""; await conectar(d); },
    h("a", { class: "boton suave", href: "/" }, "Volver a Pupitre"));
  puerta(`Entrar en «${x.nombre}»`, x.windows ? "Usa la cuenta de Windows de ese escritorio, no la de Pupitre." : "Usa la cuenta de dentro de ese escritorio, no la de Pupitre.", h("div", {}, aviso && h("p", { class: "nota" + (mal ? " mal" : ""), role: "alert" }, aviso), f),
    location.protocol !== "https:" && h("p", { class: "tenue" }, "Pupitre no usa HTTPS: entra así solo desde la red del centro."));
  f.querySelector(ultimo || x.usuario ? "[name=clave]" : "[name=usuario]").focus();
}
$("salir").onclick = () => { saliendo = true; try { sesion?.shutdown(); } catch { /* ya cerrada */ } location.href = "/"; };
$("entera").onclick = () => document.fullscreenElement ? document.exitFullscreen() : $("remoto").requestFullscreen().then(() => { tela.focus(); return navigator.keyboard?.lock?.(); }).catch(() => {});       // así Esc y Alt+Tab llegan al escritorio; mantener Esc, sale
$("cad").onclick = () => { const l = [TECLA.ControlLeft, TECLA.AltLeft, TECLA.Delete]; manda(...l.map((n) => D().keyPressed(n)), ...l.map((n) => D().keyReleased(n))); tela.focus(); };

try {
  const { persona } = await api("yo");
  if (!persona || persona.cambiar) puerta("Entra en Pupitre", "Hace falta tu cuenta. Entra y vuelve a abrir el escritorio.", h("a", { class: "boton", href: "/" }, "Entrar"));
  else { await cargar(); document.title = x.nombre + " · Pupitre"; $("nombre").textContent = x.nombre + (x.propio ? "" : " · " + x.persona); preguntar(); }
} catch (e) { puerta("No se puede abrir", e.message, h("a", { class: "boton", href: "/" }, "Volver a Pupitre")); }
