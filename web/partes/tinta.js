// Tinta encima: lo que quien enseña una pantalla dibuja sobre ella. Cada punto va de 0 a 10000 sobre el ancho y el alto de la imagen,
// así cae en el mismo sitio a cualquier tamaño. Quién puede dibujar lo decide el servidor.
import { h } from "../nucleo.js";

const COLORES = [["#e02424", "Rojo"], ["#ffc400", "Amarillo"], ["#1b6cff", "Azul"], ["#111111", "Negro"]];
const GROSORES = [["Fino", 0.004], ["Grueso", 0.012]];      // parte del ancho de la imagen
const ESCALA = 10000, POR_TRAZO = 1500, POR_MENSAJE = 128, PAUSA = 60;

export function capaTinta() {
  const nodo = h("canvas", { class: "tinta", "aria-hidden": "true" }), ctx = nodo.getContext("2d");
  let trazos = [], ancho = 0, alto = 0, pendiente = 0;
  function pintar() {
    pendiente = 0;
    const d = devicePixelRatio || 1, w = Math.round(ancho * d), a = Math.round(alto * d);
    if (nodo.width !== w || nodo.height !== a) { nodo.width = w; nodo.height = a; } else ctx.clearRect(0, 0, w, a);
    ctx.lineCap = ctx.lineJoin = "round";
    for (const { c, g, p } of trazos) {
      const x = (i) => p[i] / ESCALA * w, y = (i) => p[i + 1] / ESCALA * a, grueso = Math.max(1.5, GROSORES[g][1] * w);
      ctx.strokeStyle = ctx.fillStyle = COLORES[c][0]; ctx.lineWidth = grueso; ctx.beginPath();
      if (p.length === 2) { ctx.arc(x(0), y(0), grueso / 2, 0, 2 * Math.PI); ctx.fill(); continue; }
      ctx.moveTo(x(0), y(0));
      for (let i = 2; i < p.length; i += 2) ctx.lineTo(x(i), y(i));
      ctx.stroke();
    }
  }
  const repintar = () => { pendiente ||= requestAnimationFrame(pintar); };
  return {
    nodo, repintar,
    get trazos() { return trazos; }, set trazos(l) { trazos = l; repintar(); },
    colocar(x, y, w, a) { Object.assign(nodo.style, { left: x + "px", top: y + "px", width: w + "px", height: a + "px" }); ancho = w; alto = a; repintar(); },
    poner({ tinta, limpia }) {                              // lo que manda la emisión: trazos nuevos o puntos que alargan uno
      if (limpia) trazos = [];
      for (const { i, c, g, p } of tinta) if (trazos[i]) trazos[i].p.push(...p); else trazos[i] = { c, g, p };
      repintar();
    },
  };
}

// En la consola de quien enseña: la capa va sobre la pantalla del escritorio y solo recoge el ratón mientras se dibuja.
export function prepararDibujo(c, avisa) {
  const ruta = `escritorios/${encodeURIComponent(c.id)}/tinta`, capa = capaTinta();
  let mostrada = null, puede = false, dibujando = false, color = 0, grosor = 0, numero = Math.floor(Math.random() * 1e9), actual = null, puntero = null, cola = [], enviando = false, quiere = location.hash === "#dibujar";
  capa.nodo.classList.add("tinta-mesa"); capa.nodo.hidden = true;
  const entrar = h("button", { type: "button", hidden: true, "aria-pressed": "false", title: "Dibuja sobre la pantalla que ve la clase", onclick: () => dibujando ? dejar() : empezar() }, "Dibujar");
  const elegibles = (nombre, lista, clase, elegir) => h("span", { class: "tinta-grupo", role: "group", "aria-label": nombre }, lista.map(([t], i) => h("button", {
    type: "button", class: clase + " " + clase + i, "aria-pressed": String(!i), "aria-label": clase === "tinta-color" ? t : null, title: t, onclick: (ev) => {
      elegir(i); for (const b of ev.currentTarget.parentNode.children) b.setAttribute("aria-pressed", String(b === ev.currentTarget));
    } }, clase === "tinta-color" ? null : t)));
  const barra = h("div", { class: "tinta-barra", role: "toolbar", "aria-label": "Dibujar encima", hidden: true },
    elegibles("Color", COLORES.map(([, t]) => [t]), "tinta-color", (i) => { color = i; }),
    elegibles("Grosor", GROSORES, "tinta-grosor", (i) => { grosor = i; }),
    h("button", { type: "button", title: "Quita el último trazo (Ctrl+Z)", onclick: () => deshacer() }, "Deshacer"),
    h("button", { type: "button", title: "Quita todos tus dibujos de esta pantalla, también a quien la está viendo", onclick: () => borrar() }, "Borrar todo"),
    h("button", { type: "button", "aria-label": "Cambiar la barra de sitio", title: "Pasa esta barra arriba o abajo", onclick: () => barra.classList.toggle("arriba") }, "Mover"),
    h("button", { type: "button", class: "tinta-fin", title: "Vuelve a usar el escritorio (Esc). El dibujo se queda", onclick: () => dejar() }, "Dejar de dibujar"));
  c.barra.append(entrar); document.body.append(capa.nodo, barra);

  function colocar() {
    const lienzo = c.pantalla.querySelector("canvas");
    capa.nodo.hidden = !puede || !lienzo;
    if (capa.nodo.hidden) return;
    const r = lienzo.getBoundingClientRect(); capa.colocar(r.left, r.top, r.width, r.height);
  }
  const mira = new ResizeObserver(colocar);
  mira.observe(c.pantalla);
  new MutationObserver(() => { const l = c.pantalla.querySelector("canvas"); if (l) mira.observe(l); colocar(); }).observe(c.pantalla, { childList: true, subtree: true });
  addEventListener("resize", colocar); document.addEventListener("fullscreenchange", colocar);

  function empezar() {
    dibujando = true; barra.hidden = false; capa.nodo.classList.add("activa"); entrar.setAttribute("aria-pressed", "true");
    c.rfb?.blur?.(); colocar(); barra.querySelector("[aria-pressed=true]").focus();
  }
  function dejar() {
    dibujando = false; actual = puntero = null; barra.hidden = true; capa.nodo.classList.remove("activa"); entrar.setAttribute("aria-pressed", "false");
    c.rfb?.focus();
  }
  function cerrar() {
    if (dibujando) dejar();
    puede = false; cola = []; capa.trazos = []; entrar.hidden = true; colocar();
  }
  async function cargar() {
    let d = null;
    try { d = await c.api(ruta); } catch { /* sin permiso, o este servidor no tiene la tinta */ }
    if (!mostrada || !d?.dibuja) return cerrar();
    puede = true; entrar.hidden = false; actual = null; capa.trazos = d.trazos; colocar();
    if (quiere) { quiere = false; empezar(); }
  }

  const espera = (ms) => new Promise((ya) => setTimeout(ya, ms));
  // De uno en uno y en orden. Lo que se dibuja mientras tanto se junta en el siguiente mensaje.
  async function enviar() {
    if (enviando) return;
    enviando = true;
    while (cola.length) {
      const orden = cola.shift(), antes = performance.now();
      try { await c.api(ruta, "POST", orden); }
      catch (e) {
        if (e.codigo === 429) { cola.unshift(orden); await espera(500); continue; }
        cola = []; actual = puntero = null; avisa(e.codigo ? e.message : "El dibujo no ha llegado a la clase."); await cargar();
      }
      await espera(Math.max(0, PAUSA - (performance.now() - antes)));
    }
    enviando = false;
  }
  function anotar(x, y) {
    actual.p.push(x, y);
    const u = cola.at(-1);
    if (u?.n === actual.n && u.puntos.length < 2 * POR_MENSAJE) u.puntos.push(x, y);
    else cola.push({ que: "trazo", n: actual.n, color: actual.c, grosor: actual.g, puntos: [x, y] });
  }
  const nuevo = (tono, g) => { actual = { n: ++numero, c: tono, g, p: [] }; capa.trazos.push(actual); };
  function punto(ev) {
    const r = capa.nodo.getBoundingClientRect(), dentro = (v) => Math.min(ESCALA, Math.max(0, Math.round(v * ESCALA)));
    const x = dentro((ev.clientX - r.left) / r.width), y = dentro((ev.clientY - r.top) / r.height), [ux, uy] = actual.p.slice(-2);
    if (actual.p.length && Math.hypot(x - ux, y - uy) < 12) return;
    if (actual.p.length >= 2 * POR_TRAZO) { nuevo(actual.c, actual.g); anotar(ux, uy); }      // uno muy largo sigue en otro
    anotar(x, y);
  }
  capa.nodo.addEventListener("pointerdown", (ev) => {
    if (!dibujando || puntero !== null || ev.button !== 0) return;
    ev.preventDefault(); puntero = ev.pointerId; capa.nodo.setPointerCapture(puntero);
    nuevo(color, grosor); punto(ev); capa.repintar(); enviar();
  });
  capa.nodo.addEventListener("pointermove", (ev) => {
    if (ev.pointerId !== puntero || !actual) return;
    const l = ev.getCoalescedEvents?.() || [];
    for (const x of l.length ? l : [ev]) punto(x);
    capa.repintar(); enviar();
  });
  for (const t of ["pointerup", "pointercancel", "lostpointercapture"]) capa.nodo.addEventListener(t, (ev) => { if (ev.pointerId === puntero) actual = puntero = null; });

  function deshacer() {
    if (!capa.trazos.length) return;
    actual = puntero = null; capa.trazos.pop(); capa.repintar(); cola.push({ que: "deshacer" }); enviar();
  }
  function borrar() { actual = puntero = null; capa.trazos = []; cola = [{ que: "borrar" }]; enviar(); }
  document.addEventListener("keydown", (ev) => {
    if (!dibujando) return;
    const atras = (ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z";
    if (ev.key !== "Escape" && !atras) return;
    ev.preventDefault(); ev.stopPropagation();
    if (atras) deshacer(); else dejar();
  }, true);

  return {
    // Con cada noticia del aula: solo se pregunta al servidor cuando cambia a quién se enseña esta pantalla.
    situacion(s) {
      const ahora = (!s.vigilada && s.mostrada) || null;
      if (ahora === mostrada) return;
      mostrada = ahora;
      if (ahora) cargar(); else cerrar();
    },
  };
}
