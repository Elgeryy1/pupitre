// La ayuda: índice, páginas, buscador y el botón «?» de cada pantalla. Los textos están en ayuda/<idioma>/.
import { icono } from "../dibujos.js";
import { ROL, ROLES, alMenos, alTitulo, api, avisar, boton, cinta, datos, ganchos, h, pintar, yo } from "../nucleo.js";
import { buscar } from "./manual-busca.js";
import { bienvenida, pendientes, primeraClase } from "./manual-primera.js";

let paginas = null, pidiendo = false, consulta = "", enfocar = false;
const idioma = () => encodeURIComponent(document.documentElement.lang || "es");
export const traer = async () => paginas ||= (await api("manual?idioma=" + idioma())).paginas;
const aqui = () => location.hash.slice(1).split("/"), vistaDe = (id) => ganchos.vistas.find((v) => v.id === (id === "inicio" ? "" : id));
// Hay secciones que este centro no usa y se quitan del menú: lo que mande a ellas, tampoco sale.
const hay = (frase) => frase.every((x) => !x.seccion || vistaDe(x.seccion));
// Lo de cada cual delante: su tipo de cuenta y después los que pueden menos.
const de = (p) => p.tambien.includes(yo.rol) ? yo.rol : p.para;
const mias = () => paginas.filter((p) => p.pasos.every(hay)).sort((a, b) => ROLES.indexOf(de(b)) - ROLES.indexOf(de(a)) || a.orden - b.orden);
export const paginaDe = (pantalla) => mias().find((p) => p.pantallas.includes(pantalla || "inicio"));

// En la consola no hay secciones a las que ir: «suelta» deja solo los nombres.
function lineas(l, suelta) {
  return l.map((x) => {
    if (typeof x === "string") return x;
    if (x.boton) return h("b", { class: "nombrado" }, x.dibujo && icono(x.dibujo), x.boton);
    if (x.orden) return h("code", {}, x.orden);
    if (x.pagina) { const p = paginas?.find((y) => y.id === x.pagina); return !p ? "" : suelta ? `«${p.titulo}»` : h("a", { href: "#ayuda/" + p.id }, p.titulo); }
    const v = vistaDe(x.seccion), t = v?.titulo || x.seccion;
    return !suelta && v && alMenos(v.rol) ? h("a", { href: "#" + v.id }, t) : h("b", {}, t);
  });
}
export const fallos = (l, suelta) => h("dl", { class: "fallos" }, l.filter((x) => suelta || hay(x.haz)).map((x) => h("div", {}, h("dt", {}, lineas(x.que, suelta)), h("dd", {}, lineas(x.haz, suelta)))));
export const contenido = (p, suelta) => [h("p", { class: "consigue" }, lineas(p.consigue, suelta)), h("h3", {}, "Pasos"), h("ol", { class: "pasos" }, p.pasos.map((x) => h("li", {}, h("span", {}, lineas(x, suelta))))), h("h3", {}, "Si algo falla"), fallos(p.falla, suelta)];

const lista = (l) => h("ul", { class: "indice" }, l.map((p) => h("li", {}, h("a", { href: "#ayuda/" + p.id }, h("strong", {}, p.titulo), h("span", {}, p.consigue.map((x) => typeof x === "string" ? x : x.boton || x.orden || vistaDe(x.seccion)?.titulo || "").join(""))))));
function verIndice() {
  // Al buscar solo cambia lo de abajo: el aviso de cuántas hay es siempre el mismo nodo y los lectores de pantalla lo leen.
  const cuenta = h("span", { class: "tenue", role: "status" }), abajo = h("div");
  const campo = h("input", { type: "search", "aria-label": "Buscar en la ayuda", placeholder: "¿Qué te pasa? Por ejemplo, no se oye", "data-k": "busca", value: consulta, oninput: (ev) => { consulta = ev.target.value; pon(); } });
  function pon() {
    const l = consulta.trim() ? buscar(mias(), consulta) : null, grupos = [...ROLES].reverse().map((r) => [r, mias().filter((p) => de(p) === r)]).filter(([, x]) => x.length);
    const n = !l ? "" : l.length === 1 ? "1 página" : `${l.length} páginas`;
    if (cuenta.textContent !== n) cuenta.textContent = n;
    abajo.replaceChildren(...[alMenos("docente") && !l && h("div", { class: "fila atajos" }, boton("clase", "Preparar mi primera clase", "suave", primeraClase)),
      ...(l ? [l.length ? lista(l) : h("div", { class: "caja vacio" }, h("h2", {}, "No hay ninguna página sobre eso"), h("p", { class: "tenue" }, yo.rol === "alumno" ? "Prueba con otras palabras o pregunta a tu docente." : "Prueba con otras palabras, más cortas."), h("button", { class: "suave", onclick: () => { consulta = campo.value = ""; pon(); alTitulo(); } }, "Ver toda la ayuda"))]
        : [yo.rol === "admin" && pendientes(), ...grupos.map(([r, x], i) => h("section", { class: "grupo-ayuda" }, grupos.length > 1 && h("h2", {}, i === 0 ? "Para ti" : r === "alumno" ? "Lo que ve el alumnado" : ROL[r]), lista(x)))])].filter(Boolean));
  }
  pon();
  return [h("div", { class: "util" }, h("div", { class: "busca ancha" }, icono("buscar"), campo), cuenta), abajo];
}
function verPagina(p) {
  const donde = p.pantallas.map(vistaDe).filter((v) => v && alMenos(v.rol)), otras = mias().filter((x) => x !== p && x.pantallas.some((y) => p.pantallas.includes(y))).slice(0, 4);
  return h("article", { class: "caja ayuda-pag", "aria-labelledby": "ayuda-titulo" }, h("div", { class: "titular" }, h("div", {}, h("h2", { id: "ayuda-titulo", tabindex: "-1", "data-k": "ayuda-titulo" }, p.titulo)), h("span", { class: "fila no-imprime" }, boton("imprime", "Imprimir", "suave", () => window.print()))),
    contenido(p), h("div", { class: "no-imprime" }, p.id === "primera-clase" && h("p", {}, boton("clase", "Preparar mi primera clase", null, primeraClase)),
      otras.length > 0 && [h("h3", {}, "También te puede servir"), h("ul", {}, otras.map((x) => h("li", {}, h("a", { href: "#ayuda/" + x.id }, x.titulo))))],
      h("p", { class: "fila" }, h("a", { class: "boton suave", href: "#ayuda" }, "Toda la ayuda"), donde.length > 0 && h("a", { class: "boton suave", href: "#" + donde[0].id }, `Ir a ${donde[0].titulo}`))));
}
function abierta() {
  const [, id, pantalla] = aqui();
  return id === "de" ? paginaDe(pantalla) : paginas.find((x) => x.id === id);
}
function ver() {
  const cabeza = cinta("Ayuda", "Paso a paso y sin saber nada antes");
  if (!paginas) {
    if (!pidiendo) { pidiendo = true; traer().catch((e) => avisar(e.message, true)).finally(() => { pidiendo = false; if (paginas) pintar(true); }); }
    return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  }
  const p = abierta();
  // Quien usa un lector de pantalla o el teclado empieza por el título de la página, no por el menú.
  if (enfocar) {
    enfocar = false;
    setTimeout(() => {
      const t = document.getElementById("ayuda-titulo");
      if (!t) { if (document.activeElement === document.body) alTitulo(); return; }     // en el índice no se le quita el foco a nadie
      t.focus({ preventScroll: true });
      if (t.getBoundingClientRect().bottom > innerHeight) t.scrollIntoView();           // con mucho zoom, el título queda por debajo del menú
    });
  }
  return [cabeza, p ? verPagina(p) : verIndice()];
}
ganchos.vistas.push({ id: "ayuda", titulo: "Ayuda", icono: "ayuda", rol: "alumno", seccion: "", orden: 90, ver, pestana: () => { const p = paginas && abierta(); return p ? p.titulo + " · " : ""; }, al_entrar: () => { enfocar = true; } });
ganchos.titulo.push(() => {
  const [id] = aqui(), v = vistaDe(id);
  return id === "ayuda" ? [] : [h("a", { class: "boton suave interroga", href: "#ayuda/de/" + (v?.id || "inicio"), "aria-label": "Ayuda de esta pantalla", title: "Ayuda de esta pantalla", "data-k": "interroga" }, icono("ayuda"))];
});
ganchos.encima.push(() => aqui()[0] && vistaDe(aqui()[0]) ? [] : datos.bienvenida ? bienvenida() : []);

// En la puerta, sin cuenta: lo justo para poder entrar.
ganchos.entrada.push(async () => {
  const { falla } = await api("manual/entrada?idioma=" + idioma());
  return falla.length > 0 && h("details", { class: "no-entro" }, h("summary", {}, "¿No puedes entrar?"), fallos(falla, true));
});
