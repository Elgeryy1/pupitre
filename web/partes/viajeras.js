// Llevar una plantilla a otro Pupitre: sacarla a un archivo y, en el otro, subirlo. Va dentro de «Plantillas».
import { icono } from "../dibujos.js";
import { alMenos, api, avisar, boton, campo, confirmar, datos, dialogo, ganchos, gb, h, numeros, pintar, refrescar } from "../nucleo.js";
import { trozo } from "./equipos.js";

const GB = 2 ** 30, TROZO = 64 * 2 ** 20;
const peso = (b) => b >= GB ? (b / GB).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.max(1, Math.round(b / 2 ** 20)).toLocaleString("es-ES") + " MB";
const SISTEMAS = { linux: "Linux", win10: "Windows 10", win11: "Windows 11", winserver: "Windows Server" };

let lista = null, anterior = "", reloj = 0;
const subidas = new Map();                  // id → { archivo, hecho, parada, xhr }. Vive mientras no se recargue la página
addEventListener("beforeunload", (ev) => { if ([...subidas.values()].some((s) => !s.parada)) ev.preventDefault(); });
const aqui = () => location.hash.slice(1).split("/")[0] === "plantillas";

async function cargar() {
  clearTimeout(reloj); reloj = -1;           // pidiendo: que al pintar no se pida otra vez
  let r;
  try { r = await api("viajeras"); } catch { reloj = aqui() ? setTimeout(cargar, 15000) : 0; return; }
  const nueva = JSON.stringify(r), antes = lista;
  if (nueva !== anterior) {
    anterior = nueva; lista = r;
    // Una que se estaba guardando y ya no está es una plantilla nueva.
    if (antes?.viajeras.some((t) => t.estado === "guardando" && !r.viajeras.some((x) => x.id === t.id))) await refrescar();
    if (aqui()) pintar(true);
  }
  const activo = lista.viajeras.some((t) => ["preparando", "comprobando", "guardando"].includes(t.estado) || subidas.has(t.id));
  clearTimeout(reloj);
  reloj = aqui() ? setTimeout(cargar, activo ? 1200 : 8000) : 0;
}

function avance(id, s) {
  const e = document.querySelector(`[data-viajera="${id}"]`); if (!e) return;
  e.querySelector("progress").value = s.hecho; e.querySelector("span").textContent = `Subiendo: ${Math.floor(100 * s.hecho / s.archivo.size)} % de ${peso(s.archivo.size)}`;
}
async function subir(id, archivo, desde, tam) {
  const s = { archivo, hecho: desde, parada: false }; let fallos = 0;
  subidas.set(id, s); cargar();
  while (!s.parada) {
    try {
      const [estado, d] = await trozo(`/api/viajeras/${id}/datos`, archivo.slice(desde, desde + tam), desde, s, () => avance(id, s));
      if (estado === 200 || (estado === 409 && Number.isInteger(d.recibido))) { if (d.recibido > desde) fallos = 0; desde = s.hecho = d.recibido; }
      else if (estado === 507 || (estado < 500 && estado !== 409)) { avisar(d.error || "No se ha podido subir.", true); break; }
      else throw new Error("corte");
      if (d.listo) { avisar(`«${archivo.name}» ha llegado. Ahora se comprueba.`); break; }
    } catch {
      if (s.parada) break;
      if (++fallos > 12) { s.parada = true; avisar("La subida se ha detenido por falta de conexión. Pulsa «Continuar» cuando vuelva.", true); break; }
      await new Promise((r) => setTimeout(r, Math.min(20000, 1000 * 2 ** fallos)));
      try { desde = (await api("viajeras")).viajeras.find((t) => t.id === id)?.recibido ?? desde; } catch { /* se vuelve a probar */ }
    }
  }
  if (!s.parada) subidas.delete(id);
  cargar();
}
function parar(t) { const s = subidas.get(t.id); if (s) { s.parada = true; s.xhr?.abort(); } pintar(); }
function continuar(t) {
  const sigue = (archivo) => {
    if (archivo.size !== t.tam || archivo.name !== t.nombre) return avisar(`Elige el mismo archivo: «${t.nombre}».`, true);
    subir(t.id, archivo, lista.viajeras.find((x) => x.id === t.id)?.recibido ?? t.recibido, TROZO);
  };
  const s = subidas.get(t.id);
  if (s) return sigue(s.archivo);
  const i = h("input", { type: "file", hidden: true, onchange: () => { if (i.files[0]) sigue(i.files[0]); i.remove(); } });
  document.body.append(i); i.click();
}

function traer() {
  let elegido = null;
  const rotulo = h("span", {}, h("strong", {}, "Elige el archivo o suéltalo aquí"), h("small", {}, "Un archivo .pupitre-plantilla"));
  const pon = (x) => { if (!x) return; elegido = x; rotulo.replaceChildren(h("strong", {}, x.name), h("small", {}, peso(x.size))); };
  const suelta = h("label", { class: "zona-suelta", ondragover: (ev) => { ev.preventDefault(); suelta.classList.add("encima"); }, ondragleave: () => suelta.classList.remove("encima"), ondrop: (ev) => { ev.preventDefault(); suelta.classList.remove("encima"); pon(ev.dataTransfer.files[0]); } },
    icono("subir"), rotulo, h("input", { type: "file", "aria-label": "Archivo de la plantilla", accept: ".pupitre-plantilla", onchange: (ev) => pon(ev.target.files[0]) }));
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, "Subir");
  const d = dialogo("Traer una plantilla", h("p", { class: "nota guia" }, "Trae solo plantillas de quien conozcas. El archivo se comprueba por si se ha estropeado, pero no se puede saber quién lo ha hecho ni qué hay dentro del disco."),
    h("form", { onsubmit: async (ev) => {
      ev.preventDefault(); error.hidden = true; enviar.disabled = true;
      try {
        if (!elegido) throw new Error("Elige un archivo.");
        const r = await api("viajeras", "POST", { archivo: elegido.name, tam: elegido.size });
        d.close(); subir(r.id, elegido, 0, r.trozo);
      } catch (e) { error.textContent = e.message; error.hidden = false; enviar.disabled = false; }
    } }, suelta, error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar)));
}

async function sacar(p) {
  let r;
  try { r = await api("viajeras"); } catch (e) { return avisar(e.message, true); }
  if (!r.puede_sacar) return avisar("Administración no permite sacar plantillas a un archivo.", true);
  const windows = String(p.so || "").startsWith("win");
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, "Preparar el archivo");
  const d = dialogo(`Llevar «${p.nombre}» a otro Pupitre`,
    h("p", {}, "Se prepara un solo archivo con la plantilla y su disco entero. En el otro centro se sube desde «Plantillas»."),
    h("p", { class: "nota mal" }, "El disco puede llevar dentro datos personales, contraseñas guardadas o programas con licencia. Pupitre no puede comprobarlo por dentro: revísalo tú antes de dárselo a nadie."),
    windows && h("p", { class: "nota guia" }, "Lleva Windows. La licencia no viaja con el archivo: el otro centro necesita las suyas y puede que no esté permitido pasarle esta instalación."),
    h("form", { onsubmit: async (ev) => {
      ev.preventDefault(); error.hidden = true; enviar.disabled = true;
      const v = numeros(Object.fromEntries(new FormData(ev.target)));
      v.practicas = ev.target.practicas.checked;
      try { await api(`plantillas/${p.id}/sacar`, "POST", v); d.close(); avisar("Se está preparando. Lo verás en «Plantillas»."); await cargar(); pintar(); }
      catch (e) { error.textContent = e.message; error.hidden = false; enviar.disabled = false; }
    } }, h("div", { class: "dos" }, campo(["ram", "Memoria aconsejada", { opciones: datos.rams.map((x) => [String(x), gb(x)]), value: "2048" }]), campo(["cpu", "Procesadores aconsejados", { opciones: datos.cpus.map((c) => [String(c), String(c)]), value: "2" }])),
      campo(["practicas", "Añadir mis prácticas de esta plantilla", { type: "checkbox", ayuda: "Enunciado, criterios y pistas. Los criterios llevan las soluciones: entonces el archivo no es para el alumnado." }]),
      error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar)));
}

function guardar(t) {
  const i = t.info;
  const dato = (k, v) => v && h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v));
  const resumen = h("dl", { class: "mas-datos" }, dato("Sistema", SISTEMAS[i.sistema] || "Sin indicar"), dato("Arranque", i.uefi ? "UEFI" : "BIOS"), dato("Disco", `${Math.ceil(i.tam / GB)} GB por dentro`), dato("Ocupará", peso(i.ocupa)),
    dato("Memoria aconsejada", gb(i.ram)), dato("Procesadores aconsejados", String(i.cpu)), dato("Portada", i.portada ? "Sí" : "No"), dato("Prácticas", i.practicas.length ? i.practicas.join(" · ") : "Ninguna"));
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, "Guardar como plantilla");
  const d = dialogo("Lo que trae el archivo", resumen,
    String(i.sistema).startsWith("win") && h("p", { class: "nota guia" }, "Lleva Windows: necesitas tus propias licencias."),
    h("p", { class: "nota guia" }, "Trae solo plantillas de quien conozcas. Será tuya y no se comparte con nadie hasta que tú lo hagas."),
    h("form", { onsubmit: async (ev) => {
      ev.preventDefault(); error.hidden = true; enviar.disabled = true;
      const v = Object.fromEntries(new FormData(ev.target));
      v.practicas = !!ev.target.practicas?.checked;
      try { await api(`viajeras/${t.id}/guardar`, "POST", v); d.close(); await refrescar(); await cargar(); pintar(); }
      catch (e) { error.textContent = e.message; error.hidden = false; enviar.disabled = false; }
    } }, campo(["nombre", "Nombre", { value: i.nombre, maxlength: 40 }]), campo(["detalle", "Descripción", { value: i.detalle, maxlength: 140, required: false }]),
      i.practicas.length > 0 && campo(["practicas", "Añadir sus prácticas a las mías", { type: "checkbox", checked: true, ayuda: "Las que comprueban con órdenes quedan pendientes de que las revises." }]),
      error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar)));
}

function quitar(t) {
  confirmar(`Quitar «${t.nombre}»`, t.sale ? "Se borra el archivo preparado. La plantilla no se toca." : "Se borra lo que se ha subido al portal. El archivo de tu ordenador no se toca.", "Quitar", async () => {
    parar(t); subidas.delete(t.id);
    try { await api("viajeras/" + t.id, "DELETE"); avisar("Quitado."); } catch (e) { avisar(e.message, true); }
    cargar();
  });
}
function fila(t) {
  const s = subidas.get(t.id), sube = t.estado === "subiendo", activa = sube && s && !s.parada, hecho = s ? Math.max(s.hecho, t.recibido) : t.recibido;
  const barra = (valor, max, texto, k) => h("div", { class: "avance-medio", "data-viajera": k }, h("progress", { max, value: valor, "aria-label": "Progreso de " + t.nombre }), h("span", {}, texto));
  return h("article", { class: "medio" }, h("span", { class: "dibujo" + (t.estado === "error" ? " mal" : "") }, icono("plantillas")),
    h("div", { class: "que" }, h("h3", {}, t.nombre), h("p", { class: "tenue" }, [t.sale ? "Para llevar" : "Para traer", t.tam > 0 && peso(t.tam), !t.mio && t.dueno_nombre].filter(Boolean).join(" · ")),
      sube && barra(hecho, t.tam || 1, `${activa ? "Subiendo: " : ""}${Math.floor(100 * hecho / t.tam)} % de ${peso(t.tam)}`, activa ? t.id : null),
      t.estado === "preparando" && barra(t.pct, 100, t.pct ? `Preparando: ${t.pct} %` : "Esperando turno…", null),
      t.estado === "comprobando" && barra(t.pct, 100, t.pct ? `Comprobando: ${t.pct} %` : "Comprobando el archivo…", null),
      t.estado === "guardando" && barra(t.pct, 100, `Guardando la plantilla: ${t.pct} %`, null),
      t.estado === "listo" && h("p", {}, t.sale ? `${t.mio ? "Listo para descargar" : "Listo: solo lo descarga quien lo ha pedido"}. Se borra solo al cabo de un día.` : "Comprobado. Mira lo que trae antes de guardarlo."),
      t.estado === "listo" && t.sale && t.info?.practicas.length > 0 && h("p", { class: "nota guia" }, "Lleva las soluciones de las prácticas: no se lo des al alumnado."),
      t.aviso && h("p", { class: "nota mal", role: t.estado === "error" ? "alert" : null }, t.aviso),
      sube && !activa && t.mio && h("p", { class: "nota" }, "Sin terminar. Continúa con el mismo archivo antes de dos días o se descartará.")),
    h("div", { class: "fila acciones" }, t.estado === "listo" && t.mio && (t.sale ? h("a", { class: "boton suave", href: `/api/viajeras/${t.id}/archivo`, download: "", "data-k": "vd" + t.id }, icono("bajar"), "Descargar") : boton("mas", "Revisar y guardar", "suave", () => guardar(t), { "data-k": "vg" + t.id })),
      activa && h("button", { class: "suave", "data-k": "vp" + t.id, onclick: () => parar(t) }, "Detener"),
      sube && !activa && t.mio && h("button", { "data-k": "vc" + t.id, onclick: () => continuar(t) }, "Continuar"),
      t.estado !== "guardando" && h("button", { class: "suave", "data-k": "vq" + t.id, "aria-label": "Quitar " + t.nombre, onclick: () => quitar(t) }, "Quitar")));
}

function panel() {
  if (!alMenos("docente")) return [];
  if (!reloj) reloj = setTimeout(cargar, 0);
  const permiso = alMenos("admin") && lista && h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: lista.docentes, "data-k": "va", onchange: async (ev) => {
    try { await api("viajeras/ajuste", "POST", { docentes: ev.target.checked }); } catch (e) { avisar(e.message, true); }
    cargar();
  } }), "El profesorado puede sacar sus plantillas a un archivo");
  return [h("div", { class: "util" }, permiso, h("span", { class: "hueco" }), boton("subir", "Traer una plantilla", "suave", traer, { "data-k": "vn" })),
    lista?.viajeras.length > 0 && h("div", { class: "medios de-viaje" }, lista.viajeras.map(fila))];
}

ganchos.plantillas.push(panel);
ganchos.plantilla.push((p) => p.mia && p.estado === "lista" ? [["Llevar a otro Pupitre", () => sacar(p)]] : []);
ganchos.salir.push(() => { clearTimeout(reloj); reloj = 0; lista = null; anterior = ""; subidas.clear(); });
