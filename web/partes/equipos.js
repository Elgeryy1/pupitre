// Equipos: asistente de creación, edición, medios de instalación y apagado automático.
import { colorDe, icono, portada } from "../dibujos.js";
import { alMenos, api, avisar, boton, campo, cinta, compartir, cuadro, datos, dialogo, enviado, equipo, ganchos, gb, h, intentar, junta, llano, menuDe, numeros, pedir, pintar, refrescar, vacio, yo, consultar } from "../nucleo.js";
import { confirmarBorrado } from "./efecto.js";
import { olvidarReglas, reglaDe, reglasApagado } from "./apagado-reglas.js";

const GB = 2 ** 30, MAX_MEDIOS = 4, QUIETO = ["apagado", "error"];
const peso = (b) => b >= GB ? (b / GB).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.max(1, Math.round(b / 2 ** 20)).toLocaleString("es-ES") + " MB";
const hora = (x) => new Date(x * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
const TIEMPOS = [[0, "Nunca"], [30, "30 minutos"], [60, "1 hora"], [120, "2 horas"], [240, "4 horas"], [480, "8 horas"], [720, "12 horas"], [1440, "1 día"]];
const duracion = (m) => TIEMPOS.find(([n]) => n === m)?.[1] || (m % 60 ? `${m} minutos` : `${m / 60} horas`);
const tiempos = (actual = 0) => [...TIEMPOS, ...(TIEMPOS.some(([n]) => n === actual) ? [] : [[actual, duracion(actual)]])].sort((a, b) => a[0] - b[0]).map(([n, t]) => [String(n), t]);
const ICONO_SO = { linux: "consola", win10: "ventana", win11: "escudo", winserver: "servidor" };
const VIDEOS = [["virtio", "Virtio: la mejor en Linux"], ["vga", "Estándar: funciona siempre"], ["qxl", "QXL"]], BUSES = [["virtio", "Virtio: más rápido"], ["sata", "SATA: funciona siempre"]],
  TARJETAS = [["virtio", "Virtio: más rápida"], ["e1000e", "Intel: funciona siempre"]], FIRMWARES = [["bios", "BIOS clásica"], ["uefi", "UEFI"], ["segura", "UEFI con arranque seguro"]];
const ARRANQUES = [["disco", "Disco. Si está vacío, el CD"], ["cd", "Primero el CD"]];
const quien = (p) => p.id === yo.id ? `${p.nombre} (tú)` : p.nombre + (p.grupo ? ` · ${p.grupo}` : "");
const listos = () => datos.medios.filter((m) => m.estado === "listo");
const casilla = (nombre, texto, marcada, ayuda, mas = {}) => h("div", { class: "opcion-si" }, h("label", { class: "casilla" }, h("input", { type: "checkbox", name: nombre, checked: marcada, ...mas }), texto), ayuda && h("div", { class: "tenue" }, ayuda));
const varios = (l) => l.map((c) => Array.isArray(c[0]) ? h("div", { class: "dos" }, c.map(campo)) : campo(c));
export const puedeCrear = () => datos.plantillas.some((p) => p.estado === "lista" && p.activa) || listos().some((m) => m.tipo === "iso") || alMenos("docente");

// Formulario largo con su error abajo, siempre a la vista
function envio(texto, hacer, cerrar) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, texto);
  const enviar = async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true;
    const f = ev.target, d = Object.fromEntries(new FormData(f));
    f.querySelectorAll("input[type=checkbox]").forEach((x) => { if (x.name) d[x.name] = x.checked; });
    try { await hacer(d); enviado(f); cerrar(); refrescar(); } catch (e) { error.textContent = e.message; error.hidden = false; }
    b.disabled = false;
  };
  return [enviar, h("div", { class: "pie-fijo" }, error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: cerrar }, "Cancelar"), b))];
}
const ficha = (grupo, valor, marcada, dibujo, titulo, detalle, alElegir) => h("label", { class: "ficha-elige" }, h("input", { type: "radio", name: grupo, value: valor, checked: marcada, required: true, onchange: alElegir }), dibujo, h("span", {}, h("strong", {}, titulo), detalle && h("small", {}, detalle)));

// Asistente
export function nuevoEscritorio(medioElegido) {
  medioElegido = typeof medioElegido === "string" ? medioElegido : null;
  const plantillas = datos.plantillas.filter((p) => p.estado === "lista" && p.activa), isos = listos().filter((m) => m.tipo === "iso"), docente = alMenos("docente"), eligeOrigen = docente || (isos.length > 0 && plantillas.length > 0);
  let desdeMedio = !!medioElegido || !plantillas.length, tocado = false;
  const cerrar = () => d.close(), $ = (n) => f.elements[n], zona = h("div"), avanzado = h("div"), resumen = h("span", { class: "tenue" });
  const sistema = () => datos.sistemas.find((s) => s.id === $("so")?.value) || datos.sistemas[0];

  function origen() {
    if (!desdeMedio) {
      const lista = h("div", { class: "fichas" }), pon = (busca) => { const marcada = $("plantilla")?.value; lista.replaceChildren(...plantillas.filter((p) => llano(p.nombre + " " + p.detalle).includes(llano(busca.trim())))
        .map((p, i) => ficha("plantilla", p.id, marcada ? p.id === marcada : i === 0, h("div", { class: "muestra" }, portada(p.id, colorDe(p.id))), p.nombre, p.detalle))); };
      zona.replaceChildren(...[plantillas.length > 6 && h("div", { class: "busca" }, icono("buscar"), h("input", { type: "search", "aria-label": "Buscar plantilla", placeholder: "Buscar plantilla", oninput: (ev) => pon(ev.target.value) })), lista].filter(Boolean));
      return pon("");
    }
    if (!isos.length) return zona.replaceChildren(h("div", { class: "caja vacio corto-v" }, h("p", {}, "Primero hace falta la imagen ISO del sistema que quieras instalar."), h("button", { type: "button", onclick: () => { cerrar(); location.hash = "medios"; anadirMedio(); } }, "Añadir un medio")));
    zona.replaceChildren(campo(["medio", "Medio de instalación", { opciones: isos.map((m) => [m.id, `${m.nombre} (${peso(m.tam)})`]), value: medioElegido || isos[0].id }]),
      h("div", { class: "etiqueta" }, "Sistema que contiene"), h("div", { class: "fichas cuatro" }, datos.sistemas.map((s, i) => ficha("so", s.id, i === 0, h("div", { class: "muestra-ico" }, icono(ICONO_SO[s.id])), s.nombre, null, () => { serie(); ajustes(); }))),
      h("p", { class: "nota guia", "data-guia": "" }));
  }
  function ajustes() {
    const s = desdeMedio && isos.length ? sistema() : null, antes = tocado && $("ram") ? { ram: +$("ram").value, cpu: +$("cpu").value, red: $("red").value } : {}, detalle = $("detalle")?.value || "", uso = $("apagar_inactivo")?.value || "0";
    avanzado.replaceChildren(...varios([...equipo({ ...(s || {}), ...antes }), ["detalle", "Descripción", { maxlength: 255, required: false, value: detalle }], ["apagar_inactivo", "Pararlo si nadie lo mira durante", { opciones: tiempos(), value: uso }], ...junta("campos", "nuevo")]),
      ...(s ? varios([[["disco_gb", "Disco, en GB", { type: "number", min: 1, max: 1024, value: s.disco }], ["disco_bus", "Conexión del disco", { opciones: BUSES, value: s.disco_bus }]], [["video", "Tarjeta gráfica", { opciones: VIDEOS, value: s.video }], ["tarjeta_red", "Tarjeta de red", { opciones: TARJETAS, value: s.tarjeta_red }]],
        ...(s.id === "win11" ? [] : [["firmware", "Arranque del equipo", { opciones: FIRMWARES, value: s.firmware }]])]) : []),
      s && s.id !== "win11" ? casilla("tpm", "Con chip de seguridad TPM 2.0", !!s.tpm) : "", s && listos().length > 1 ? h("div", {}, campo(["medio2", "Otro medio", { opciones: [["", "Ninguno"], ...listos().map((m) => [m.id, m.nombre])], ayuda: "Por ejemplo, un CD con programas." }])) : "");
    const guia = zona.querySelector("[data-guia]");
    if (guia) guia.textContent = !s.id.startsWith("win") ? "Ábrelo en cuanto arranque y sigue el instalador. Al terminar arrancará desde su disco, sin tocar nada."
      : `Arranca solo desde el CD y, al abrirlo, verás una guía con cada paso.${s.id === "win11" ? " Lleva arranque seguro y TPM 2.0, como pide Windows 11." : ""}${datos.windows?.cd ? " Al terminar, usa el CD «Preparar este Windows», que ya va conectado." : " Falta el CD «Preparar este Windows»: lo añade administración en «Medios»."} El centro necesita su licencia de Windows.`;
    contar();
  }
  const serie = () => { tocado = false; };        // cambiar de sistema vuelve a sus valores recomendados
  const contar = () => { resumen.textContent = [gb(+$("ram").value), `${$("cpu").value} CPU`, $("disco_gb") && `${$("disco_gb").value} GB de disco`].filter(Boolean).join(" · "); };
  const [enviar, pie] = envio("Crear escritorio", async (v) => {
    if (desdeMedio && !isos.length) throw new Error("Añade antes un medio de instalación.");
    const x = { ...numeros(v), dueno: v.dueno ? +v.dueno : yo.id, apagar_inactivo: +v.apagar_inactivo };
    if (desdeMedio) Object.assign(x, { disco_gb: +v.disco_gb, medios: v.medio2 && v.medio2 !== v.medio ? [v.medio2] : [] }); else { delete x.medio; delete x.so; }
    await api("escritorios", "POST", x);
  }, () => cerrar());
  const elige = (v, t, ico) => h("label", {}, h("input", { type: "radio", name: "origen", value: v, checked: (v === "medio") === desdeMedio, onchange: () => { desdeMedio = v === "medio"; tocado = false; origen(); ajustes(); } }), h("span", {}, icono(ico), t));
  const f = h("form", { onsubmit: enviar, oninput: (ev) => { if (["ram", "cpu", "red"].includes(ev.target.name)) tocado = true; if (["ram", "cpu", "disco_gb"].includes(ev.target.name)) contar(); } },
    eligeOrigen && h("div", { class: "segmento", role: "radiogroup", "aria-label": "De dónde parte" }, elige("plantilla", "Desde una plantilla", "plantillas"), elige("medio", "Instalar desde un CD", "cd")), zona,
    h("div", { class: docente ? "dos" : null }, campo(["nombre", "Nombre", { value: "Mi escritorio", maxlength: 40 }]), docente && campo(["dueno", "Para", { opciones: datos.personas.map((p) => [String(p.id), quien(p)]), value: String(yo.id) }])),
    casilla("encender", "Iniciarlo al terminar", true), casilla("temporal", "De usar y tirar", false, "Se elimina con todo su contenido en cuanto se para."),
    h("details", { class: "avanzado" }, h("summary", {}, icono("baja"), h("strong", {}, "Opciones avanzadas"), resumen), avanzado), pie);
  const d = dialogo("Nuevo escritorio", f);
  d.classList.add("ancho"); origen(); ajustes();
}

// Editar
function editar(e) {
  const quieto = QUIETO.includes(e.estado), cerrar = () => d.close();
  let puestos = [...e.medios];
  const lista = h("div", { class: "conectados" }), nombre = (i) => datos.medios.find((m) => m.id === i)?.nombre || "Medio de otra persona";
  const pintaMedios = () => {
    const libres = listos().filter((m) => !puestos.includes(m.id));
    lista.replaceChildren(...puestos.map((i, n) => h("div", { class: "fila" }, h("span", { class: "ficha" }, icono(datos.medios.find((m) => m.id === i)?.tipo === "disquete" ? "disquete" : "cd"), nombre(i)), h("span", { class: "hueco" }),
      n > 0 && h("button", { type: "button", class: "limpio", disabled: !quieto, onclick: () => { [puestos[n - 1], puestos[n]] = [puestos[n], puestos[n - 1]]; pintaMedios(); } }, "Subir"), h("button", { type: "button", class: "limpio", disabled: !quieto, onclick: () => { puestos.splice(n, 1); pintaMedios(); } }, "Quitar"))),
      ...(puestos.length < MAX_MEDIOS && libres.length ? [h("select", { "aria-label": "Conectar un medio", disabled: !quieto, onchange: (ev) => { if (ev.target.value) { puestos.push(ev.target.value); pintaMedios(); } } }, h("option", { value: "" }, puestos.length ? "Conectar otro medio…" : "Conectar un medio…"), libres.map((m) => h("option", { value: m.id }, m.nombre)))] : []),
      ...(!puestos.length && !libres.length ? [h("p", { class: "tenue" }, "No hay medios disponibles.")] : []));
  };
  const [enviar, pie] = envio("Guardar", async (v) => {
    const x = { nombre: v.nombre, detalle: v.detalle, apagar_tras: +v.apagar_tras, apagar_inactivo: +v.apagar_inactivo, temporal: v.temporal };
    if ("servidor" in v) x.servidor = v.servidor;
    if (v.suspender_inactivo !== !!e.suspende_inactivo) x.suspender_inactivo = v.suspender_inactivo;
    if (quieto) Object.assign(x, { ram: +v.ram, cpu: +v.cpu, red: v.red, arranque: v.arranque, video: v.video, disco_bus: v.disco_bus, tarjeta_red: v.tarjeta_red, ...(e.limitado ? {} : { medios: puestos, ...(e.disco2_gb ? (v.quitar2 ? { disco2: 0 } : {}) : { disco2: +v.disco2 || 0 }) }) });
    await api("equipos/" + e.id, "POST", x);
  }, () => cerrar());
  const muestra = h("div", { class: "muestra grande" }), pon = (v) => muestra.replaceChildren(v ? h("img", { src: `/api/equipos/${e.id}/portada?v=${v}`, alt: "Imagen actual" }) : portada(e.id, 0));
  const archivo = h("input", { type: "file", accept: "image/png,image/jpeg", hidden: true, onchange: async () => { const x = archivo.files[0]; archivo.value = ""; if (x) await cambiaImagen(x); } });
  async function cambiaImagen(x) {
    try {
      if (x && x.size > 5 * 2 ** 20) throw new Error("La imagen no puede pasar de 5 MB.");
      const r = await fetch(`/api/equipos/${e.id}/portada`, { method: x ? "PUT" : "DELETE", body: x || undefined }), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "No se ha podido cambiar la imagen.");
      quita.hidden = !x; pon(x && Date.now()); refrescar();
    } catch (err) { avisar(err.message, true); }
  }
  const quita = h("button", { type: "button", class: "suave", hidden: !e.portada, onclick: () => cambiaImagen(null) }, "Quitar"); pon(e.portada);
  const f = h("form", { onsubmit: enviar },
    h("div", { class: "con-imagen" }, h("div", {}, ...varios([["nombre", "Nombre", { value: e.nombre, maxlength: 40 }], ["detalle", "Descripción", { value: e.detalle, maxlength: 255, required: false }]])), h("div", { class: "imagen" }, muestra, h("div", { class: "fila" }, h("button", { type: "button", class: "suave", onclick: () => archivo.click() }, "Cambiar imagen"), quita), archivo)),
    !quieto && h("p", { class: "nota" }, e.estado === "suspendido" ? "Está suspendido: para cambiarlo, inícialo y páralo, o descarta lo abierto." : "Está en marcha. Para cambiar el hardware y los medios, páralo primero."),
    h("fieldset", { disabled: !quieto }, h("legend", {}, "Equipo"), ...varios(equipo(e)), ...varios([[["video", "Tarjeta gráfica", { opciones: VIDEOS, value: e.video }], ["tarjeta_red", "Tarjeta de red", { opciones: TARJETAS, value: e.tarjeta_red }]]])),
    // Lo que ese escritorio no admite no se ofrece: aquí se dice y el resto se cambia como siempre.
    h("fieldset", { disabled: !quieto }, h("legend", {}, "Discos y medios"), e.limitado ? [...varios([["disco_bus", "Conexión de los discos", { opciones: BUSES, value: e.disco_bus }]]), h("p", { class: "nota" }, "En este escritorio no se pueden conectar CD ni disquetes, cambiar desde dónde arranca ni añadir otro disco.")] : [h("div", { class: "etiqueta" }, "CD y disquetes conectados"), lista, ...varios([[["arranque", "Arranca desde", { opciones: ARRANQUES, value: e.arranque }], ["disco_bus", "Conexión de los discos", { opciones: BUSES, value: e.disco_bus }]]]),
      e.disco2_gb ? casilla("quitar2", `Quitar el segundo disco (${e.disco2_gb} GB)`, false, "Se borra para siempre lo que contenga.", { "data-sin-borrador": true }) : campo(["disco2", "Añadir un segundo disco, en GB", { type: "number", min: 0, max: 1024, value: 0, required: false, ayuda: "Sale vacío: hay que darle formato dentro del escritorio. No se guarda en las plantillas ni en los puntos de recuperación, y no se borra al restaurar." }])]),
    h("fieldset", {}, h("legend", {}, "Encendido y apagado"), ...varios([[["apagar_inactivo", "Pararlo si nadie lo mira durante", { opciones: tiempos(e.apagar_inactivo), value: String(e.apagar_inactivo) }], ["apagar_tras", "Tiempo máximo encendido", { opciones: tiempos(e.apagar_tras), value: String(e.apagar_tras) }]]]),
      casilla("suspender_inactivo", "Al estar sin usar, suspenderlo en vez de pararlo", !!e.suspende_inactivo, "Guarda lo que haya abierto. Si no se puede, se para como siempre."),
      casilla("temporal", "De usar y tirar", !!e.temporal, "Se elimina con todo su contenido en cuanto se para."), alMenos("gestor") && casilla("servidor", "Es un servidor", !!e.servidor, "Arranca solo con el portal, vuelve si se cae y no se para por tiempo ni por falta de uso.")), pie);
  const d = dialogo("Editar escritorio", f);
  d.classList.add("ancho"); pintaMedios();
}
async function verXml(e) {
  try {
    const r = await consultar(() => api(`equipos/${e.id}/xml`)); if (!r) return;
    const d = dialogo("Definición de la máquina", h("p", { class: "tenue" }, r.vivo ? "Lo que libvirt está usando ahora mismo. Solo lectura." : "Lo que se usará al iniciarlo. Solo lectura."), h("pre", { class: "xml", tabindex: 0 }, r.xml),
      h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: async () => { try { await navigator.clipboard.writeText(r.xml); } catch { getSelection().selectAllChildren(d.querySelector("pre")); return avisar("Pulsa Ctrl+C para copiarlo."); } avisar("Copiado."); } }, "Copiar"), h("button", { onclick: () => d.close() }, "Cerrar")));
    d.classList.add("ancho");
  } catch (err) { avisar(err.message, true); }
}
ganchos.opciones.push((e) => {
  const fijo = ["creando", "restaurando", "borrando", "guardando"].includes(e.estado);
  return [!fijo && e.estado !== "suspendiendo" && e.editable && ["Editar", () => editar(e)], !fijo && alMenos("docente") && datos.personas.length > 1 && ["Cambiar de dueño", () => pedir("Cambiar de dueño", `«${e.nombre}» pasa con todos sus archivos a otra persona. ${e.dueno_nombre} dejará de verlo.`,
    [["dueno", "Nuevo dueño", { opciones: datos.personas.map((p) => [String(p.id), quien(p)]), value: String(e.dueno) }]], "Cambiar", (v) => api(`equipos/${e.id}/dueno`, "POST", { dueno: +v.dueno }))],
  yo.rol === "admin" && !["creando", "borrando"].includes(e.estado) && ["Ver el XML", () => verXml(e)]].filter(Boolean);
});
const senal = (ico, texto) => h("span", { class: "chapa sola", role: "img", "aria-label": texto, title: texto }, icono(ico));
ganchos.chapas.push((e) => [e.temporal ? senal("reloj", "De usar y tirar: se elimina al pararlo") : null, e.servidor ? senal("servidor", "Servidor: arranca solo con el portal") : null].filter(Boolean));
ganchos.informacion.push((e) => {
  const so = datos.sistemas.find((s) => s.id === e.so), dato = (k, v) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v));
  const l = [e.detalle && dato("Descripción", e.detalle), e.temporal && dato("Duración", "De usar y tirar: se elimina al pararlo"), e.servidor && dato("Servidor", "Arranca solo con el portal"), so && dato("Equipo", [so.nombre, FIRMWARES.find(([k]) => k === e.firmware)[1], e.tpm && "TPM 2.0"].filter(Boolean).join(" · ")), e.disco_gb > 0 && dato("Disco", `${e.disco_gb} GB`), e.disco2_gb > 0 && dato("Segundo disco", `${e.disco2_gb} GB`),
    e.medios.length > 0 && dato("Medios", e.medios.map((i) => datos.medios.find((m) => m.id === i)?.nombre || "De otra persona").join(", "))].filter(Boolean);
  return [l.length > 0 && h("dl", { class: "mas-datos" }, l), reglaDe(e)].filter(Boolean);
});
ganchos.campos.push((para) => para === "clase" ? [["parar_solo", "Parar los escritorios si nadie los mira durante", { opciones: tiempos() }]] : []);

// Aviso de apagado, en la tarjeta
export function avisoApagado(e) {
  if (!e.apaga) return null;
  const uso = e.apaga_por === "inactividad";
  return h("div", { class: "nota apaga" }, h("span", {}, uso ? `Se parará a las ${hora(e.apaga)} porque nadie lo está usando.` : `Se parará a las ${hora(e.apaga)}: es su tiempo máximo. Guarda tu trabajo.`),
    e.apaga_motivo && h("span", {}, e.apaga_motivo),
    e.apaga_boton && h("button", { class: "suave", "data-k": "s" + e.id, onclick: () => intentar(() => api(`equipos/${e.id}/seguir`, "POST", { apaga: e.apaga })) }, e.apaga_boton));
}

// Medios
const subidas = new Map();                  // id → { archivo, hecho, parada, xhr }. Vive mientras no se recargue la página
addEventListener("beforeunload", (ev) => { if ([...subidas.values()].some((s) => !s.parada)) ev.preventDefault(); });
export const trozo = (url, dato, desde, s, avance) => new Promise((bien, mal) => {
  const x = new XMLHttpRequest(); s.xhr = x; x.open("PUT", `${url}?desde=${desde}`); x.setRequestHeader("Content-Type", "application/octet-stream");
  x.upload.onprogress = (ev) => { s.hecho = desde + ev.loaded; avance(); };
  x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch { /* respuesta de un intermediario */ } bien([x.status, d]); };
  x.onerror = x.onabort = () => mal(new Error("corte")); x.send(dato);
});
function pintaSubida(id, s) {
  const e = document.querySelector(`[data-subida="${id}"]`); if (!e) return;
  e.querySelector("progress").value = s.hecho; e.querySelector("span").textContent = `${Math.floor(100 * s.hecho / s.archivo.size)} % de ${peso(s.archivo.size)}`;
}
async function subir(id, archivo, desde, tam) {
  const s = { archivo, hecho: desde, parada: false }; let fallos = 0;
  subidas.set(id, s); pintar();
  while (!s.parada) {
    try {
      const [estado, d] = await trozo(`/api/medios/${id}/datos`, archivo.slice(desde, desde + tam), desde, s, () => pintaSubida(id, s));
      if (estado === 200 || (estado === 409 && Number.isInteger(d.recibido))) { if (d.recibido > desde) fallos = 0; desde = s.hecho = d.recibido; }
      else if (estado === 507 || (estado < 500 && estado !== 409)) { subidas.delete(id); avisar(d.error || "No se ha podido subir.", true); break; }
      else throw new Error("corte");
      if (d.listo) { subidas.delete(id); avisar(`«${archivo.name}» ya está listo.`); break; }
    } catch {
      if (s.parada) break;
      if (++fallos > 12) { s.parada = true; avisar("La subida se ha detenido por falta de conexión. Pulsa «Continuar» cuando vuelva.", true); break; }
      await new Promise((r) => setTimeout(r, Math.min(20000, 1000 * 2 ** fallos)));
      try { desde = (await api("medios/" + id)).recibido; } catch { /* se vuelve a probar */ }
    }
  }
  refrescar();
}
const TROZO = 64 * 2 ** 20;
function parar(m) { const s = subidas.get(m.id); if (s) { s.parada = true; s.xhr?.abort(); } pintar(); }
function continuar(m) {
  const s = subidas.get(m.id), sigue = async (archivo) => {
    if (archivo.size !== m.tam || (m.archivo && archivo.name !== m.archivo)) return avisar(`Elige el mismo archivo${m.archivo ? `: «${m.archivo}»` : ""}.`, true);
    subir(m.id, archivo, (await api("medios/" + m.id)).recibido, TROZO);
  };
  if (s) return sigue(s.archivo).catch((e) => avisar(e.message, true));
  const i = h("input", { type: "file", hidden: true, onchange: () => { if (i.files[0]) sigue(i.files[0]).catch((e) => avisar(e.message, true)); i.remove(); } });
  document.body.append(i); i.click();
}
function anadirMedio() {
  let elegido = null, deRed = false;
  const cerrar = () => d.close(), zona = h("div"), $ = (n) => f.elements[n];
  const pon = (x) => {
    if (!x) return;
    elegido = x; rotulo.replaceChildren(h("strong", {}, x.name), h("small", {}, peso(x.size)));
    if (!$("nombre").value) $("nombre").value = x.name.replace(/\.[a-z0-9]{2,4}$/i, "").slice(0, 60);
    $("tipo").value = x.size <= 2949120 && !/\.iso$/i.test(x.name) ? "disquete" : "iso";
  };
  const rotulo = h("span", {}, h("strong", {}, "Elige un archivo o suéltalo aquí"), h("small", {}, "ISO de CD o DVD, o imagen de disquete"));
  const suelta = h("label", { class: "zona-suelta", ondragover: (ev) => { ev.preventDefault(); suelta.classList.add("encima"); }, ondragleave: () => suelta.classList.remove("encima"), ondrop: (ev) => { ev.preventDefault(); suelta.classList.remove("encima"); pon(ev.dataTransfer.files[0]); } },
    icono("subir"), rotulo, h("input", { type: "file", "aria-label": "Archivo", accept: ".iso,.img,.ima,.flp,.vfd", onchange: (ev) => pon(ev.target.files[0]) }));
  const origen = () => zona.replaceChildren(deRed ? campo(["url", "Dirección", { type: "url", placeholder: "https://…/sistema.iso", maxlength: 2000, ayuda: "Enlace directo al archivo, con https. Lo descarga el servidor: puedes cerrar esta página." }]) : suelta);
  const [enviar, pie] = envio("Añadir", async (v) => {
    if (!deRed && !elegido) throw new Error("Elige un archivo.");
    const r = await api("medios", "POST", { nombre: v.nombre, detalle: v.detalle, tipo: v.tipo, ...(deRed ? { url: v.url.trim() } : { tam: elegido.size, archivo: elegido.name }) });
    if (!deRed) { await refrescar(); subir(r.id, elegido, 0, r.trozo); }
  }, () => cerrar());
  const elige = (red, t, ico) => h("label", {}, h("input", { type: "radio", name: "origen", checked: red === deRed, onchange: () => { deRed = red; origen(); } }), h("span", {}, icono(ico), t));
  const f = h("form", { onsubmit: enviar }, h("div", { class: "segmento", role: "radiogroup", "aria-label": "De dónde sale" }, elige(false, "Desde este equipo", "subir"), elige(true, "Desde internet", "enlace")), zona,
    h("div", { class: "dos" }, campo(["nombre", "Nombre", { maxlength: 60 }]), campo(["tipo", "Tipo", { opciones: [["iso", "CD o DVD (ISO)"], ["disquete", "Disquete"]] }])), campo(["detalle", "Descripción", { maxlength: 255, required: false }]), pie);
  const d = dialogo("Añadir un medio", f); origen();
}
async function borrarMedio(m) {
  let r; try { r = await api("medios/" + m.id); } catch (e) { return avisar(e.message, true); }
  const nombres = r.usan.slice(0, 5).map((u) => `«${u.nombre}» de ${u.de}`), resto = r.usan.length - nombres.length + r.otros;
  confirmarBorrado(`Eliminar «${m.nombre}»`, "medios/" + m.id, {}, [r.usos ? `Lo tienen conectado ${nombres.join(", ")}${resto ? `${nombres.length ? " y " : ""}${resto} ${nombres.length ? "más" : resto > 1 ? "escritorios de otras personas" : "escritorio de otra persona"}` : ""}. Se quitará de ellos y se borrará para siempre.` : "Ningún escritorio lo usa. Se borra para siempre."],
    "Eliminar", async (ruta) => { parar(m); subidas.delete(m.id); await api(ruta, "DELETE"); avisar("Medio eliminado."); await refrescar(); });
}
function filaMedio(m) {
  const s = subidas.get(m.id), sube = m.estado === "subiendo", baja = m.estado === "bajando", activa = sube && s && !s.parada, hecho = s ? Math.max(s.hecho, m.recibido) : m.recibido;
  const pct = m.tam ? Math.floor(100 * hecho / m.tam) : 0;
  const l = m.mio ? [["Editar", () => pedir("Editar medio", null, [["nombre", "Nombre", { value: m.nombre, maxlength: 60 }], ["detalle", "Descripción", { value: m.detalle, maxlength: 255, required: false }]], "Guardar", (v) => api(`medios/${m.id}/editar`, "POST", v))],
    m.estado === "listo" && ["Compartir", async () => { try { const r = await api("medios/" + m.id); compartir(`Compartir «${m.nombre}»`, r.compartido, (lista) => api(`medios/${m.id}/compartir`, "POST", { lista })); } catch (e) { avisar(e.message, true); } }],
    datos.personas.filter((p) => p.rol !== "alumno").length > 1 && ["Cambiar de dueño", () => pedir("Cambiar de dueño", null, [["dueno", "Nuevo dueño", { opciones: datos.personas.filter((p) => p.rol !== "alumno").map((p) => [String(p.id), quien(p)]), value: String(m.dueno) }]], "Cambiar", (v) => api(`medios/${m.id}/dueno`, "POST", { dueno: +v.dueno }))],
    ["Eliminar", () => borrarMedio(m), 1]] : [];
  return h("article", { class: "medio", "data-id": m.id }, h("span", { class: "dibujo" + (m.estado === "error" ? " mal" : "") }, icono(m.tipo === "iso" ? "cd" : "disquete")),
    h("div", { class: "que" }, h("h3", {}, m.nombre), m.detalle && h("p", {}, m.detalle), h("p", { class: "tenue" }, [m.tipo === "iso" ? "CD o DVD" : "Disquete", m.tam > 0 && peso(m.tam), m.dueno === yo.id ? "Tuyo" : m.dueno_nombre, m.estado === "listo" && (m.usos ? `Conectado a ${m.usos} ${m.usos > 1 ? "escritorios" : "escritorio"}` : "Sin usar")].filter(Boolean).join(" · ")),
      (sube || baja) && h("div", { class: "avance-medio", "data-subida": activa ? m.id : null }, h("progress", { max: m.tam || 1, value: hecho, "aria-label": "Progreso de " + m.nombre }), h("span", {}, baja && !m.tam ? "Conectando…" : `${pct} % de ${peso(m.tam)}`)),
      m.estado === "error" && h("p", { class: "nota mal" }, m.aviso), sube && !activa && h("p", { class: "nota" }, "Sin terminar. Continúa con el mismo archivo antes de dos días o se descartará.")),
    h("div", { class: "fila acciones" }, m.estado === "listo" && m.tipo === "iso" && boton("mas", "Crear escritorio", "suave", () => nuevoEscritorio(m.id), { "data-k": "c" + m.id }), activa && h("button", { class: "suave", "data-k": "d" + m.id, onclick: () => parar(m) }, "Detener"),
      sube && !activa && h("button", { "data-k": "t" + m.id, onclick: () => continuar(m) }, "Continuar"), baja && h("button", { class: "suave", "data-k": "d" + m.id, onclick: () => intentar(() => api(`medios/${m.id}/detener`, "POST")) }, "Detener"),
      m.estado === "error" && m.de_red && h("button", { "data-k": "t" + m.id, onclick: () => intentar(() => api(`medios/${m.id}/reintentar`, "POST")) }, "Reintentar"), menuDe("d" + m.id, l)));
}
function verMedios() {
  const alta = () => boton("mas", "Añadir un medio", null, anadirMedio);
  if (!datos.medios.length) return [cinta("Medios", "Imágenes de CD, DVD y disquete"), vacio("Instala cualquier sistema", "Sube la imagen ISO de un sistema operativo y crea con ella un escritorio desde cero. También sirve para llevar programas o controladores a un escritorio.", h("div", { class: "fila centro" }, alta()))];
  return [cinta("Medios", "Imágenes de CD, DVD y disquete"), h("div", { class: "util" }, h("p", { class: "tenue" }, `${datos.medios.length} ${datos.medios.length > 1 ? "medios" : "medio"}, ${peso(datos.medios.reduce((n, m) => n + m.tam, 0))}`), h("span", { class: "hueco" }), alta()), h("div", { class: "medios" }, datos.medios.map(filaMedio))];
}

// Apagado automático por categoría
function verApagado() {
  const pon = (c, k, v) => { const a = { tras: 0, inactivo: 0, ...datos.apagados[c.id] }; intentar(() => api("apagado", "POST", { categoria: c.id, ...a, [k]: v }), "Guardado."); };
  const elige = (c, k, texto) => { const v = datos.apagados[c.id]?.[k] || 0; return h("select", { "aria-label": `${texto}, ${c.nombre}`, "data-k": k + c.id, onchange: (ev) => pon(c, k, +ev.target.value) }, tiempos(v).map(([n, t]) => h("option", { value: n, selected: +n === v }, t))); };
  return [cinta("Apagado automático", "Que nadie deje escritorios encendidos sin necesidad"), h("p", { class: "nota guia" }, "Cinco minutos antes sale un aviso en la tarjeta y en la pantalla del escritorio. Si un escritorio tiene su propio límite, vale el más corto. Los marcados como servidor no se paran."),
    cuadro([datos.categorias.length > 1 ? "Categoría" : "Dónde", "Si nadie lo mira durante", "Tiempo máximo encendido"], datos.categorias.map((c) => [h("strong", {}, datos.categorias.length > 1 ? c.nombre : "Todos los escritorios"), elige(c, "inactivo", "Sin uso"), elige(c, "tras", "Tiempo máximo")])), reglasApagado()];
}
ganchos.vistas.push({ id: "medios", titulo: "Medios", icono: "cd", rol: "docente", seccion: "Docencia", orden: 30, ver: verMedios },
  { id: "apagado", titulo: "Apagado automático", icono: "reloj", rol: "gestor", seccion: "Gestión", orden: 60, ver: verApagado, al_entrar: olvidarReglas });
