// Datos distintos para cada persona: los huecos del editor de prácticas y lo que ve quien corrige.
import { api, campo, h } from "../nucleo.js";

let catalogo;
/** Los tipos de hueco, o nada si el portal no sabe de huecos. */
export const catalogoHuecos = async () => catalogo ||= await api("practicas/huecos").catch(() => null);

export const verDatos = (d) => Object.entries(d || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
/** El primer nombre entre llaves que hay en los textos. */
export const avisosDe = (textos) => textos.map((t) => /\{\{([a-z][a-z0-9_]*)\}\}/.exec(t || "")?.[1]).find(Boolean);
export const leerCampo = (f, i) => f.clase === "si" ? i.checked : f.clase !== "entero" || i.value.includes("{{") ? i.value : i.value === "" ? null : +i.value;

const ultimo = new WeakMap();
/** Recuerda en qué campo de texto se estaba, para insertar ahí. */
export function insertar(...zonas) {
  for (const z of zonas) z.addEventListener("focusin", (ev) => {
    if (!ev.target.matches("textarea,input:not([type=checkbox])") || ev.target.closest(".huecos-pp") || ["puntos", "tiempo", "titulo"].includes(ev.target.name)) return;
    ultimo.set(ev.target.closest(".criterio") || z, ev.target);
  });
}
function poner(i, texto) {
  // Un campo de número solo admite el hueco entero: pasa a ser de texto.
  if (i.type === "number") { i.type = "text"; i.value = ""; }
  else if (i.dataset.numero && /^\{\{[^}]*\}\}$/.test(i.value)) i.value = "";
  if (i.type === "text" && ["puerto", "codigo"].includes(i.name)) i.dataset.numero = "1";
  const a = i.selectionStart ?? i.value.length, b = i.selectionEnd ?? a;
  i.setRangeText(texto, a, b, "end"); i.focus(); i.dispatchEvent(new Event("input", { bubbles: true }));
}

const POR_DEFECTO = { numero: { desde: 1, hasta: 100 }, puerto: { desde: 8100, hasta: 8999 }, palabra: { lista: "arboles" }, direccion: { red: "192.168" }, codigo: { largo: 6 }, usuario: {} };
const NOMBRE = { numero: "numero", puerto: "puerto", palabra: "carpeta", usuario: "usuario", direccion: "ip", codigo: "codigo" };

export function editorHuecos(catalogo, tenia) {
  const filas = [], barras = new Set(), lista = h("div", {}); let n = 0;
  const nombres = () => filas.map((f) => f.nombre()).filter(Boolean);
  const pintar = () => {
    for (const b of barras) {
      const l = nombres(); b.nodo.hidden = !l.length;
      b.nodo.replaceChildren(h("span", { class: "tenue" }, "Insertar:"), ...l.map((x) => h("button", { type: "button", class: "suave", "aria-label": "Insertar el hueco " + x, onclick: () => poner(ultimo.get(b.nodo.closest(".criterio") || b.nodo.parentElement) || b.defecto(), `{{${x}}}`) }, `{{${x}}}`)));
    }
    mas.hidden = filas.length >= catalogo.maximo;
  };
  const otro = (d) => {
    const i = ++n, params = h("div", { class: "hueco-pp" });
    const uno = (nombre, etiqueta, p) => { const c = campo([nombre, etiqueta, { required: false, ...p }]), x = c.querySelector("input,select,textarea"), l = c.querySelector("label"); x.id += "-h" + i; l.htmlFor = x.id; return c; };
    const nombre = uno("hn", "Nombre del hueco", { value: d.nombre, maxlength: 20, autocapitalize: "none", spellcheck: "false" });
    const tipo = uno("ht", "Qué le toca", { opciones: catalogo.tipos, value: d.tipo });
    const valor = (nombre) => params.querySelector(`[name="${nombre}"]`)?.value;
    const poner = (v) => {
      const t = tipo.querySelector("select").value, extra = [];
      if (t === "numero" || t === "puerto") extra.push(uno("hd", "Desde", { type: "number", value: v.desde }), uno("hh", "Hasta", { type: "number", value: v.hasta }));
      if (t === "palabra") {
        const de = uno("hl", "Lista", { opciones: [...catalogo.listas.map(([k, t, c]) => [k, `${t} (${c})`]), ["propia", "La mía"]], value: v.lista });
        const p = uno("hp", "Mis palabras", { filas: 2, placeholder: "Separadas por espacios o comas" }), x = p.querySelector("textarea");
        x.value = (v.palabras || []).join(" "); x.required = false; p.hidden = v.lista !== "propia"; de.querySelector("select").addEventListener("change", (ev) => { p.hidden = ev.target.value !== "propia"; });
        extra.push(de, p);
      }
      if (t === "direccion") extra.push(uno("hr", "Red", { opciones: [["192.168", "192.168.x.x"], ["10", "10.x.x.x"], ["172.16", "172.16.x.x"]], value: v.red }));
      if (t === "codigo") extra.push(uno("hc", "Letras y cifras", { type: "number", min: 4, max: 10, value: v.largo }));
      params.replaceChildren(nombre, tipo, ...extra, quitar);
    };
    const quitar = h("button", { type: "button", class: "suave", onclick: () => { filas.splice(filas.indexOf(fila), 1); params.remove(); pintar(); mas.focus(); } }, "Quitar hueco");
    const fila = {
      nombre: () => nombre.querySelector("input").value.trim(),
      leer: () => {
        const t = tipo.querySelector("select").value, r = { nombre: fila.nombre(), tipo: t };
        if (t === "numero" || t === "puerto") { r.desde = +valor("hd"); r.hasta = +valor("hh"); }
        if (t === "palabra") { r.lista = valor("hl"); if (r.lista === "propia") r.palabras = valor("hp").split(/[\s,;]+/).filter(Boolean); }
        if (t === "direccion") r.red = valor("hr");
        if (t === "codigo") r.largo = +valor("hc");
        return r;
      },
    };
    tipo.querySelector("select").addEventListener("change", (ev) => poner(POR_DEFECTO[ev.target.value]));
    nombre.querySelector("input").addEventListener("input", pintar);
    filas.push(fila); lista.append(params); poner(d); pintar();
    return nombre.querySelector("input");
  };
  const mas = h("button", { type: "button", class: "suave", onclick: () => {
    let x = NOMBRE.puerto, k = 1; while (nombres().includes(x)) x = NOMBRE.puerto + ++k;
    otro({ nombre: x, tipo: "puerto", ...POR_DEFECTO.puerto }).select();
  } }, "Añadir hueco");
  tenia.forEach(otro);
  const nodo = h("details", { class: "caja huecos-pp", open: tenia.length > 0 }, h("summary", {}, "Datos distintos para cada persona"),
    h("p", { class: "tenue" }, "Cada alumno recibe los suyos, así no sirve copiar. Ponle nombre a cada dato e insértalo en el enunciado o en los criterios."), lista, mas);
  pintar();
  return {
    nodo, leer: () => filas.map((f) => f.leer()),
    barra: (defecto) => { const b = { nodo: h("div", { class: "barra-pp" }), defecto }; barras.add(b); pintar(); return b.nodo; },
  };
}

/** Lo que ve quien corrige a una persona: sus datos, la práctica como la ve y las coincidencias. */
export function datosEn(x) {
  return h("div", {}, h("p", { class: "datos-pp" }, h("strong", {}, "Sus datos: "), verDatos(x.datos)),
    x.coincidencias.map((c) => h("p", { class: "nota" }, `En el criterio ${c.criterio} sale un dato de ${c.de}. Es una pista, no una prueba: míralo.`)),
    h("details", { class: "mas" }, h("summary", {}, "Como la ve " + x.nombre), x.como.enunciado && h("p", { class: "escrito" }, x.como.enunciado),
      h("ul", { class: "criterios" }, x.como.criterios.map((c, i) => h("li", {}, h("span", { class: "senal-pp" }, i + 1), h("span", { class: "hueco" }, c.texto, c.oculto && h("span", { class: "tenue" }, " (oculto)"), c.pista && h("span", { class: "pista" }, "Pista: " + c.pista)))))));
}
