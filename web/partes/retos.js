import { alMenos, api, avisar, boton, campo, cinta, confirmar, cuadro, cuando, datos, dialogo, formulario, ganchos, h, intentar, menuDe, pedir, pintar, vacio, yo } from "../nucleo.js";

const TIPOS = { defensa: "Defensa", analisis: "Análisis", redes: "Redes", sistemas: "Sistemas", otro: "Otro" };
let ajustes = null, mios = null, lista = null, partidas = null, detalle = null, error = "", espera;
const ruta = () => location.hash.slice(1).split("/"), aqui = () => ruta()[0] === "retos", idActual = () => aqui() ? ruta()[1] : null;
const cuantos = (n, uno, muchos) => `${n} ${n === 1 ? uno : muchos}`;

async function cargar() {
  clearTimeout(espera);
  if (!yo) return;
  const antes = JSON.stringify([ajustes, mios, lista, partidas, detalle, error]), id = idActual();
  try {
    ajustes = await api("retos/ajustes");
    if (aqui()) {
      if (!alMenos("docente")) mios = await api("retos/mios");
      else if (id) detalle = await api("retos/partidas/" + encodeURIComponent(id));
      else [partidas, lista] = [await api("retos/partidas"), ajustes.activo ? await api("retos") : []];
    }
    error = "";
  } catch (e) { error = e.message; }
  if (JSON.stringify([ajustes, mios, lista, partidas, detalle, error]) !== antes) pintar(true);
  if (aqui() && (mios?.retos?.some((x) => x.abierto && !x.resuelto) || detalle?.abierta)) espera = setTimeout(cargar, 5000);
}
ganchos.datos.push(cargar);
addEventListener("hashchange", () => { detalle = null; cargar(); });
const hacer = async (f, bien) => { const r = await intentar(f, bien); await cargar(); return r; };
const orden = (id, que, d) => api(`retos/partidas/${id}/${que}`, "POST", d);

// ---- Alumnado
const clase = (c) => !c ? null : h("p", { class: "tenue" }, c.hechos !== undefined ? `En clase lo han resuelto ${c.hechos} de ${c.de}.` : c.al_menos ? `En clase ya lo han resuelto ${c.al_menos} o más de ${c.de}.` : `En clase aún lo han resuelto menos de ${c.menos_de} de ${c.de}.`);

// Lo escrito y la última respuesta se guardan aparte: la página se rehace cuando cambia algo.
const escrito = {}, respuesta = {};
function entrega(x) {
  const estado = h("p", { class: "nota", role: "status", hidden: !respuesta[x.id] }, respuesta[x.id] || "");
  const f = formulario([["codigo", "Código que has encontrado", { autocomplete: "off", spellcheck: "false", maxlength: 40, placeholder: "PUPITRE-XXXX-XXXX-XXXX-XXXX", value: escrito[x.id] || "", "data-k": "cod" + x.id }]], "Enviar código", async (v) => {
    const r = await orden(x.id, "entregar", v);
    respuesta[x.id] = r.acertado ? "" : `Ese no es tu código. Te ${r.quedan === 1 ? "queda" : "quedan"} ${cuantos(r.quedan, "intento", "intentos")} en estos diez minutos.`;
    estado.textContent = respuesta[x.id]; estado.hidden = r.acertado;
    if (r.acertado) { delete escrito[x.id]; avisar("¡Resuelto!"); }
    await cargar();
  });
  f.addEventListener("input", (ev) => { escrito[x.id] = ev.target.value; });
  return h("div", {}, f, estado);
}

function tarjeta(x) {
  const e = x.escritorio;
  return h("article", { class: "caja reto" },
    h("div", { class: "entre" }, h("h2", {}, x.titulo), h("span", { class: "chapa" + (x.resuelto ? " listo" : x.abierto ? " paso" : "") }, x.resuelto ? `Resuelto: ${x.obtenidos} puntos` : x.abierto ? "Abierto" : "Cerrado")),
    h("p", { class: "tenue" }, `${TIPOS[x.tipo] || x.tipo} · ${x.puntos} puntos · en tu escritorio «${e.nombre || "eliminado"}»`),
    !x.normas && x.abierto ? [h("h3", {}, "Antes de empezar"), h("p", { class: "nota" }, x.texto_normas), h("div", { class: "fila" }, h("button", { onclick: () => hacer(() => orden(x.id, "normas")) }, "Acepto las normas"))] : [
      x.enunciado && h("p", { class: "escrito" }, x.enunciado),
      x.abierto && !x.resuelto && x.aviso && h("p", { class: "nota" }, x.aviso),
      x.abierto && !x.resuelto && !x.preparado && !x.aviso && h("p", { class: "tenue" }, e.estado === "listo" ? "Preparando tu escritorio…" : "Inicia tu escritorio en «Escritorios» para que se prepare."),
      x.pistas.length > 0 && h("ol", { class: "pistas-reto" }, x.pistas.map((p, i) => h("li", {}, p.texto ? h("span", {}, p.texto) : h("span", { class: "tenue" }, `Pista ${i + 1}: cuesta ${p.coste} puntos.`)))),
      x.abierto && !x.resuelto && [entrega(x), h("div", { class: "fila" },
        x.pistas.some((p) => !p.texto) && h("button", { class: "suave", onclick: () => { const p = x.pistas.find((q) => !q.texto); confirmar("Ver una pista", `Te costará ${p.coste} puntos.`, "Ver la pista", () => hacer(() => orden(x.id, "pista"))); } }, "Pedir una pista"),
        h("button", { class: "suave", onclick: () => hacer(() => orden(x.id, "colocar"), "Se volverá a dejar el código en tu escritorio.") }, "Preparar de nuevo"))],
    ],
    clase(x.clase),
    x.marcador && x.normas && h("section", {}, h("h3", {}, "Marcador"),
      x.tabla?.length ? cuadro(["Apodo", "Puntos"], x.tabla.map((f) => [f.tuyo ? h("strong", {}, f.apodo + " (tú)") : f.apodo, String(f.puntos)])) : h("p", { class: "tenue" }, "Todavía no hay apodos."),
      x.abierto && h("button", { class: "enlace", onclick: () => pedir("Tu apodo", "Solo sales en el marcador si eliges uno. No pongas tu nombre ni el de nadie.", [["apodo", "Apodo", { maxlength: 20, value: x.apodo || "", required: false }]], "Guardar", async (v) => { await orden(x.id, "apodo", v); await cargar(); }) }, x.apodo ? "Cambiar mi apodo" : "Salir en el marcador")));
}

function verAlumnado() {
  const cabeza = cinta("Retos", "Seguridad en tus propias máquinas, sin salir del aula");
  if (error) return [cabeza, h("p", { class: "nota mal" }, error)];
  if (!mios) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  if (mios.examen) return [cabeza, vacio("Ahora tienes un examen", "Los retos vuelven cuando termine.")];
  return [cabeza, mios.retos.length ? h("div", { class: "rejilla retos" }, mios.retos.map(tarjeta)) : vacio("No tienes retos", "Cuando tu docente abra uno, saldrá aquí.")];
}

// ---- Docencia
function activar(si) {
  if (!si) return confirmar("Desactivar los retos", "No se podrán crear ni abrir hasta que se activen de nuevo.", "Desactivar", () => hacer(() => api("retos/ajustes/activar", "POST", { activo: false }), "Desactivados."));
  pedir("Activar los retos", ajustes.permiso, [["permiso", "Tengo permiso del centro", { type: "checkbox" }]], "Activar", async (v) => { await api("retos/ajustes/activar", "POST", { activo: true, permiso: v.permiso }); await cargar(); });
}

async function editar(id) {
  const x = id ? await intentar(() => api("retos/" + id)) : { puntos: 100, tipo: "defensa", pistas: [] };
  if (!x) return;
  const plantillas = [["", "Sin indicar"], ...(datos.plantillas || []).filter((p) => p.estado === "lista").map((p) => [p.id, p.nombre])];
  const pistas = [0, 1, 2].flatMap((i) => [["pista" + i, `Pista ${i + 1}`, { maxlength: 300, value: x.pistas[i]?.texto || "", required: false }], ["coste" + i, "Puntos que cuesta", { type: "number", min: 0, max: 1000, value: x.pistas[i]?.coste ?? 10 }]]);
  const largo = (nombre, etiqueta, filas, ayuda) => { const d = campo([nombre, etiqueta, { filas, ayuda }]), t = d.querySelector("textarea"); t.value = x[nombre] || ""; t.required = nombre === "enunciado"; return d; };
  const error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); error.hidden = true;
    const v = Object.fromEntries(new FormData(f));
    const cuerpo = { titulo: v.titulo, enunciado: v.enunciado, tipo: v.tipo, puntos: +v.puntos, plantilla: v.plantilla, preparar: v.preparar, solucion: v.solucion, pistas: [0, 1, 2].filter((i) => v["pista" + i]?.trim()).map((i) => ({ texto: v["pista" + i], coste: +v["coste" + i] })) };
    try { await api(id ? "retos/" + id : "retos", "POST", cuerpo); d.close(); await cargar(); } catch (e) { error.textContent = e.message; error.hidden = false; }
  } },
  campo(["titulo", "Título", { maxlength: 60, value: x.titulo || "" }]),
  largo("enunciado", "Enunciado", 6),
  h("div", { class: "dos" }, campo(["tipo", "Tipo", { opciones: Object.entries(TIPOS), value: x.tipo }]), campo(["puntos", "Puntos", { type: "number", min: 1, max: 1000, value: x.puntos }])),
  campo(["plantilla", "Plantilla para la que está pensado", { opciones: plantillas, value: x.plantilla || "" }]),
  [0, 2, 4].map((i) => h("div", { class: "dos" }, campo(pistas[i]), campo(pistas[i + 1]))),
  largo("preparar", "Guion que prepara la máquina (Linux)", 6, "Se ejecuta como administrador en cada escritorio y recibe el código de esa persona en $1. Vacío: lo guarda en /root/codigo.txt."),
  largo("solucion", "Solución (solo la ve el profesorado)", 3),
  error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { type: "submit" }, "Guardar")));
  const d = dialogo(id ? "Cambiar el reto" : "Nuevo reto", f);
}

function abrir(x) {
  const mias = (datos.despliegues || []).filter((d) => !d.borrando);
  if (!mias.length) return avisar("Crea antes un despliegue con un escritorio por persona, en red aislada.", true);
  pedir(`Abrir «${x.titulo}»`, "Todas las máquinas del despliegue tienen que estar apagadas y sin internet. Mientras el reto esté abierto no se podrá cambiar su red. El código se deja en el primer escritorio de cada persona.",
    [["despliegue", "Despliegue", { opciones: mias.map((d) => [d.id, d.nombre]) }], ["marcador", "Marcador con apodos, solo de quien quiera salir", { type: "checkbox" }]], "Abrir el reto",
    async (v) => { const r = await api(`retos/${x.id}/abrir`, "POST", v); location.hash = "retos/" + r.id; });
}

function verPartida() {
  const x = detalle, atras = h("a", { class: "boton suave", href: "#retos" }, "Volver");
  const cabeza = cinta("Reto", "Cómo va la clase");
  if (error) return [cabeza, atras, h("p", { class: "nota mal" }, error)];
  if (!x || x.id !== idActual()) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  return [cinta(x.titulo, x.abierta ? "Abierto desde " + cuando(x.creado) : "Cerrado el " + cuando(x.cerrado)),
    h("div", { class: "util" }, atras, h("span", { class: "hueco" }),
      x.abierta ? [h("button", { class: "suave", onclick: () => hacer(() => orden(x.id, "marcador", { marcador: !x.marcador })) }, x.marcador ? "Quitar el marcador" : "Poner marcador con apodos"),
        h("button", { class: "fuerte", onclick: () => confirmar("Parar el reto", "Se cierra y se apagan de golpe todas sus máquinas.", "Parar y apagar", () => hacer(() => orden(x.id, "parar"), "Reto parado.")) }, "Parar el reto")]
        : h("button", { class: "suave", onclick: () => confirmar("Eliminar los resultados", "No se pueden recuperar.", "Eliminar", async () => { await intentar(() => api("retos/partidas/" + x.id, "DELETE")); location.hash = "retos"; }) }, "Eliminar resultados")),
    cuadro(["Persona", "Normas", "Escritorio", "Pistas", "Intentos", "Resuelto", "Puntos"], x.personas.map((p) => [
      h("div", {}, h("strong", {}, p.nombre), h("div", { class: "tenue" }, [p.grupo, p.apodo && "apodo: " + p.apodo].filter(Boolean).join(" · ")),
        p.apodo && h("button", { class: "enlace", onclick: () => hacer(() => orden(x.id, "marcador", { quitar: p.persona })) }, "Borrar apodo"),
        p.ajenos.map((a) => h("div", { class: "apunte-reto" }, `Envió el código de ${a.de || "una cuenta eliminada"}, ${cuando(a.cuando)}`))),
      p.normas ? cuando(p.normas) : "Sin aceptar",
      h("div", {}, p.escritorio || "Eliminado", h("div", { class: "tenue" }, p.preparado ? "Preparado" : p.aviso || "Sin preparar")),
      String(p.pistas), String(p.intentos), p.acertado ? cuando(p.acertado) : "No", String(p.puntos)])),
    h("p", { class: "nota guia" }, "Que alguien envíe el código de otra persona es un dato, no una prueba de nada: pregunta antes de concluir. El alumnado administra su escritorio, así que el reto es para aprender, no para examinar."),
    h("details", { class: "caja", "data-k": "sol-reto" }, h("summary", {}, "Enunciado y solución"), h("p", { class: "escrito" }, x.enunciado), h("p", { class: "escrito tenue" }, x.solucion || "Sin solución escrita."))];
}

function verDocente() {
  if (idActual()) return verPartida();
  const cabeza = cinta("Retos", "Seguridad en máquinas preparadas a propósito y con la red cerrada");
  if (error) return [cabeza, h("p", { class: "nota mal" }, error)];
  if (!ajustes || !lista) return [cabeza, h("p", { class: "cargando" }, "Cargando…")];
  const admin = yo.rol === "admin" && h("button", { class: "suave", onclick: () => activar(!ajustes.activo) }, ajustes.activo ? "Desactivar los retos" : "Activar los retos");
  if (!ajustes.activo && !partidas.length) return [cabeza, vacio("Los retos están desactivados", "Los activa administración, con permiso del centro.", admin)];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "tenue" }, cuantos(lista.length, "reto", "retos")), h("span", { class: "hueco" }), admin,
    ajustes.activo && [h("button", { class: "suave", onclick: () => hacer(() => api("retos/ejemplos", "POST"), "Ejemplos añadidos.") }, "Añadir ejemplos"), boton("mas", "Nuevo reto", null, () => editar())]),
    partidas.length > 0 && [h("h2", { class: "titulo-pp" }, "Abiertos y cerrados"), cuadro(["Reto", "Resuelto", "Estado", ""], partidas.map((p) => [
      h("div", {}, h("a", { href: "#retos/" + p.id }, h("strong", {}, p.titulo)), h("div", { class: "tenue" }, `${p.para || "Despliegue eliminado"} · ${cuando(p.creado)}`)),
      `${p.resueltos} de ${p.personas}`, h("span", { class: "chapa" + (p.abierta ? " paso" : "") }, p.abierta ? "Abierto" : "Cerrado"),
      h("a", { class: "boton suave", href: "#retos/" + p.id }, "Abrir")]))],
    lista.length > 0 && [h("h2", { class: "titulo-pp" }, "Mis retos"), cuadro(["Reto", "Puntos", "Plantilla", ""], lista.map((x) => [
      h("div", {}, h("button", { class: "enlace", onclick: () => editar(x.id) }, x.titulo), h("div", { class: "tenue" }, TIPOS[x.tipo] || x.tipo)), String(x.puntos), x.plantilla_nombre || h("span", { class: "tenue" }, "Sin indicar"),
      h("div", { class: "fila" }, h("button", { onclick: () => abrir(x) }, "Abrir a la clase"), menuDe("rt" + x.id, [["Editar", () => editar(x.id)], ["Eliminar", () => confirmar(`Eliminar «${x.titulo}»`, "Los resultados de las veces que se abrió se conservan.", "Eliminar", () => hacer(() => api("retos/" + x.id, "DELETE"), "Eliminado.")), true]]))]))],
    !lista.length && !partidas.length && vacio("Todavía no hay retos", "Empieza con los dos de ejemplo: uno de analizar un registro y otro de cerrar permisos.")];
}

ganchos.vistas.push({ id: "retos", titulo: "Retos", ver: () => alMenos("docente") ? verDocente() : verAlumnado(), icono: "candado", rol: "alumno", seccion: "", orden: 7, si: () => !!ajustes?.activo || yo?.rol === "admin" });
