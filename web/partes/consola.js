// Lo que el aula añade a la consola. El servidor cuenta la situación por un canal; aquí solo se pinta: quien manda se decide allí.
import { cuidar, enviado, h } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { verEmision } from "./emision.js";
import { tareaAlumno } from "./tarea.js";
import { prepararDibujo } from "./tinta.js";
import { botones as dePareja, chapas as parejas } from "./copiloto-consola.js";

// Si se llega desde el aula, se pasa de una pantalla a otra de las que allí se veían, con los botones o con las flechas.
function recorrido(c) {
  let l = [];
  if (new URLSearchParams(location.search).get("aula") !== "1") return;
  try { l = JSON.parse(sessionStorage.getItem("aula-recorrido")) || []; } catch { return; }
  const n = Array.isArray(l) ? l.findIndex((x) => x?.[0] === c.id) : -1;
  if (n < 0) return;
  // Se empieza mirando: «#controlar» no pasa a la siguiente.
  const ir = (paso) => l.length > 1 && location.replace("/consola?id=" + encodeURIComponent(l[(n + paso + l.length) % l.length][0]) + "&aula=1");
  const flecha = (paso, t, signo) => h("button", { class: "suave", "aria-label": t, title: t, disabled: l.length < 2, onclick: () => ir(paso) }, signo);
  c.barra.parentNode.insertBefore(h("span", { class: "recorrido", role: "group", "aria-label": "Pantallas del aula" }, flecha(-1, "Pantalla anterior", "‹"), h("span", {}, `${l[n][1]} · ${n + 1} de ${l.length}`), flecha(1, "Pantalla siguiente", "›")), c.barra);
  for (const x of ["volver", "corte-volver"]) { const a = document.getElementById(x); if (a) a.href = "/#aula"; }
  document.getElementById("corte-volver").textContent = "Volver al aula";
  // Las flechas no se le quitan a quien escribe ni a quien está usando el escritorio.
  addEventListener("keydown", (ev) => {
    const paso = { ArrowLeft: -1, ArrowRight: 1 }[ev.key];
    if (!paso || ev.defaultPrevented || ev.repeat || ev.ctrlKey || ev.altKey || ev.metaKey || ev.shiftKey) return;
    if (ev.target.closest?.("input,textarea,select,[contenteditable],dialog") || document.querySelector("dialog[open]") || document.body.classList.contains("controlando") || c.rfb && !c.rfb.viewOnly) return;
    ev.preventDefault(); ir(paso);
  });
}

export function preparar(c) {
  const senales = h("span", { class: "senales" }), botones = h("span", { class: "extras" }), capa = h("section", { class: "capa", hidden: true, "aria-live": "assertive" }), notas = h("div", { class: "notas", role: "log", "aria-label": "Mensajes" }), panel = h("section", { class: "panel-pp tareas-pp", hidden: true, "aria-label": "Tareas" });
  let s = null, ws, estrenada = false, muestra = null, pequena = false, manda = null;
  c.barra.prepend(senales, botones); document.body.append(capa, notas, panel); recorrido(c);
  const orden = async (ruta, cuerpo, bien) => { try { await c.api(ruta, "POST", cuerpo); if (bien) c.decir(bien); return true; } catch (e) { nota(e.message); } c.rfb?.focus(); };
  const nota = (t) => { const n = h("div", { class: "nota mal", role: "alert" }, t); notas.append(n); setTimeout(() => n.remove(), 8000); };
  const tinta = prepararDibujo(c, nota);
  const chapa = (i, t, clase = "") => h("span", { class: "senal " + clase }, icono(i), t);
  const boton = (i, t, f, mas = {}) => h("button", { onclick: f, ...mas }, i && icono(i), t);
  const modo = (m) => orden("aula/modo", { escritorio: c.id, modo: m });

  function mandar() {
    if (!s) return;
    const puede = s.copiloto ? !!s.pareja?.mando && !s.parada : s.propia ? !s.bloqueo && s.pareja?.turno !== "copiloto" : s.modo === "controlar";
    document.body.classList.toggle("controlando", !s.propia && puede);
    c.mandar(puede);
    if (!c.rfb) return;
    if (puede && manda === false) c.rfb.focus();
    manda = puede;
  }
  // «asistente» y «asistente-mira»: el programa de IA de esa persona, sin que ella tenga por qué estar delante.
  const esta = (q) => q.modo === "asistente" ? `El asistente de IA de ${q.nombre} está trabajando en tu escritorio` : q.modo === "asistente-mira" ? `El asistente de IA de ${q.nombre} está mirando tu pantalla` : `${q.nombre} está ${q.modo === "controlar" ? "controlando tu escritorio" : "mirando tu pantalla"}`;
  function pintarSenales() {
    const l = [];
    if (s.propia) {
      for (const q of s.dentro) l.push(chapa(["controlar", "asistente"].includes(q.modo) ? "puntero" : "ojo", esta(q), "viva"));
      if (s.mostrada) l.push(chapa("mostrar", s.vigilada ? "Tu pantalla se está mostrando a la clase" : `Mostrando esta pantalla a «${s.mostrada}»`, "viva"));
      if (s.recogiendo) l.push(chapa("bajar", `Recogiendo tus archivos de «${s.recogiendo}»`, "viva"));
      if (s.vigilada && !s.dentro.length) l.push(chapa("ojo", "Tu docente puede ver esta pantalla"));
    } else {
      l.push(chapa("ojo", "Pantalla de " + s.de));
      for (const q of s.dentro) if (!s.copiloto) l.push(chapa(q.modo === "controlar" ? "puntero" : "ojo", q.modo.startsWith("asistente") ? `El asistente de IA de ${q.nombre}` : `También ${q.nombre}`));
      if (s.mostrada) l.push(chapa("mostrar", `A la vista de «${s.mostrada}»`, "viva"));
      if (s.parada) l.push(chapa("candado", "Clase parada"));
    }
    l.push(...parejas(s, chapa));
    senales.replaceChildren(...l);
  }
  let puestos = "";
  function pintarBotones() {
    // Solo se repinta lo del copiloto cuando cambia: si no, el desplegable se cerraría solo.
    const clave = JSON.stringify([s.pareja, s.invitar, s.propia, s.modo, s.ayuda, s.tareas, panel.hidden]);
    if (clave === puestos) return;
    puestos = clave;
    if (s.copiloto) return botones.replaceChildren(...dePareja(c, s, orden));
    if (!s.propia) return botones.replaceChildren(h("span", { class: "segmentos", role: "group", "aria-label": "Qué puedes hacer en esta pantalla" }, boton("ojo", "Solo mirar", () => modo("mirar"), { "aria-pressed": String(s.modo === "mirar") }), boton("puntero", "Controlar", () => modo("controlar"), { "aria-pressed": String(s.modo === "controlar") })),
      ...(s.ayuda ? [boton("mano", "Ayuda atendida", () => orden(`ayuda/${s.ayuda.id}/atendida`))] : []), boton("mensaje", "Mensaje", escribir), ...dePareja(c, s, orden));
    if (!s.vigilada) return botones.replaceChildren(...dePareja(c, s, orden));
    const faltan = s.tareas.filter((t) => t.recoge && !t.entrega_cuando).length;
    botones.replaceChildren(...dePareja(c, s, orden), boton("mano", s.ayuda ? `Ayuda pedida: ${s.ayuda.puesto === 1 ? "te toca" : `puesto ${s.ayuda.puesto}`}` : "Pedir ayuda", () => orden("ayuda", { escritorio: c.id, pedir: !s.ayuda }), { "aria-pressed": String(!!s.ayuda), title: s.ayuda ? "Pulsa para cancelar" : "Avisa a tu docente" }),
      ...(s.tareas.length ? [boton("tareas", faltan ? `Tareas (${faltan})` : "Tareas", () => { panel.hidden = !panel.hidden; pintarPanel(); }, { "aria-expanded": String(!panel.hidden) })] : []));
  }
  function pintarPanel() {
    if (panel.hidden) return;
    if (!s?.tareas?.length) { panel.hidden = true; return; }
    panel.replaceChildren(h("div", { class: "entre" }, h("h2", {}, "Tareas"), h("button", { class: "suave", onclick: () => { panel.hidden = true; pintarBotones(); c.rfb?.focus(); } }, "Cerrar")), ...s.tareas.map((t) => tareaAlumno(t, () => orden(`tareas/${t.id}/entregar`, { escritorio: c.id }, "Entregando tu carpeta."))));
  }
  // Parar la clase y enseñar una pantalla comparten capa: si coinciden, se ve la pantalla con el aviso encima.
  function pintarCapa() {
    const m = s.muestra, b = s.bloqueo;
    if (muestra && muestra.id !== m?.escritorio) { muestra.v.parar(); muestra = null; }
    if (m && !muestra) { muestra = { id: m.escritorio, v: verEmision(m.escritorio) }; pequena = false; }
    capa.hidden = !m && !b;
    if (capa.hidden) return capa.replaceChildren();
    const chica = !b && pequena; capa.classList.toggle("chica", chica); capa.classList.toggle("sola", !m);
    const texto = m ? (m.ajena ? `Pantalla de ${m.titular}` : `Pantalla de ${m.de}`) : `${b.de} ha parado la clase un momento. Tu escritorio sigue como lo has dejado.`;
    const cabeza = h("div", { class: "rotulo-capa" }, b && icono("candado"), h("div", { class: "hueco" }, b && h("h1", {}, "Atención, por favor"), h("p", {}, texto)), m && !b && h("button", { onclick: () => { pequena = !pequena; pintarCapa(); c.rfb?.focus(); } }, chica ? "Ampliar" : "Hacer pequeña"));
    // El lienzo no se mueve si ya está puesto: moverlo lo haría parpadear.
    if (m && capa.lastChild === muestra.v.nodo) capa.firstChild.replaceWith(cabeza); else capa.replaceChildren(cabeza, ...(m ? [muestra.v.nodo] : []));
  }
  const pintarNotas = () => notas.replaceChildren(...[...s.mensajes || []].reverse().map((m) => h("div", { class: "nota guia franjas" }, icono("mensaje"), h("span", { class: "hueco" }, h("strong", {}, m.de + ": "), m.texto), h("button", { class: "suave", onclick: () => orden("mensajes/leidos", { ids: [m.id] }) }, "Entendido"))));
  function escribir() {
    const campo = h("input", { maxlength: 300, required: true, "aria-label": "Mensaje", autocomplete: "off", placeholder: "Aparece encima de su escritorio" }), d = cuidar(h("dialog", { "aria-label": "Mensaje" }, h("h2", {}, "Mensaje para " + s.de),
      h("form", { onsubmit: async (ev) => { ev.preventDefault(); const f = ev.target; d.close(); if (await orden("mensajes", { escritorio: c.id, texto: campo.value }, "Mensaje enviado.")) enviado(f); } }, h("p", {}, campo), h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { type: "submit" }, "Enviar")))), () => c.rfb?.focus());
    document.body.append(d); d.showModal(); campo.focus();
  }
  function llega(x) {
    s = x;
    if (!estrenada) {                                 // cada vez que se entra, se empieza mirando salvo que se haya pedido controlar
      estrenada = true;
      const quiere = location.hash === "#controlar" ? "controlar" : "mirar";
      if (!s.propia && !s.copiloto && s.modo !== quiere) modo(quiere);
      history.replaceState(null, "", location.pathname + location.search);
    }
    mandar(); pintarSenales(); pintarBotones(); pintarPanel(); pintarCapa(); pintarNotas(); tinta.situacion(s);
  }
  function abrir() {                                  // solo si el escritorio existe para quien mira
    // Cortado de copiloto: no se quedan sus chapas ni sus botones.
    if (!c.info && s?.copiloto) { s = null; puestos = ""; senales.replaceChildren(); botones.replaceChildren(); ws?.close(); }
    if (ws || !c.info) return;
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/escritorios/${encodeURIComponent(c.id)}/aula`);
    ws.onmessage = (ev) => llega(JSON.parse(ev.data));
    ws.onclose = () => { ws = null; setTimeout(abrir, 2500); };
  }
  c.al("conectado", mandar);
  // En pantalla completa no hay barra, pero quien te mira se tiene que seguir viendo.
  document.addEventListener("fullscreenchange", () => { if (document.fullscreenElement) document.body.append(senales); else c.barra.prepend(senales); senales.classList.toggle("flota", !!document.fullscreenElement); });
  c.al("datos", abrir);
}
