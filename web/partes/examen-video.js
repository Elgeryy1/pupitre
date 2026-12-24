import { api, avisar, boton, dialogo, enviado, formulario, h, intentar, refrescar } from "../nucleo.js";
import { icono } from "../dibujos.js";
// Reproductor de la grabación de un examen. Son trozos sueltos en una línea de tiempo con la hora real; lo quieto se salta.
const S = "http://www.w3.org/2000/svg", s = (n, a) => { const e = document.createElementNS(S, n); for (const k in a) e.setAttribute(k, a[k]); return e; };
const hora = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const dura = (x) => { const m = Math.round(x / 60); return x < 60 ? `${Math.round(x)} s` : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
const VELOCIDADES = [1, 2, 4, 8, 16], MARGEN = 2, JUNTAR = 4;

/** Ratos en los que pasa algo: imagen nueva o una marca. Los que casi se tocan se juntan. */
export function ratos(d) {
  const l = [...d.trozos.flatMap((t) => t.activo.map((a) => [t.desde + a - MARGEN, Math.min(t.desde + a + 1 + MARGEN, t.hasta)])), ...d.marcas.map((m) => [m.cuando - MARGEN, m.cuando + MARGEN])].sort((a, b) => a[0] - b[0]), r = [];
  for (const [a, b] of l) { const u = r.at(-1); if (u && a <= u[1] + JUNTAR) u[1] = Math.max(u[1], b); else r.push([Math.max(a, d.desde), b]); }
  return r;
}
export async function ver(x, u) {
  let d; try { d = await api(`examenes/${x.id}/grabacion/${u.escritorio}`); } catch (e) { return avisar(e.message, true); }
  const T = d.trozos, R = ratos(d), largo = Math.max(1, d.hasta - d.desde), en = (t) => T.find((y) => t >= y.desde && t < y.hasta), px = (t) => (t - d.desde) / largo * 1000;
  let t = T[0].desde, anda = false, velocidad = 4, saltar = true, turno = 0;
  const [uno, dos] = [0, 1].map(() => h("video", { muted: true, playsinline: true, preload: "auto", hidden: true, disablepictureinpicture: true })); let v = uno, otro = dos;
  uno.hidden = false; uno.muted = dos.muted = true;
  const carga = (e, y) => { if (e.dataset.n !== String(y.n)) { e.dataset.n = y.n; e.src = `/api/examenes/grabacion/${d.pase}/${y.n}`; } };
  const a = (e, seg) => new Promise((bien, mal) => {             // coloca un vídeo en su segundo y espera a que tenga la imagen
    const lista = () => { e.removeEventListener("seeked", lista); bien(); };
    const pon = () => { if (Math.abs(e.currentTime - seg) < .05 && e.readyState >= 2) return bien(); e.addEventListener("seeked", lista); e.currentTime = seg; };
    if (e.error) return mal(e.error);                             // ya falló al adelantarlo
    e.onerror = () => mal(new Error("dañado"));
    if (e.readyState >= 1) pon(); else e.addEventListener("loadedmetadata", pon, { once: true });
  });
  async function ir(donde) {
    const yo = ++turno; t = Math.min(Math.max(donde, d.desde), d.hasta);
    let y = en(t);
    if (!y) {                                                       // un hueco: se dice y se sigue en el trozo siguiente
      const sig = T.find((q) => q.desde > t), ant = T.filter((q) => q.hasta <= t).at(-1);
      if (sig && ant && sig.desde - ant.hasta > 3) decir(`Sin grabación de ${hora(ant.hasta)} a ${hora(sig.desde)}`);
      if (!sig) { t = ant.hasta; parar(); y = ant; } else { y = sig; t = sig.desde; }
    }
    pinta();
    const e = v.dataset.n === String(y.n) ? v : otro; carga(e, y);
    try { await a(e, Math.max(0, Math.min(t - y.desde, (e.duration || 1e9) - .05))); } catch {
      if (yo !== turno) return;
      decir("Esta parte está dañada. Se pasa a la siguiente."); T.splice(T.indexOf(y), 1);
      return T.length ? ir(y.hasta) : parar();
    }
    if (yo !== turno) return;
    if (e !== v) { v.pause(); v.hidden = true; e.hidden = false; [v, otro] = [e, v]; }
    if (anda) { v.playbackRate = velocidad; v.play().catch(() => {}); const sig = T[T.indexOf(y) + 1]; if (sig) carga(otro, sig); }
  }
  let borra = 0;
  const cartel = h("p", { class: "cartel", role: "status", hidden: true }), decir = (texto) => { cartel.textContent = texto; cartel.hidden = false; clearTimeout(borra); borra = setTimeout(() => { cartel.hidden = true; }, 3500); };
  const play = boton("iniciar", "Reproducir", null, () => anda ? parar() : seguir()), reloj = h("strong", { class: "cuenta-atras" });
  const pon = (i, texto) => { play.replaceChildren(icono(i), texto); };
  function parar() { anda = false; v.pause(); pon("iniciar", "Reproducir"); }
  function seguir() { anda = true; pon("pausa", "Pausa"); ir(t >= T.at(-1).hasta - .5 ? d.desde : t); }
  const siguiente = () => { const r = R.find((q) => q[0] > t + 1); r ? ir(r[0]) : decir("No hay más momentos con cambios."); };
  const anterior = () => { const r = R.filter((q) => q[0] < t - 3).at(-1); ir(r ? r[0] : d.desde); };
  // Línea de tiempo: lo grabado, los ratos con cambios y las marcas
  const raya = s("line", { y1: 0, y2: 40, class: "ahora" }), linea = s("svg", { viewBox: "0 0 1000 40", preserveAspectRatio: "none", "aria-hidden": "true" });
  linea.append(...T.map((y) => s("rect", { x: px(y.desde), width: Math.max(1, px(y.hasta) - px(y.desde)), y: 14, height: 12, class: "hay" })), ...R.map(([p, q]) => s("rect", { x: px(p), width: Math.max(1.5, px(q) - px(p)), y: 10, height: 20, class: "cambia" })),
    ...d.marcas.map((m) => s("line", { x1: px(m.cuando), x2: px(m.cuando), y1: 2, y2: 38, class: "marca m-" + m.tipo })), raya);
  const barra = h("input", { type: "range", min: 0, max: Math.ceil(largo), step: 1, value: 0, "aria-label": "Momento del examen", oninput: () => ir(d.desde + +barra.value) });
  function pinta() { raya.setAttribute("x1", px(t)); raya.setAttribute("x2", px(t)); if (document.activeElement !== barra || anda) barra.value = t - d.desde; barra.setAttribute("aria-valuetext", hora(t)); reloj.textContent = hora(t); }
  const tic = setInterval(() => {
    if (!anda || v.seeking || v.readyState < 2) return;
    const y = T.find((q) => String(q.n) === v.dataset.n); if (!y) return;
    t = y.desde + v.currentTime;
    if (v.ended || t >= y.hasta) return T.at(-1) === y ? (parar(), pinta()) : ir(y.hasta + .01);
    if (saltar && !R.some(([p, q]) => t >= p && t <= q)) { const r = R.find((q) => q[0] > t); if (r) return ir(r[0]); parar(); decir("A partir de aquí no cambia nada más."); }
    pinta();
  }, 150);
  const activos = R.reduce((n, [p, q]) => n + q - p, 0);
  const marcas = h("ul", { class: "marcas" }, d.marcas.map((m) => h("li", {}, h("button", { class: "limpio m-" + m.tipo, onclick: () => ir(m.cuando - 1) }, h("span", { class: "cuenta-atras" }, hora(m.cuando)), " ", m.texto))));
  const conservar = () => { const c = dialogo("Conservar esta grabación", h("p", { class: "tenue" }, `Sin esto se borra sola a los ${d.dias} días. El motivo queda en Actividad.`), formulario([["conservar", "Motivo", { maxlength: 200, autocomplete: "off" }]], "Conservar", async (q) => { await api(ruta, "POST", q); c.close(); w.close(); refrescar(); }, h("button", { type: "button", class: "suave", onclick: () => c.close() }, "Cancelar"))); };
  const ruta = `examenes/${x.id}/grabacion/${u.escritorio}`;
  const w = dialogo(`${d.nombre}, «${d.titulo}»`,
    h("p", { class: "tenue" }, `${dura(largo)} de examen, ${dura(activos)} con cambios: a ${velocidad}× se revisa en ${dura(Math.max(5, activos / velocidad))}.`, d.en_marcha && " El examen sigue: solo sale lo grabado hasta hace un par de minutos."),
    h("div", { class: "pantalla-video" }, uno, dos, cartel), h("div", { class: "linea-video" }, linea, barra),
    h("div", { class: "fila mandos-video" }, play, h("button", { class: "suave corta", "aria-label": "Momento anterior con cambios", title: "Momento anterior (P)", onclick: anterior }, "‹ Anterior"), h("button", { class: "suave corta", title: "Siguiente momento con cambios (N)", "aria-label": "Siguiente momento con cambios", onclick: siguiente }, "Siguiente ›"),
      h("select", { "aria-label": "Velocidad", onchange: (e) => { velocidad = +e.target.value; v.playbackRate = velocidad; } }, VELOCIDADES.map((n) => h("option", { value: n, selected: n === velocidad }, n + "×"))),
      h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: true, onchange: (e) => { saltar = e.target.checked; } }), "Saltar lo quieto"), h("span", { class: "hueco" }), reloj),
    h("h3", {}, "Momentos"), d.marcas.length ? marcas : h("p", { class: "tenue" }, "Ninguno apuntado."),
    h("p", { class: "tenue" }, "El puntero del ratón no sale en la imagen. ", d.conservar ? `La conserva ${d.conserva}: ${d.conservar}` : `Se borra sola a los ${d.dias} días.`),
    h("div", { class: "fila pie" }, h("a", { class: "boton suave", href: `/api/${ruta}/descarga`, download: "" }, icono("descarga"), "Descargar"),
      d.conservar ? h("button", { class: "suave", onclick: () => intentar(async () => { await api(ruta, "POST", { conservar: "" }); w.close(); }, "Se borrará cuando le toque.") }, "Dejar de conservar") : h("button", { class: "suave", onclick: conservar }, "Conservar…"),
      !d.en_marcha && h("button", { class: "suave", onclick: () => { const c = dialogo("Borrar la grabación", h("p", {}, `Se borra el vídeo de ${d.nombre}. No se puede deshacer. El punto guardado del escritorio no se toca.`), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => c.close() }, "Cancelar"), h("button", { class: "fuerte", onclick: () => { c.close(); intentar(async () => { await api(ruta, "POST", { borrar: true }); w.close(); }, "Grabación borrada."); } }, "Borrar"))); } }, "Borrar"),
      h("button", { onclick: () => w.close() }, "Cerrar")));
  w.classList.add("reproductor");
  w.addEventListener("close", () => { clearInterval(tic); turno++; for (const e of [uno, dos]) { e.onerror = null; e.pause(); e.removeAttribute("src"); e.load(); } });
  w.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || /^(SELECT|BUTTON|A)$/.test(e.target.tagName) && e.key === " ") return;
    const f = { " ": () => anda ? parar() : seguir(), n: siguiente, p: anterior, ArrowRight: () => ir(t + 10), ArrowLeft: () => ir(t - 10) }[e.key];
    if (f) { e.preventDefault(); f(); }
  });
  ir(t); play.focus();
}
export async function ajustes() {
  const d = await api("examenes/grabaciones").catch((e) => { avisar(e.message, true); }); if (!d) return;
  const gb = (n) => (n / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB", campo = (n, t, v, max) => [h("label", { for: "g-" + n }, t), h("input", { id: "g-" + n, name: n, type: "number", min: 1, max, required: true, value: v })];
  const error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const w = dialogo("Grabaciones de exámenes", h("p", { class: "tenue" }, `Ocupan ${gb(d.usado)}. Quedan ${gb(d.libre)} libres en el servidor. No entran en las copias de seguridad.`), !d.puede && h("p", { class: "nota" }, "Para grabar hace falta instalar el paquete ffmpeg en el servidor."),
    h("form", { onsubmit: async (ev) => { ev.preventDefault(); const f = ev.target, e = f.elements; try { await api("examenes/grabaciones", "POST", { dias: +e.dias.value, tope: +e.tope.value, juntas: +e.juntas.value, fps: +e.fps.value }); enviado(f); w.close(); avisar("Guardado."); refrescar(); } catch (q) { error.textContent = q.message; error.hidden = false; } } },
      campo("dias", `Días que se guardan, hasta ${d.max_dias}`, d.dias, d.max_dias), campo("tope", "Límite de disco, en GB", d.tope, 500), campo("juntas", "Pantallas que se graban a la vez", d.juntas, d.max_juntas), h("p", { class: "tenue" }, "Cada una gasta memoria del servidor. Al llegar al límite los exámenes siguen, y el docente ve a quién no se graba."), h("label", { for: "g-fps" }, "Imágenes por segundo"), h("select", { id: "g-fps", name: "fps" }, [[1, "1, suficiente para leer"], [2, "2, más fluido"]].map(([k, t]) => h("option", { value: k, selected: k === d.fps }, t))),
      error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => w.close() }, "Cancelar"), h("button", { type: "submit" }, "Guardar"))));
}
