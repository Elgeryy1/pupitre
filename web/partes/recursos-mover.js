import { al, api, avisar, confirmar, datos, dialogo, formulario, gb, h, pintar, refrescar } from "../nucleo.js";
// Cambiar una reserva sin anularla: con el formulario, arrastrando con el ratón o con las teclas.
const dos = (n) => String(n).padStart(2, "0"), en = (t) => new Date(t * 1000);
const fecha = (d) => `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}`, reloj = (d) => `${dos(d.getHours())}:${dos(d.getMinutes())}`;
const dicho = (i, f) => `${en(i).toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long" })}, de ${reloj(en(i))} a ${reloj(en(f))}`;
// El mismo salto de reloj, también con el cambio de hora.
const corrido = (t, dias, minutos) => { const d = en(t); d.setDate(d.getDate() + dias); d.setMinutes(d.getMinutes() + minutos); return d / 1000; };
const PASO = 15;

let borrador = null, alGuardar = () => {};      // { r, dias, minutos, largo }: lo que se está moviendo y aún no se ha guardado
export const guardado = (f) => { alGuardar = f; };
const empezada = (r) => r.inicio * 1000 <= Date.now();
export const movible = (r) => r.puedo && r.fin * 1000 > Date.now();

function nuevo(b) {
  const inicio = corrido(b.r.inicio, b.dias, b.minutos);
  return { inicio, fin: Math.max(corrido(b.r.fin, b.dias, b.minutos + b.largo), inicio + PASO * 60) };
}
/** La reserva tal y como se ve mientras se mueve. */
export const vista = (r) => borrador?.r.id === r.id ? { ...r, ...nuevo(borrador), original: borrador.r, cambiando: true } : r;
const cambia = (b) => b && (b.dias || b.minutos || b.largo);
function descartar() { borrador = null; pintar(true); }

/** Manda el cambio. Si no cabe, la reserva sigue como estaba y se dice por qué. */
async function mandar(r, cuerpo, hecho) {
  const x = await api(`reservas/${r.id}`, "POST", cuerpo);
  const bien = () => { avisar("Reserva cambiada."); hecho(cuerpo.fecha); };
  if (!x.sustituye) return bien();
  confirmar("Hay otras reservas a esa hora", `Para hacer sitio se anularía: ${x.sustituye.join("; ")}. Tienen menos prioridad, y se avisará a quien las hizo.`, "Anular esas y cambiar",
    async () => { try { await api(`reservas/${r.id}`, "POST", { ...cuerpo, sustituir: true }); bien(); } catch (e) { avisar(e.message, true); } });
}

function soltar(b) {
  if (!cambia(b)) return descartar();
  const n = nuevo(b), r = b.r, ajena = !r.mia && " Se avisará a quien la hizo.";
  const guardar = async (serie) => {
    try {
      await mandar(r, { fecha: fecha(en(n.inicio)), desde: reloj(en(n.inicio)), hasta: reloj(en(n.fin)), serie, visto: { inicio: r.inicio, fin: r.fin } }, (f) => { refrescar(); alGuardar(f); });
    } catch (e) { avisar(e.message, true); alGuardar(); }
    descartar();
  };
  if (r.serie <= 1 && !ajena) return guardar(false);
  const elegir = (serie) => () => { d.close(); guardar(serie); };
  const d = dialogo("Cambiar la reserva", h("p", {}, `«${r.titulo}» pasa al ${dicho(n.inicio, n.fin)}.`, ajena),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Dejarla como estaba"), r.serie > 1 && h("button", { class: "suave", onclick: elegir(true) }, "Esta y las siguientes"), h("button", { onclick: elegir(false) }, r.serie > 1 ? "Solo esta" : "Cambiar")));
  d.addEventListener("close", () => { if (borrador === b) descartar(); });
  borrador = b;
}

// Ratón y lápiz. Con el dedo se desplaza la página: en el móvil se cambia con el formulario.
function arrastrar(ev, r, estirar) {
  if (ev.button !== 0 || ev.pointerType === "touch") return;
  const columnas = [...document.querySelectorAll(".cal-dia")].map((c) => c.getBoundingClientRect().left + scrollX);
  const x0 = ev.pageX, y0 = ev.pageY, col = (x) => Math.max(0, columnas.findLastIndex((i) => x >= i)), alto = ev.currentTarget.closest(".cal-dia").getBoundingClientRect().height / (+ev.currentTarget.closest(".cal-dia").dataset.horas);
  const b = { r, dias: 0, minutos: 0, largo: 0 };
  let movido = false;
  const mover = (e) => {
    if (!movido && Math.hypot(e.pageX - x0, e.pageY - y0) < 6) return;
    movido = true;
    const m = Math.round((e.pageY - y0) / alto * 60 / PASO) * PASO, dias = estirar ? 0 : col(e.pageX) - col(x0);
    const v = estirar || empezada(r) ? { dias: 0, minutos: 0, largo: m } : { dias, minutos: m, largo: 0 };
    if (v.dias === b.dias && v.minutos === b.minutos && v.largo === b.largo && borrador === b) return;
    Object.assign(b, v); borrador = b; pintar(true);
  };
  const tecla = (e) => { if (e.key === "Escape") { fin(); descartar(); } };
  const fin = () => { removeEventListener("pointermove", mover); removeEventListener("pointerup", subir); removeEventListener("pointercancel", cancelar); removeEventListener("keydown", tecla); };
  const cancelar = () => { fin(); descartar(); };
  const subir = () => {
    fin();
    if (!movido) return;
    // El navegador da después una pulsación: que no abra la ficha.
    const tragar = (e) => e.stopPropagation(); addEventListener("click", tragar, { capture: true, once: true }); setTimeout(() => removeEventListener("click", tragar, { capture: true }));
    soltar(b);
  };
  addEventListener("pointermove", mover); addEventListener("pointerup", subir); addEventListener("pointercancel", cancelar); addEventListener("keydown", tecla);
  ev.preventDefault();
  // Sin desplazar la página: ese salto contaría como minutos arrastrados.
  ev.currentTarget.focus({ preventScroll: true });
}

// Mayús y flechas mueven; Alt y flechas arriba y abajo alargan o acortan. Intro guarda y Esc descarta.
function teclas(ev, r) {
  if (borrador?.r.id === r.id && (ev.key === "Enter" || ev.key === "Escape")) { ev.preventDefault(); ev.stopPropagation(); return ev.key === "Enter" ? soltar(borrador) : descartar(); }
  if (!ev.shiftKey && !ev.altKey || ev.ctrlKey || ev.metaKey) return;
  const v = { ArrowUp: [0, -PASO], ArrowDown: [0, PASO], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[ev.key];
  if (!v || ev.altKey && v[0] || ev.shiftKey && empezada(r)) return;
  ev.preventDefault();
  const b = borrador?.r.id === r.id ? borrador : { r, dias: 0, minutos: 0, largo: 0 };
  if (ev.altKey) b.largo += v[1]; else { b.dias += v[0]; b.minutos += v[1]; }
  borrador = b; pintar(true);
  document.querySelector(`[data-k="res-${r.id}"]`)?.focus();
}

/** Lo que hace falta para mover y estirar el bloque del calendario. */
export function enganchar(boton, x, conFin) {
  const r = x.original || x;
  if (!movible(r)) return boton;
  boton.classList.add("movible");
  if (x.cambiando) boton.classList.add("cambiando");
  if (!empezada(r)) al(boton, "pointerdown", (ev) => arrastrar(ev, r, false));
  al(boton, "keydown", (ev) => teclas(ev, r));
  boton.setAttribute("aria-keyshortcuts", "Shift+ArrowUp Shift+ArrowDown Shift+ArrowLeft Shift+ArrowRight Alt+ArrowUp Alt+ArrowDown");
  if (conFin) boton.append(h("i", { class: "cal-asa", "aria-hidden": "true", onpointerdown: (ev) => { ev.stopPropagation(); arrastrar(ev, r, true); } }));
  return boton;
}

/** Lo que se está moviendo con las teclas, dicho y con sus botones. */
export function pendiente() {
  const n = cambia(borrador) && nuevo(borrador);
  return h("div", { class: "cal-cambio", role: "status" }, n && h("div", { class: "nota" }, h("span", {}, `«${borrador.r.titulo}»: ${dicho(n.inicio, n.fin)}. Sin guardar.`), " ",
    h("button", { "data-k": "cal-guardar", onclick: () => soltar(borrador) }, "Guardar"), " ", h("button", { class: "suave", "data-k": "cal-descartar", onclick: descartar }, "Descartar")));
}

/** El formulario, que vale igual con teclado y en el móvil. */
export async function editar(r, hecho) {
  let mas;
  try { mas = await api(`reservas/${r.id}`); } catch (e) { return avisar(e.message, true); }
  const i = en(r.inicio), ya = empezada(r), memoria = mas.recurso === "memoria", grupo = mas.ambito === "grupo";
  const campos = [["fecha", "Día", { type: "date", value: fecha(i), readonly: ya || null }],
    [["desde", "Desde", { type: "time", value: reloj(i), readonly: ya || null }], ["hasta", "Hasta", { type: "time", value: reloj(en(r.fin)) }]],
    ...(grupo ? [["puestos", "Escritorios a la vez", { type: "number", min: 1, max: 500, required: false, placeholder: "Los mismos" }]] : []),
    ...(grupo && memoria ? [["ram", "Memoria de cada uno", { opciones: [["", "La misma"], ...datos.rams.map((x) => [String(x), gb(x)])], required: false }]] : []),
    ["titulo", "Título", { maxlength: 60, value: r.titulo }],
    ...(r.serie > 1 ? [["serie", "Cambiar también las de las semanas siguientes", { type: "checkbox" }]] : [])];
  const enviar = async (v) => {
    const c = { fecha: v.fecha, desde: v.desde, hasta: v.hasta, titulo: v.titulo, serie: !!v.serie, visto: { inicio: r.inicio, fin: r.fin } };
    if (v.puestos || v.ram) {
      if (!v.puestos || memoria && !v.ram) throw new Error("Para cambiar lo que aparta, di cuántos escritorios y con cuánta memoria.");
      c.puestos = +v.puestos; c.ram = +v.ram;
    }
    await mandar(r, c, (f) => { d.close(); refrescar(); hecho(f); });
  };
  const nota = [ya && "Ya ha empezado: solo se puede cambiar cuándo termina.", mas.ambito === "despliegue" && "Aparta lo que gastan los escritorios que tenga ahora el despliegue.",
    !r.mia && "Se avisará a quien la hizo.", "Si el cambio no cabe, la reserva sigue como está."].filter(Boolean).join(" ");
  const d = dialogo("Cambiar la reserva", h("p", { class: "tenue" }, nota), formulario(campos, "Guardar", enviar, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar")));
}
