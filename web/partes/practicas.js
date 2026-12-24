import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, dialogo, ganchos, h, intentar, menuDe, pedir, pintar, vacio, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { confirmarBorrado } from "./efecto.js";
import { bloque, campos, destinatarios, envio, equipo, leer, repartoEnDosPasos } from "./despliegues.js";
import { cuantos } from "./tarea.js";
import { num, practicaAlumno, puntos, senal } from "./practica.js";
import { verAtascados } from "./atascados.js";
import { verCarrera } from "./carrera.js";
import { borradores, cargarBorradores } from "./laboratorio.js";
import { avisosDe, catalogoHuecos, datosEn, editorHuecos, insertar, leerCampo, verDatos } from "./huecos.js";

let lista = null, mias = null, detalle = null, atascados = null, carrera = null, tipos = null, espera, suyos = [];
const ruta = () => location.hash.slice(1).split("/"), aqui = () => ruta()[0] === "practicas", idActual = () => aqui() ? ruta()[1] : null, enAtascados = () => !!idActual() && ruta()[2] === "atascados" && alMenos("docente"), enCarrera = () => !!idActual() && ruta()[2] === "carrera" && alMenos("docente");
const nuevoId = () => [...crypto.getRandomValues(new Uint8Array(8))].map((b) => (b % 36).toString(36)).join("");
const ojoSalida = "Lo que ha contestado su escritorio";

async function cargar() {
  clearTimeout(espera);
  if (!yo || !aqui()) return;
  if (enAtascados()) return cargarAtascados(idActual());
  if (enCarrera()) return cargarCarrera(idActual());
  const id = idActual(), antes = JSON.stringify([lista, mias, detalle, suyos]);
  try {
    if (!alMenos("docente")) mias = await api("repartos/mios");
    else if (id) { const d = await api("repartos/" + encodeURIComponent(id)); if (idActual() !== id) return; detalle = d; }
    else [lista, mias, suyos] = [await api("practicas"), (await api("repartos/mios")).filter((x) => x.escritorio), await cargarBorradores()];
  } catch (e) { if (id && idActual() === id && detalle?.id !== id) detalle = { id, error: e.message }; }
  if (JSON.stringify([lista, mias, detalle, suyos]) !== antes) pintar(true);
  if (suyos.some((x) => x.validando) || mias?.some((x) => x.comprobando) || detalle?.personas?.some((x) => EN_MARCHA[x.estado])) espera = setTimeout(cargar, 1200);
}
// Se repite sola con cada actualización del estado y solo repinta si algo cambia.
async function cargarAtascados(id) {
  const antes = JSON.stringify(atascados);
  let d;
  try { d = await api(`repartos/${encodeURIComponent(id)}/atascados`); } catch (e) { d = { ...(atascados?.id === id && atascados), error: e.message }; }
  if (idActual() !== id || !enAtascados()) return;
  atascados = { ...d, id };
  if (JSON.stringify(atascados) !== antes) pintar(true);
}
// Proyectada no se pide nada con nombres. Se repite sola con cada actualización del estado.
async function cargarCarrera(id) {
  const antes = JSON.stringify(carrera);
  let d;
  try { d = await api(`repartos/${encodeURIComponent(id)}/carrera`); } catch (e) { d = { ...(carrera?.id === id && carrera), error: e.message }; }
  if (idActual() !== id || !enCarrera()) return;
  carrera = { ...d, id };
  if (JSON.stringify(carrera) !== antes) pintar(true);
}
ganchos.datos.push(cargar);
addEventListener("hashchange", () => { detalle = atascados = carrera = null; cargar(); });
const losTipos = async () => tipos ||= await api("practicas/tipos");
const tipo = (t) => tipos.find((x) => x.tipo === t);

// Lo que se leería si el docente no escribe nada: se propone y se puede cambiar.
const FRASES = {
  archivo: (c) => c.ruta && `Existe ${c.ruta}` + (c.contiene ? ` y contiene «${c.contiene}»` : ""), paquete: (c) => c.paquete && `Está instalado ${c.paquete}`,
  servicio: (c) => c.servicio && `El servicio ${c.servicio} está en marcha` + (c.arranque ? " y se inicia solo" : ""), puerto: (c) => c.puerto && `Hay algo escuchando en el puerto ${c.puerto}`,
  web: (c) => c.puerto && `La página ${c.sitio || "local"}${c.puerto === 80 ? "" : ":" + c.puerto}${c.camino && c.camino !== "/" ? c.camino : ""} responde` + (c.contiene ? ` con «${c.contiene}»` : ""),
  usuario: (c) => c.usuario && `Existe el usuario ${c.usuario}` + (c.grupo ? ` y está en el grupo ${c.grupo}` : ""), grupo: (c) => c.grupo && `Existe el grupo ${c.grupo}`,
  permisos: (c) => c.ruta && `${c.ruta} tiene ${[c.modo && "permisos " + c.modo, c.dueno && "dueño " + c.dueno, c.grupo && "grupo " + c.grupo].filter(Boolean).join(", ") || "los permisos correctos"}`, orden: () => "",
};
// Sin internet y sin instalar nada: sirve en cualquier centro y está probada de principio a fin (pruebas/real_practicas.py).
const EJEMPLO = {
  titulo: "Una web que arranca sola", enunciado: "Tu empresa quiere una página de bienvenida que esté siempre en marcha.\n\n1. Crea la carpeta /srv/web y, dentro, un archivo index.html que diga «Bienvenida a mi web».\n2. Ese archivo tiene que ser de root, con permisos 644.\n3. Crea un usuario llamado web.\n4. Crea un servicio de systemd llamado miweb que ejecute, con el usuario web:\n   /usr/bin/python3 -m http.server 8080 --directory /srv/web\n5. Ponlo en marcha y haz que se inicie solo con el equipo.",
  criterios: [["La página está escrita", 2, { tipo: "archivo", ruta: "/srv/web/index.html", contiene: "Bienvenida a mi web" }, "Se llama index.html y va en /srv/web."], ["El servicio está en marcha y se inicia solo", 2, { tipo: "servicio", servicio: "miweb", arranque: true }, "Repasa systemctl enable y systemctl start."],
    ["Hay algo escuchando en el puerto 8080", 1, { tipo: "puerto", puerto: 8080, protocolo: "tcp" }, "Mira por qué se ha parado con journalctl -u miweb."], ["Al abrir la web sale la bienvenida", 2, { tipo: "web", puerto: 8080, camino: "/", contiene: "Bienvenida a mi web" }, ""],
    ["Solo root puede cambiar la página", 1, { tipo: "permisos", ruta: "/srv/web/index.html", modo: "644", dueno: "root" }, "Mira ls -l y chmod."], ["Existe el usuario web", 1, { tipo: "usuario", usuario: "web" }, ""],
    ["El servidor no es root", 1, { tipo: "orden", orden: "systemctl show miweb -p User --value", como: "admin", codigo: 0, salida: "web", compara: "igual" }, "", true]].map(([texto, p, comprobacion, pista, oculto]) => ({ texto, puntos: p, comprobacion, pista, tiempo: 10, oculto })),
};

// ---- Editor
const unCampo = (f, c) => {
  const v = c[f.nombre] ?? f.defecto ?? "";
  if (f.clase === "si") return campo([f.nombre, f.etiqueta, { type: "checkbox", checked: c[f.nombre] === true }]);
  if (f.clase === "opcion") return campo([f.nombre, f.etiqueta, { opciones: f.opciones, value: v || f.opciones[0][0] }]);
  if (f.clase === "orden") { const n = campo([f.nombre, f.etiqueta, { filas: 3, placeholder: f.ejemplo }]); n.querySelector("textarea").value = v; n.querySelector("textarea").spellcheck = false; n.append(h("div", { class: "tenue" }, f.ayuda)); return n; }
  return campo([f.nombre, f.etiqueta + (f.vacio ? " (opcional)" : ""), { required: !f.vacio, value: String(c[f.nombre] === null ? "" : v), placeholder: f.ejemplo, ayuda: f.ayuda, maxlength: 300, autocapitalize: "none", spellcheck: "false", ...(f.clase === "entero" && !String(v).includes("{{") ? { type: "number", min: f.minimo, max: f.maximo } : {}) }]);
};
let contador = 0;
// Los mismos campos se repiten en cada criterio: sus identificadores no pueden coincidir.
const unicos = (nodo) => { const n = "-c" + ++contador; for (const x of nodo.querySelectorAll("[id]")) x.id += n; for (const x of nodo.querySelectorAll("[for]")) x.htmlFor += n; for (const x of nodo.querySelectorAll("[aria-describedby]")) x.setAttribute("aria-describedby", x.getAttribute("aria-describedby") + n); return nodo; };

function criterio(x, { quitar, mover, huecos }) {
  const c = x.comprobacion || { tipo: "paquete" }, suyos = h("div", {}), t = campo(["tipo", "Qué se comprueba", { opciones: tipos.map((y) => [y.tipo, y.titulo]), value: c.tipo }]), select = t.querySelector("select");
  const dice = campo(["texto", "Cómo lo lee el alumnado", { maxlength: 200, value: x.texto || "" }]), entrada = dice.querySelector("input");
  const leerSuyo = () => { const d = { tipo: select.value }; for (const f of tipo(select.value).campos) { const i = suyos.querySelector(`[name="${f.nombre}"]`); d[f.nombre] = leerCampo(f, i); } return d; };
  const sugerir = () => { entrada.placeholder = FRASES[select.value]?.(leerSuyo()) || "Por ejemplo, La configuración no tiene errores"; entrada.required = !FRASES[select.value]?.(leerSuyo()); };
  const poner = (v) => { suyos.replaceChildren(...tipo(select.value).campos.map((f) => unCampo(f, v))); unicos(suyos); sugerir(); };
  select.addEventListener("change", () => poner({})); suyos.addEventListener("input", sugerir);
  const barra = huecos?.barra(() => suyos.querySelector("input:not([type=checkbox]),textarea") || entrada);
  const caja = unicos(h("div", { class: "caja criterio" }, h("div", { class: "entre" }, h("strong", { class: "cual" }), h("div", { class: "botones-c" }, h("button", { type: "button", class: "suave", "aria-label": "Subir", title: "Subir", onclick: () => mover(caja, -1) }, "↑"), h("button", { type: "button", class: "suave", "aria-label": "Bajar", title: "Bajar", onclick: () => mover(caja, 1) }, "↓"),
<<<<<<< HEAD
    h("button", { type: "button", class: "suave", "data-quita": true, "aria-label": "Quitar este criterio", title: "Quitar", onclick: () => quitar(caja) }, icono("cierra")))),
  h("div", { class: "cabe" }, t, campo(["puntos", "Puntos", { type: "number", min: 0.01, max: 100, step: "any", value: x.puntos ?? 1 }])), suyos, dice,
||||||| ebf20e7
    h("button", { type: "button", class: "suave", "aria-label": "Quitar este criterio", title: "Quitar", onclick: () => quitar(caja) }, icono("cierra")))),
  h("div", { class: "cabe" }, t, campo(["puntos", "Puntos", { type: "number", min: 0.01, max: 100, step: "any", value: x.puntos ?? 1 }])), suyos, dice,
=======
    h("button", { type: "button", class: "suave", "aria-label": "Quitar este criterio", title: "Quitar", onclick: () => quitar(caja) }, icono("cierra")))),
  h("div", { class: "cabe" }, t, campo(["puntos", "Puntos", { type: "number", min: 0.01, max: 100, step: "any", value: x.puntos ?? 1 }])), suyos, dice, barra,
>>>>>>> 2cd724e
  h("details", { class: "mas" }, h("summary", {}, "Pista, tiempo y ocultar"), campo(["pista", "Pista si no lo consigue", { maxlength: 300, required: false, value: x.pista || "", ayuda: "Sale al pulsar «Comprobar» cuando no se cumple." }]),
    campo(["tiempo", "Tiempo máximo, en segundos", { type: "number", min: 1, max: 60, value: x.tiempo || 10 }]), campo(["oculto", "Ocultarlo al alumnado", { type: "checkbox", checked: x.oculto }]))));
  poner(c);
  const valor = (n) => caja.querySelector(`[name="${n}"]`);
  return { caja, leer: () => ({ id: x.id || (x.id = nuevoId()), texto: entrada.value.trim() || entrada.placeholder, puntos: +valor("puntos").value, pista: valor("pista").value, tiempo: +valor("tiempo").value, oculto: valor("oculto").checked, comprobacion: leerSuyo() }) };
}

async function editar(id, desde) {
  const x = await intentar(async () => { await losTipos(); return id ? await api("practicas/" + id) : { titulo: "", enunciado: "", plantilla: null, criterios: [], ...desde }; });
  if (!x) return;
  // Con un portal que no sabe de huecos no se ofrecen: guardaría `{{puerto}}` y es lo que vería el alumnado.
  const catalogo = await catalogoHuecos(), huecos = catalogo && editorHuecos(catalogo, x.huecos || []);
  const cajas = [], nodo = h("div", {}), total = h("span", { class: "tenue" }), plantillas = datos.plantillas.filter((p) => p.estado === "lista" && p.activa).map((p) => [p.id, p.nombre]);
  if (x.plantilla && !plantillas.some(([p]) => p === x.plantilla)) plantillas.push([x.plantilla, "Una que ya no está disponible"]);
  const contar = () => { cajas.forEach((c, i) => { c.caja.querySelector(".cual").textContent = "Criterio " + (i + 1); }); const s = cajas.reduce((n, c) => n + (+c.caja.querySelector('[name="puntos"]').value || 0), 0); total.textContent = cajas.length ? `${cuantos(cajas.length, "criterio", "criterios")}, ${puntos(s)}. La nota se propone sobre 10.` : ""; };
  const pon = (y) => { const c = criterio(y, { huecos, quitar: (n) => { cajas.splice(cajas.findIndex((z) => z.caja === n), 1); n.remove(); contar(); }, mover: (n, d) => { const i = cajas.findIndex((z) => z.caja === n), j = i + d; if (j < 0 || j >= cajas.length) return; [cajas[i], cajas[j]] = [cajas[j], cajas[i]]; nodo.replaceChildren(...cajas.map((z) => z.caja)); contar(); } }); cajas.push(c); nodo.append(c.caja); contar(); return c; };
  const arriba = h("div", {}, h("div", { class: "dos" }, campo(["titulo", "Título", { maxlength: 60, value: x.titulo, placeholder: "Por ejemplo, Una web que arranca sola" }]), campo(["plantilla", "Plantilla de los escritorios", { opciones: plantillas, value: x.plantilla || plantillas[0]?.[0] }])), campo(["enunciado", "Enunciado", { filas: 7, placeholder: "Qué tiene que hacer, paso a paso." }]));
  const e = arriba.querySelector("textarea"); e.value = x.enunciado; e.required = false; e.maxLength = 20000;
  nodo.addEventListener("input", contar); x.criterios.forEach(pon);
  if (huecos) { arriba.append(huecos.barra(() => e), huecos.nodo); insertar(arriba, nodo); }
  envio(id ? "Editar práctica" : "Nueva práctica", [arriba, h("h3", {}, "Qué se comprueba"), h("p", { class: "tenue" }, "Pupitre lo mira dentro de cada escritorio y propone una nota. El alumnado lee el texto, nunca la comprobación."), nodo,
<<<<<<< HEAD
    h("div", { class: "fila" }, h("button", { type: "button", class: "suave", "data-mas": ".caja.criterio", onclick: () => { const c = pon({}); c.caja.scrollIntoView({ block: "center" }); c.caja.querySelector("select").focus(); } }, icono("mas"), "Añadir criterio"), total)], "Guardar", async () => {
    const d = { titulo: arriba.querySelector('[name="titulo"]').value, plantilla: arriba.querySelector('[name="plantilla"]').value || null, enunciado: e.value, criterios: cajas.map((c) => c.leer()), cambiado: x.cambiado };
||||||| ebf20e7
    h("div", { class: "fila" }, h("button", { type: "button", class: "suave", onclick: () => { const c = pon({}); c.caja.scrollIntoView({ block: "center" }); c.caja.querySelector("select").focus(); } }, icono("mas"), "Añadir criterio"), total)], "Guardar", async () => {
    const d = { titulo: arriba.querySelector('[name="titulo"]').value, plantilla: arriba.querySelector('[name="plantilla"]').value || null, enunciado: e.value, criterios: cajas.map((c) => c.leer()), cambiado: x.cambiado };
=======
    h("div", { class: "fila" }, h("button", { type: "button", class: "suave", onclick: () => { const c = pon({}); c.caja.scrollIntoView({ block: "center" }); c.caja.querySelector("select").focus(); } }, icono("mas"), "Añadir criterio"), total)], "Guardar", async () => {
    const d = { titulo: arriba.querySelector('[name="titulo"]').value, plantilla: arriba.querySelector('[name="plantilla"]').value || null, enunciado: e.value, criterios: cajas.map((c) => c.leer()), cambiado: x.cambiado, ...(huecos ? { huecos: huecos.leer() } : {}) };
>>>>>>> 2cd724e
    await api("practicas" + (id ? "/" + id : ""), "POST", d); avisar(id ? "Guardada. Lo que ya está repartido no cambia hasta que lo actualices." : "Práctica creada. Pruébala antes de repartirla."); cargar();
    const ojo = huecos && !d.huecos.length && avisosDe([d.enunciado, ...d.criterios.flatMap((c) => [c.texto, c.pista, c.comprobacion.orden, c.comprobacion.contiene])]);
    if (ojo) avisar(`Has escrito {{${ojo}}} y no hay ningún hueco con ese nombre: se verá tal cual.`, true);
  }, "ancho");
}
function importar() {
  const i = h("input", { type: "file", accept: ".json,application/json", onchange: async () => {
    const f = i.files[0]; if (!f) return;
    const r = await intentar(async () => { if (f.size > 250000) throw new Error("Ese archivo es demasiado grande para ser una práctica."); let d; try { d = JSON.parse(await f.text()); } catch { throw new Error("Ese archivo no es una práctica de Pupitre."); } return api("practicas/importar", "POST", d); }, "Práctica importada.");
    if (r?.aviso) avisar(r.aviso, true); if (r) cargar();
  } }); i.click();
}

// Lo que se ejecuta, para leerlo antes de fiarse
const queHace = (c) => h("code", { class: "orden-ver" }, c.tipo === "orden" ? c.orden : tipo(c.tipo).campos.filter((f) => c[f.nombre] !== "" && c[f.nombre] != null && c[f.nombre] !== false).map((f) => `${f.etiqueta}: ${c[f.nombre] === true ? "sí" : c[f.nombre]}`).join("\n"));
const listaDe = (l) => h("ul", { class: "bloques" }, l.map((c) => h("li", {}, h("span", { class: "chapa" }, num(c.puntos)), h("strong", {}, c.texto), h("span", { class: "tenue" }, tipo(c.comprobacion.tipo).titulo), h("div", { class: "ojo" }, queHace(c.comprobacion)))));
async function revisar(id) {
  const x = await intentar(async () => { await losTipos(); return api("practicas/" + id); }); if (!x) return;
  const d = dialogo("Revisar las órdenes", h("p", {}, "Esta práctica viene de un archivo o de un programa. Sus órdenes se ejecutan con todos los permisos dentro de cada escritorio: léelas antes de usarla con la clase."), listaDe(x.criterios.filter((c) => c.comprobacion.tipo === "orden")),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Ahora no"), h("button", { onclick: async () => { d.close(); await intentar(() => api(`practicas/${id}/revisada`, "POST"), "Ya puedes repartirla."); cargar(); } }, "Las he leído y me fío"))); d.classList.add("ancho");
}
async function propuestas(id) {
  const x = await intentar(async () => { await losTipos(); return api("practicas/" + id); }); if (!x) return;
  const d = dialogo("Criterios propuestos", x.propuestas.map((s) => h("div", { class: "caja" }, h("strong", {}, `Propuesto por «${s.de}»`), h("p", { class: "tenue" }, `Con la cuenta ${s.usuario}, ${cuando(s.creado)}`), s.motivo && h("p", { class: "escrito" }, s.motivo), listaDe(s.datos.criterios),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => resolver(s, "descartar") }, "Descartar"), h("button", { onclick: () => resolver(s, "aceptar") }, "Añadir a la práctica")))));
  const resolver = async (s, que) => { d.close(); await intentar(() => api(`propuestas/${s.id}/${que}`, "POST"), que === "aceptar" ? "Añadidos. Repásalos y prueba la práctica." : "Descartada."); await cargar(); if (x.propuestas.length > 1) propuestas(id); };
  d.classList.add("ancho");
}

// ---- Probar
async function probar(id) {
  const x = await intentar(async () => { await losTipos(); return api("practicas/" + id); }); if (!x) return;
  const res = h("div", { "aria-live": "polite" }), donde = h("select", { id: "pr-donde" }), crear = h("button", { type: "button", class: "suave", onclick: async () => {
    if (await intentar(() => api("escritorios", "POST", { nombre: "Prueba", plantilla: x.plantilla, ram: 2048, cpu: 2, red: "internet", encender: true }), "Creando un escritorio para probar.")) poner();
  } }, "Crear uno para probar"), botones = [["vacia", "Está recién creado"], ["resuelta", "Ya la he resuelto"]].map(([k, t]) => h("button", { type: "button", class: k === "vacia" ? "suave" : null, onclick: () => lanzar(k) }, t)), aviso = h("p", { class: "tenue" });
  const poner = () => { const l = datos.escritorios.filter((e) => e.dueno === yo.id), v = donde.value; donde.replaceChildren(...l.map((e) => h("option", { value: e.id, selected: e.id === v }, e.nombre + (e.estado === "listo" ? "" : " (parado o preparándose)")))); const listo = l.find((e) => e.id === donde.value)?.estado === "listo";
    for (const b of botones) b.disabled = !listo; donde.hidden = !l.length; aviso.textContent = !l.length ? "No tienes ningún escritorio." : listo ? "" : "Inícialo y espera a que esté listo."; };
  donde.addEventListener("change", poner);
  const pinta = (r) => {
    const p = r.pasadas, por = Object.fromEntries((r.criterios || []).map((c) => [c.id, c]));
    res.replaceChildren(r.estado === "error" ? h("p", { class: "nota mal" }, r.aviso) : "", p.vacia || p.resuelta ? h("ul", { class: "bloques" }, x.criterios.map((c) => {
      const v = p.vacia?.criterios[c.id], s = p.resuelta?.criterios[c.id], q = por[c.id];
      return h("li", {}, h("span", { class: "fila" }, h("span", { class: "tenue" }, "Antes"), p.vacia && c.id in p.vacia.criterios ? senal(v) : "–", h("span", { class: "tenue" }, "Después"), p.resuelta && c.id in p.resuelta.criterios ? senal(s) : "–"), h("strong", {}, c.texto), h("span", { class: "tenue" }, puntos(c.puntos)),
        v === true && h("div", { class: "ojo" }, "Ya se cumple sin hacer nada: regala los puntos. Cámbialo."), s != null && s !== true && h("div", { class: "ojo" }, "No se cumple aunque la hayas resuelto. Repasa la comprobación o tu solución."),
        q && h("details", {}, h("summary", { class: "tenue" }, `Última prueba: ${q.dice}`), q.salida && h("pre", { class: "salida" }, q.salida)));
    })) : "", p.vacia && p.resuelta && x.criterios.every((c) => p.vacia.criterios[c.id] === false && p.resuelta.criterios[c.id] === true) ? h("p", { class: "nota guia" }, "Todo cuadra: nada se cumple al empezar y todo se cumple al acabar.") : "");
  };
  const lanzar = async (pasada) => {
    for (const b of botones) b.disabled = true;
    if (await intentar(() => api(`practicas/${id}/probar`, "POST", { escritorio: donde.value, pasada }))) { let r; aviso.textContent = "Comprobando…"; do { await new Promise((f) => setTimeout(f, 700)); r = await api(`practicas/${id}/prueba`).catch(() => ({ estado: "probando" })); } while (r.estado === "probando" && d.open); if (d.open) pinta(r); }
    poner(); cargar();
  };
  const d = dialogo(`Probar «${x.titulo}»`, h("p", {}, "Hazlo dos veces en un escritorio tuyo. Recién creado no debería cumplirse nada; cuando la hayas resuelto, todo."), x.revisar ? h("p", { class: "nota" }, "Trae órdenes sin revisar: se ejecutarán en tu escritorio.") : "",
    x.huecos && h("p", { class: "nota guia" }, "Se prueba con datos de ejemplo: ", verDatos(x.ejemplo), ". Resuélvela con esos."), h("label", { for: "pr-donde" }, "Escritorio"), donde, aviso, h("div", { class: "fila" }, x.plantilla && crear, h("span", { class: "hueco" }), botones), res, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar")));
  d.classList.add("ancho"); poner(); pinta(await api(`practicas/${id}/prueba`).catch(() => ({ pasadas: {} })));
  const reloj = setInterval(() => d.open ? !botones[0].disabled || aviso.textContent === "Comprobando…" || poner() : clearInterval(reloj), 2000);
}

// ---- Repartir
const opcionesDe = (o = {}) => [["ver_criterios", "El alumnado ve los criterios", { type: "checkbox", checked: o.ver_criterios !== 0 }], ["comprobar", "Puede pulsar «Comprobar» para saber cómo va", { type: "checkbox", checked: !!o.comprobar }], ["por_minuto", "Veces por minuto que puede comprobarse", { type: "number", min: 1, max: 10, value: o.por_minuto || 3 }]];
function repartir(x) {
  const mios = (datos.despliegues || []).filter((d) => !d.borrando), para = destinatarios(), nuevos = h("div", {}, h("h3", {}, "¿Para quién?"), para.nodo, h("h3", {}, "Escritorio de cada persona"), campos([...equipo({ plantilla: x.plantilla }), ["encender", "Iniciar los escritorios al terminar", { type: "checkbox" }]], "r"));
  const donde = campo(["despliegue", "¿Dónde la hacen?", { opciones: [["", "En escritorios nuevos, uno por persona"], ...mios.map((d) => [d.id, `En los del despliegue «${d.nombre}»`])] }]), extra = campos(opcionesDe(), "o");
  donde.querySelector("select").addEventListener("change", (ev) => { nuevos.hidden = !!ev.target.value; });
<<<<<<< HEAD
  const elegido = () => donde.querySelector("select").value;
  repartoEnDosPasos(`Repartir «${x.titulo}»`, [donde, nuevos, h("h3", {}, "Qué puede ver y hacer"), extra], "Repartir", () => { const v = elegido(), o = leer(extra); return { accion: v ? "" : "practica", id: x.id, datos: { ...(v ? { despliegue: v } : { ...leer(nuevos), para: para.leer() }), ver_criterios: o.ver_criterios, comprobar: o.comprobar, por_minuto: +o.por_minuto } }; }, async (cuerpo) => {
    const v = cuerpo.despliegue, r = await api(`practicas/${x.id}/repartir`, "POST", cuerpo);
||||||| ebf20e7
  envio(`Repartir «${x.titulo}»`, [donde, nuevos, h("h3", {}, "Qué puede ver y hacer"), extra], "Repartir", async () => {
    const v = donde.querySelector("select").value, o = leer(extra), r = await api(`practicas/${x.id}/repartir`, "POST", { ...(v ? { despliegue: v } : { ...leer(nuevos), para: para.leer() }), ver_criterios: o.ver_criterios, comprobar: o.comprobar, por_minuto: +o.por_minuto });
=======
  // Solo si el portal avisa de que no hay valores para todos.
  const repetir = campo(["repetidos", "Repartir aunque se repitan", { type: "checkbox" }]); repetir.hidden = true;
  envio(`Repartir «${x.titulo}»`, [donde, nuevos, h("h3", {}, "Qué puede ver y hacer"), extra, repetir], "Repartir", async () => {
    const v = donde.querySelector("select").value, o = leer(extra), r = await api(`practicas/${x.id}/repartir`, "POST", { ...(v ? { despliegue: v } : { ...leer(nuevos), para: para.leer() }), ver_criterios: o.ver_criterios, comprobar: o.comprobar, por_minuto: +o.por_minuto, ...(repetir.querySelector("input").checked ? { repetidos: true } : {}) })
      .catch((e) => { if (e.message.includes("se repetirán")) repetir.hidden = false; throw e; });
>>>>>>> 2cd724e
    location.hash = "practicas/" + r.id; if (v) avisar("Repartida."); else await bloque(async () => r, (n) => `Preparando ${cuantos(n, "escritorio", "escritorios")}.`);
  }, "ancho");
}

// ---- Guía
function guia() {
  const d = dialogo("Cómo se corrige", h("ul", { class: "guia-pp" }, [
    ["No es infalible.", "Quien usa el escritorio es administrador en él: con mañas puede hacer que una comprobación conteste lo que quiera, y puede leer las órdenes mientras se ejecutan. Sirve para revisar más deprisa, no como única prueba en un examen."],
    ["La nota la pones tú.", "Pupitre propone una nota según los puntos. Hay que aprobarla persona por persona, y el alumnado no ve nada hasta que la publicas."],
    ["Mira la prueba.", "En cada persona verás qué contestó su escritorio. Si algo no cuadra, abre su escritorio o pregúntale."],
    ["Un «?» no es un cero.", "Significa que no se ha podido comprobar: el escritorio no respondía o tardó demasiado. Vuelve a corregir."],
    ["«Comprobar» enseña parte.", "El alumnado solo ve si cumple cada criterio visible. Los ocultos no se ejecutan al pulsarlo, para que no se descubran antes de tiempo."],
    ["Prepara bien la plantilla.", "No la guardes con la práctica resuelta ni con apuntes dentro. Pupitre borra los historiales, no tus archivos."],
  ].map(([a, b]) => h("li", {}, h("strong", {}, a), " ", b))), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Entendido")));
}
const ojoGuia = () => h("p", { class: "nota guia" }, "Es una ayuda, no una prueba infalible: el alumnado administra su escritorio y puede falsear lo que responde. ", h("button", { class: "enlace", onclick: guia }, "Cómo se corrige"));

// ---- La clase
const EN_MARCHA = { encender: "Espera turno", encendiendo: "Iniciando", espera: "En cola", corrigiendo: "Corrigiendo" }, orden = (que, d) => api(`repartos/${detalle.id}/${que}`, "POST", d);
const hacer = async (f, bien) => { const r = await intentar(f, bien); await cargar(); return r; };
function corregir(personas) {
  const l = detalle.personas.filter((x) => x.escritorio && (!personas || personas.includes(x.persona))), parados = l.filter((x) => ["apagado", "error"].includes(x.escritorio_estado)).length;
  const ya = (encender) => hacer(() => orden("corregir", { ...(personas ? { personas } : {}), encender }), "Corrigiendo.");
  if (!l.length) return avisar("Nadie tiene todavía su escritorio.", true);
  if (!parados) return ya(false);
  const d = dialogo(parados === l.length ? "Los escritorios están parados" : `Hay ${cuantos(parados, "escritorio parado", "escritorios parados")}`, h("p", {}, "Solo se puede corregir un escritorio en marcha. Pupitre puede iniciarlos por turnos y pararlos al acabar."), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"),
    parados < l.length && h("button", { class: "suave", onclick: () => { d.close(); ya(false); } }, "Corregir solo los que están en marcha"), h("button", { onclick: () => { d.close(); ya(true); } }, "Iniciarlos y corregir")));
}
const publicar = (l) => confirmar(l.length === 1 ? "Publicar la nota" : `Publicar ${l.length} notas`, "Verán su nota aprobada, tu comentario y qué criterios visibles cumplen. Reciben un aviso.", "Publicar", () => hacer(() => orden("publicar", { personas: l }), "Publicado."));

async function persona(q) {
  const x = await intentar(async () => { await losTipos(); return api(`repartos/${detalle.id}/personas/${q.persona}`); }); if (!x) return;
  const por = Object.fromEntries(x.resultados.map((c) => [c.id, c])), dudas = x.cuando ? x.dudas : 0, inicial = x.aprobada ? x.nota : x.cuando && !dudas ? x.propuesta : "";
  const nota = campo(["nota", "Nota, de 0 a 10", { type: "number", min: 0, max: 10, step: "any", value: inicial }]), com = campo(["comentario", "Comentario para " + x.nombre, { filas: 4 }]), t = com.querySelector("textarea"); t.value = x.comentario; t.required = false; t.maxLength = 2000;
  const cerrar = async (f, bien) => { d.close(); await hacer(f, bien); };
  const d = envio(`${x.nombre}: ${detalle.titulo}`, [
    x.datos && datosEn(x),
    h("p", { class: "tenue" }, x.cuando ? `Corregida: ${cuando(x.cuando)}. Propuesta: ${num(x.propuesta)} (${num(x.puntos)} de ${num(x.maximo)} puntos).` : "Sin corregir todavía."), x.aviso && h("p", { class: "nota" }, x.aviso), dudas > 0 && h("p", { class: "nota" }, `${cuantos(dudas, "criterio no se ha podido comprobar", "criterios no se han podido comprobar")}. Vuelve a corregir o pon tú la nota.`),
    x.cuando && h("ul", { class: "bloques" }, detalle.criterios.map((c) => { const r = por[c.id]; return h("li", {}, senal(r?.pasa), h("strong", {}, c.texto, c.oculto && h("span", { class: "tenue" }, " (oculto)")), h("span", { class: "tenue" }, puntos(c.puntos)),
      r && h("details", {}, h("summary", { class: "tenue" }, r.dice), r.salida ? [h("div", { class: "tenue" }, ojoSalida), h("pre", { class: "salida" }, r.salida)] : h("div", { class: "tenue" }, "No ha contestado nada más."), h("div", { class: "tenue" }, "Lo que se comprueba"), queHace((x.como?.criterios.find((y) => y.id === c.id) || c).comprobacion))); })),
    x.intentos > 0 && h("p", { class: "tenue" }, `Ha pulsado «Comprobar» ${cuantos(x.intentos, "vez", "veces")}.`),
    ...x.propuestas.map((s) => { const n = h("div", { class: "caja" }, h("strong", {}, `Propuesto por «${s.de}»`), s.motivo && h("p", { class: "tenue escrito" }, s.motivo), h("p", { class: "escrito" }, (s.datos.nota == null ? "" : `Nota ${num(s.datos.nota)}. `) + s.datos.comentario), h("div", { class: "fila" },
      h("button", { type: "button", class: "suave", onclick: () => { t.value = s.datos.comentario; if (s.datos.nota != null) nota.querySelector("input").value = s.datos.nota; } }, "Usarlo"), h("button", { type: "button", class: "suave", onclick: () => intentar(() => api(`propuestas/${s.id}/descartar`, "POST")).then(() => n.remove()) }, "Descartar"))); return n; }),
    nota, com, h("div", { class: "fila" }, x.escritorio && h("a", { class: "boton suave", href: "/consola?id=" + x.escritorio, target: "_blank", rel: "noopener" }, "Abrir su escritorio"), x.escritorio && h("button", { type: "button", class: "suave", onclick: () => { d.close(); corregir([x.persona]); } }, "Volver a corregir"),
      x.sin_publicar && h("button", { type: "button", class: "suave", onclick: () => { d.close(); publicar([x.persona]); } }, "Publicar la aprobada"), x.publicado && h("button", { type: "button", class: "suave", onclick: () => cerrar(() => orden("retirar", { personas: [x.persona] }), "Ya no ve su nota.") }, "Retirar la publicada")),
  ], "Aprobar esta nota", async () => { await orden("aprobar", { persona: x.persona, nota: +nota.querySelector("input").value, comentario: t.value, cuando: x.cuando }); avisar("Aprobada. No la verá hasta que la publiques."); cargar(); }, "ancho");
}

function verReparto() {
  const t = detalle, vuelve = h("a", { class: "boton suave", href: "#practicas" }, "Todas las prácticas");
  if (!t) return [cinta("Práctica", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (t.error) return [cinta("Práctica", ""), vacio(t.error, "", vuelve)];
  const marcha = t.personas.filter((x) => EN_MARCHA[x.estado]).length, listas = t.personas.filter((x) => x.sin_publicar).map((x) => x.persona);
  const opciones = () => pedir("Qué ve el alumnado", null, opcionesDe(t), "Guardar", async (d) => { await orden("opciones", { ...d, por_minuto: +d.por_minuto }); cargar(); });
  return [cinta(t.titulo, t.para ? `Repartida en «${t.para}»` : "Sus escritorios ya no existen"),
    h("div", { class: "util" }, vuelve, h("span", { class: "hueco" }), t.despliegue && (marcha ? h("button", { class: "suave", "data-k": "corr", onclick: () => hacer(() => orden("parar"), "No se corrige a nadie más.") }, `Parar (${marcha} en marcha)`) : boton("practicas", "Corregir a toda la clase", null, () => corregir(), { "data-k": "corr" })),
      listas.length > 0 && h("button", { class: "suave", onclick: () => publicar(listas) }, `Publicar las aprobadas (${listas.length})`), h("a", { class: "boton suave", href: `/api/repartos/${t.id}/notas.csv`, download: "" }, icono("bajar"), "Notas en CSV"),
      h("a", { class: "boton suave", href: `#practicas/${t.id}/atascados` }, icono("mano"), "Atascados en este paso"),
      h("a", { class: "boton suave", href: `#practicas/${t.id}/carrera` }, icono("mostrar"), "Carrera en directo"),
      menuDe("pr" + t.id, [["Qué ve el alumnado", opciones], t.despliegue && ["Ver los escritorios", () => { location.hash = "despliegues/" + t.despliegue; }], ["Cómo se corrige", guia],
        ["Eliminar la práctica repartida", () => confirmarBorrado(`Eliminar «${t.titulo}»`, "repartos/" + t.id, {}, ["Se borran sus resultados y sus notas, también las publicadas. Los escritorios se quedan.", "Los escritorios se quedan."], "Eliminar", async (r) => { await api(r, "DELETE"); avisar("Eliminada."); location.hash = "practicas"; }), true]])),
    ojoGuia(), t.atrasada && t.despliegue && h("div", { class: "nota franjas" }, h("span", { class: "hueco" }, "Has cambiado la práctica después de repartirla. Aquí sigue como estaba."), h("button", { class: "suave", onclick: () => confirmar("Actualizar la práctica repartida", "El alumnado verá el enunciado y los criterios nuevos. Se borra lo corregido y hay que volver a corregir; las notas publicadas siguen a la vista.", "Actualizar", () => hacer(() => orden("actualizar"), "Actualizada.")) }, "Actualizar")),
    h("details", { class: "caja mas", "data-k": "enun" }, h("summary", {}, "Enunciado y criterios"), t.enunciado && h("p", { class: "escrito" }, t.enunciado), h("ul", { class: "criterios" }, t.criterios.map((c, i) => h("li", {}, h("span", { class: "senal-pp" }, i + 1), h("span", { class: "hueco" }, c.texto, c.oculto && h("span", { class: "tenue" }, " (oculto)")), h("span", { class: "tenue" }, puntos(c.puntos)))))),
    h("div", { class: "tabla clase-pp" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "persona" }, "Persona"), t.criterios.map((c, i) => h("th", { class: "c", title: c.texto, "aria-label": c.texto }, i + 1)), ["Propuesta", "Aprobada", "Situación", ""].map((x) => h("th", {}, x)))),
      h("tbody", {}, t.personas.map((x) => h("tr", {}, h("td", { class: "persona" }, h("strong", {}, x.nombre), h("div", { class: "tenue" }, x.grupo), x.datos && h("div", { class: "tenue datos-pp" }, verDatos(x.datos))), t.criterios.map((c) => h("td", { class: "c" }, x.cuando ? senal(x.pasa[c.id]) : h("span", { class: "tenue" }, "–"))), h("td", { class: "num" }, num(x.propuesta), x.dudas > 0 && h("div", { class: "tenue" }, cuantos(x.dudas, "duda", "dudas"))), h("td", { class: "num" }, h("strong", {}, x.aprobada ? num(x.nota) : "–")),
        h("td", {}, h("span", { class: "chapa " + (EN_MARCHA[x.estado] ? "paso" : x.estado === "error" ? "error" : x.publicada && x.aprobada && !x.sin_publicar ? "listo" : "") }, EN_MARCHA[x.estado] || (x.estado === "error" ? "No se ha podido" : x.estado === "apagado" ? "Parado" : x.sin_publicar ? "Sin publicar" : x.publicada && x.aprobada ? "Publicada" : x.cuando ? "Por revisar" : x.escritorio ? "Sin corregir" : "Sin escritorio")),
          x.aviso && h("div", { class: "tenue" }, x.aviso), x.publicada && (!x.aprobada || x.sin_publicar) && h("div", { class: "tenue" }, "Sigue viendo la nota anterior"), x.propuestas > 0 && h("div", { class: "tenue" }, "Con comentario propuesto")), h("td", { class: "fin" }, h("button", { class: "suave corta", "data-k": "p" + x.persona, "aria-label": "Revisar a " + x.nombre, onclick: () => persona(x) }, "Revisar"))))))),
  ];
}

const enlista = (...a) => { const t = cuadro(...a); t.classList.add("lista-pp"); return t; };
function verDocente() {
  if (enAtascados()) return verAtascados(atascados, idActual());
  if (enCarrera()) return verCarrera(carrera, idActual());
  if (idActual()) return verReparto();
  const cabeza = cinta("Prácticas", "Se comprueban solas dentro de cada escritorio"), crear = boton("mas", "Nueva práctica", null, () => editar());
  if (!lista) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  const { repartos: r } = lista, porAprobar = new Set(suyos.filter((x) => !x.aprobado).map((x) => x.id));
  // Lo que está sin aprobar se ve arriba, no entre las que ya se pueden repartir.
  const l = lista.practicas.filter((x) => !porAprobar.has(x.id)), delAsistente = borradores(suyos, { editar, recargar: cargar });
  const suyas = mias?.length > 0 && [h("h2", { class: "titulo-pp" }, "Para ti"), h("div", { class: "rejilla practicas" }, mias.map((x) => practicaAlumno(x, comprobar)))];
  if (!l.length && !r.length) return [cabeza, delAsistente, suyas, h("div", { class: "caja vacio" }, h("h2", {}, "Corrige a toda la clase de una vez"), h("p", { class: "tenue" }, "Escribe el enunciado y di qué hay que comprobar. Pupitre lo mira en cada escritorio y te propone una nota."), h("div", { class: "fila centro" }, crear, h("button", { class: "suave", onclick: () => editar(null, EJEMPLO) }, "Empezar con un ejemplo"), h("button", { class: "suave", onclick: importar }, "Importar")))];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "tenue" }, cuantos(l.length, "práctica", "prácticas")), h("span", { class: "hueco" }), h("button", { class: "suave", onclick: guia }, "Cómo se corrige"), boton("subir", "Importar", "suave", importar), crear), delAsistente, suyas,
    r.length > 0 && [h("h2", { class: "titulo-pp" }, "Repartidas"), enlista(["Práctica", "Corregidas", "Notas aprobadas", "Publicadas", ""], r.map((x) => [
      h("div", {}, h("a", { href: "#practicas/" + x.id }, h("strong", {}, x.titulo)), h("div", { class: "tenue" }, `${x.para || "Sin escritorios"} · ${cuando(x.creado)}`)), x.en_marcha ? h("span", { class: "chapa paso" }, "Corrigiendo") : `${x.corregidas} de ${x.personas}`,
      `${x.aprobadas} de ${x.personas}`, `${x.publicadas} de ${x.personas}`, h("td", { class: "fin" }, h("a", { class: "boton suave", href: "#practicas/" + x.id }, "Abrir"))]))],
    l.length > 0 && [h("h2", { class: "titulo-pp" }, "Mis prácticas"), enlista(["Práctica", "Criterios", "Plantilla", ""], l.map((x) => [
      h("div", {}, h("button", { class: "enlace", onclick: () => editar(x.id) }, x.titulo), h("div", { class: "tenue" }, x.autor === yo.id ? "Cambiada: " + cuando(x.cambiado) : `De ${x.autor_nombre || "nadie"}`),
        !!x.revisar && h("button", { class: "enlace apura", onclick: () => revisar(x.id) }, "Revisar sus órdenes"), x.propuestas > 0 && h("button", { class: "enlace apura", onclick: () => propuestas(x.id) }, cuantos(x.propuestas, "propuesta por ver", "propuestas por ver"))),
      h("div", {}, x.n, h("div", { class: "tenue" }, puntos(x.maximo)), x.huecos && h("div", { class: "tenue" }, "Datos distintos")), x.plantilla_nombre || h("span", { class: "tenue" }, "Sin elegir"),
      h("td", { class: "fin" }, h("div", { class: "fila" }, h("button", { class: "suave", disabled: !x.n, onclick: () => probar(x.id) }, "Probar"), h("button", { disabled: !x.n, onclick: () => x.revisar ? revisar(x.id) : repartir(x) }, "Repartir"), menuDe("x" + x.id, [["Editar", () => editar(x.id)],
        ["Duplicar", () => hacer(() => api(`practicas/${x.id}/duplicar`, "POST"), "Duplicada.")], ["Exportar para compartir", () => h("a", { href: `/api/practicas/${x.id}/exportar`, download: "" }).click()],
        ["Eliminar", () => confirmarBorrado(`Eliminar «${x.titulo}»`, "practicas/" + x.id, {}, ["Lo que ya está repartido se queda, con sus notas."], "Eliminar", async (r) => { await api(r, "DELETE"); avisar("Eliminada."); await cargar(); }), true]])))]))]];
}

// ---- Alumnado
const comprobar = async (x) => { x.comprobando = true; pintar(true); await intentar(() => api(`repartos/${x.id}/comprobar`, "POST")); cargar(); };
function verAlumnado() {
  const cabeza = cinta("Prácticas", "Lo que tienes que hacer y cómo vas");
  if (!mias) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  return [cabeza, mias.length ? h("div", { class: "rejilla practicas" }, mias.map((x) => practicaAlumno(x, comprobar))) : vacio("No tienes prácticas", "Cuando tu docente reparta una, saldrá aquí y al lado de tu escritorio.")];
}
ganchos.vistas.push({ id: "practicas", titulo: "Prácticas", ver: () => alMenos("docente") ? verDocente() : verAlumnado(), icono: "practicas", rol: "alumno", seccion: "", orden: 6 });
