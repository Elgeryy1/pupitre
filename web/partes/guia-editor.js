// El borrador de una guía grabada: textos, orden, unir, borrar, tapar, ver cómo queda y publicar. Todo se guarda en el portal al momento.
import { api, avisar, confirmar, dialogo, h } from "../nucleo.js";
import { listaPasos } from "./guia-pasos.js";

export const REVISA = "Revisa las capturas antes de publicar: pueden enseñar contraseñas, nombres u otros datos. Tápalos o borra el paso.";
const ruta = (id, resto = "") => "guias/" + encodeURIComponent(id) + resto;
const foto = (id, p) => `/api/${ruta(id, `/pasos/${p.id}/imagen`)}?v=${p.version}`;

/** Manda una captura. Devuelve lo que conteste el portal. */
export async function subir(camino, blob) {
  const r = await fetch("/api/" + camino, { method: "PUT", headers: { "Content-Type": "application/octet-stream" }, body: blob }).catch(() => null);
  if (!r) throw new Error("No hay conexión con el portal.");
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(d.error || "No se ha podido guardar la captura."), { codigo: r.status });
  return d;
}

// ---- Tapar: se pinta sobre los píxeles y sustituye a la captura. No es una capa encima.
async function tapar(id, p, numero, alGuardar) {
  const img = new Image(); img.src = foto(id, p);
  try { await img.decode(); } catch { return avisar("No se ha podido traer la captura.", true); }
  const W = img.naturalWidth, H = img.naturalHeight, lienzo = h("canvas", { width: W, height: H }), c = lienzo.getContext("2d");
  const marco = h("div", { class: "tapar-marco", "aria-hidden": "true" }), mesa = h("div", { class: "tapar-mesa", tabindex: "0", role: "application", "aria-label": "Recuadro para tapar. Flechas: mover. Mayúsculas y flechas: cambiar el tamaño. Intro: tapar." }, lienzo, marco);
  let r = { x: W * .35, y: H * .4, a: W * .3, b: H * .12 }, tapados = 0, desde = null;
  const dice = h("p", { class: "tenue", role: "status" }), guardar = h("button", { disabled: true }, "Guardar tapada");
  const pon = () => { Object.assign(marco.style, { left: 100 * r.x / W + "%", top: 100 * r.y / H + "%", width: 100 * r.a / W + "%", height: 100 * r.b / H + "%" }); };
  const limpio = () => { c.drawImage(img, 0, 0); tapados = 0; guardar.disabled = true; dice.textContent = ""; };
  const tapa = () => { c.fillStyle = "#000"; c.fillRect(Math.floor(r.x), Math.floor(r.y), Math.ceil(r.a) + 1, Math.ceil(r.b) + 1); tapados++; guardar.disabled = false; dice.textContent = tapados === 1 ? "1 zona tapada." : `${tapados} zonas tapadas.`; };
  const entre = (v, max) => Math.max(0, Math.min(max, v));
  const punto = (ev) => { const q = lienzo.getBoundingClientRect(); return [entre((ev.clientX - q.left) * W / q.width, W), entre((ev.clientY - q.top) * H / q.height, H)]; };
  mesa.addEventListener("pointerdown", (ev) => { ev.preventDefault(); mesa.focus(); mesa.setPointerCapture(ev.pointerId); desde = punto(ev); r = { x: desde[0], y: desde[1], a: 1, b: 1 }; pon(); });
  mesa.addEventListener("pointermove", (ev) => { if (!desde) return; const [x, y] = punto(ev); r = { x: Math.min(x, desde[0]), y: Math.min(y, desde[1]), a: Math.abs(x - desde[0]), b: Math.abs(y - desde[1]) }; pon(); });
  for (const t of ["pointerup", "pointercancel"]) mesa.addEventListener(t, () => { desde = null; });
  mesa.addEventListener("keydown", (ev) => {
    const f = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[ev.key];
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); return tapa(); }
    if (!f) return;
    ev.preventDefault();
    const px = W / 80, py = H / 80;
    if (ev.shiftKey) { r.a = Math.max(px, Math.min(W - r.x, r.a + f[0] * px)); r.b = Math.max(py, Math.min(H - r.y, r.b + f[1] * py)); }
    else { r.x = entre(r.x + f[0] * px, W - r.a); r.y = entre(r.y + f[1] * py, H - r.b); }
    pon();
  });
  const d = dialogo(`Tapar en la captura del paso ${numero}`, h("p", { class: "tenue" }, "Arrastra sobre lo que no deba verse, o usa las flechas (con Mayúsculas cambias el tamaño) y pulsa «Tapar el recuadro». Al guardar, la captura anterior se sustituye y no se puede recuperar."), mesa, dice,
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { class: "suave", onclick: limpio }, "Quitar lo tapado"), h("button", { class: "suave", onclick: tapa }, "Tapar el recuadro"), guardar));
  d.classList.add("ancho"); limpio(); pon(); mesa.focus();
  guardar.onclick = () => {
    guardar.disabled = true;
    lienzo.toBlob(async (b) => {
      try { await subir(ruta(id, `/pasos/${p.id}/imagen`), b); d.close(); alGuardar(); } catch (e) { guardar.disabled = false; dice.textContent = e.message; }
    }, "image/jpeg", .9);
  };
}

// ---- Publicar
async function publicar(g, alPublicar) {
  let l = [];
  try { l = (await api("practicas")).practicas; } catch (e) { return avisar(e.message, true); }
  const nueva = "", lista = h("select", { id: "guia-donde" }, h("option", { value: nueva }, "En una práctica nueva"), l.map((x) => h("option", { value: x.id, selected: x.id === g.practica }, x.titulo + (x.guia ? " (ya tiene guía: se sustituye)" : ""))));
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), si = h("button", {}, "Publicar");
  const d = dialogo("Publicar la guía", h("p", { class: "nota" }, REVISA), h("label", { for: "guia-donde" }, "Dónde"), lista, h("p", { class: "tenue" }, "La verá quien tenga repartida esa práctica, junto a su escritorio. Si ya está repartida, la ve al momento."), error,
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), si));
  si.onclick = async () => {
    si.disabled = true;
    try { await api(ruta(g.id, "/publicar"), "POST", { practica: lista.value }); d.close(); avisar(lista.value === nueva ? "Publicada. Repártela desde «Prácticas»." : "Publicada."); alPublicar(); }
    catch (e) { si.disabled = false; error.textContent = e.message; error.hidden = false; }
  };
}

// ---- El editor
export async function editarGuia(id, alCerrar) {
  let g, previa = false, cola = Promise.resolve();
  const pendientes = new Map(), cuerpo = h("div", { class: "guia-editor" });
  try { g = await api(ruta(id)); } catch (e) { return avisar(e.message, true); }
  // Los cambios van en fila para que no se crucen.
  const enviar = (f) => (cola = cola.then(f).catch((e) => avisar(e.message, true)));
  const recargar = () => enviar(async () => { g = await api(ruta(id)); pintar(); });
  const soltar = () => { for (const [, f] of pendientes) f(); };
  function campo(clave, control, guardar) {
    let espera;
    const ya = () => { clearTimeout(espera); pendientes.delete(clave); enviar(guardar); };
    control.addEventListener("input", () => { clearTimeout(espera); pendientes.set(clave, ya); espera = setTimeout(ya, 700); });
    control.addEventListener("change", () => { if (pendientes.has(clave)) ya(); });
    return control;
  }
  const hacer = (f) => { soltar(); enviar(f); recargar(); };
  const mover = (i, n) => { const l = g.pasos.map((p) => p.id); [l[i], l[i + n]] = [l[i + n], l[i]]; hacer(() => api(ruta(id, "/orden"), "POST", { orden: l })); };
  function paso(p, i) {
    const texto = campo(p.id, h("textarea", { id: "paso-" + p.id, rows: 3, maxlength: g.largo, placeholder: "Qué hay que hacer en este paso" }), () => api(ruta(id, "/pasos/" + p.id), "POST", { texto: texto.value }));
    texto.value = p.texto;
    const b = (etiqueta, f, mas = {}) => h("button", { type: "button", class: "suave", "data-k": etiqueta + p.id, onclick: f, ...mas }, etiqueta);
    return h("li", { class: "caja" }, h("label", { for: "paso-" + p.id }, `Paso ${i + 1}`), texto, h("img", { src: foto(id, p), alt: `Captura del paso ${i + 1}`, width: p.ancho, height: p.alto, loading: "lazy" }),
      h("div", { class: "fila" }, b("Subir", () => mover(i, -1), { disabled: i === 0, "aria-label": `Subir el paso ${i + 1}` }), b("Bajar", () => mover(i, 1), { disabled: i === g.pasos.length - 1, "aria-label": `Bajar el paso ${i + 1}` }),
        b("Tapar", () => { soltar(); tapar(id, p, i + 1, recargar); }, { "aria-label": `Tapar parte de la captura del paso ${i + 1}` }),
        i < g.pasos.length - 1 && b("Unir con el siguiente", () => confirmar(`Unir los pasos ${i + 1} y ${i + 2}`, `Quedan los dos textos con la captura del paso ${i + 1}. La del ${i + 2} se elimina.`, "Unir", () => hacer(() => api(ruta(id, `/pasos/${p.id}/unir`), "POST")))),
        b("Borrar", () => confirmar(`Borrar el paso ${i + 1}`, "Se eliminan su texto y su captura.", "Borrar", () => hacer(() => api(ruta(id, "/pasos/" + p.id), "DELETE"))), { "aria-label": `Borrar el paso ${i + 1}`, class: "suave peligro-texto" })));
  }
  function pintar() {
    const foco = cuerpo.querySelector(":focus")?.dataset.k;
    const titulo = campo("titulo", h("input", { id: "guia-titulo", maxlength: 60, autocomplete: "off" }), () => titulo.value.trim() && api(ruta(id), "POST", { titulo: titulo.value })); titulo.value = g.titulo;
    cuerpo.replaceChildren(h("p", { class: "nota" }, REVISA), g.pendiente && h("p", { class: "nota guia" }, "Hay cambios sin publicar: el alumnado sigue viendo la versión anterior."),
      previa ? h("div", {}, h("h3", {}, "Así la verá el alumnado"), listaPasos(g.pasos, (p) => foto(id, p)))
        : h("div", {}, h("label", { for: "guia-titulo" }, "Título"), titulo, g.pasos.length ? h("ol", { class: "guia-borrador" }, g.pasos.map(paso)) : h("p", { class: "tenue" }, "Esta guía no tiene pasos. Grábalos desde la consola de tu escritorio.")),
      h("div", { class: "fila pie" },
        h("button", { class: "suave", "data-k": "borrar", onclick: () => confirmar(`Eliminar el borrador «${g.titulo}»`, g.publicada ? "Se eliminan sus pasos y capturas. La guía publicada se queda como está." : "Se eliminan sus pasos y capturas. No se puede recuperar.", "Eliminar", async () => { pendientes.clear(); try { await api(ruta(id), "DELETE"); d.close(); } catch (e) { avisar(e.message, true); } }) }, "Eliminar el borrador"),
        h("button", { class: "suave", "data-k": "previa", "aria-pressed": String(previa), onclick: () => { soltar(); enviar(async () => { g = await api(ruta(id)); previa = !previa; pintar(); }); } }, previa ? "Seguir editando" : "Vista previa"),
        h("button", { class: "suave", "data-k": "cerrar", onclick: () => d.close() }, "Cerrar"),
        h("button", { "data-k": "publicar", disabled: !g.pasos.length, onclick: () => { soltar(); enviar(() => publicar(g, recargar)); } }, "Publicar")));
    if (foco) cuerpo.querySelector(`[data-k="${CSS.escape(foco)}"]`)?.focus();
  }
  // Todo se guarda solo: al cerrar no hay nada que descartar.
  cuerpo.addEventListener("input", (ev) => ev.stopPropagation());
  const d = dialogo("Borrador de la guía", cuerpo); d.classList.add("ancho");
  d.addEventListener("close", (ev) => { if (ev.target !== d) return; soltar(); cola.then(() => { d.remove(); alCerrar?.(); }); });
  pintar();
}
