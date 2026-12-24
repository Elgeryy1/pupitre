// Traer un centro entero desde otro portal: ensayar, decidir los choques, traer, pausar y deshacer.
import { api, avisar, confirmar, descargar, dialogo, h } from "../nucleo.js";

const TIPOS = { categoria: "Categoría", grupo: "Grupo", persona: "Persona", docencia: "Docentes del grupo", plantilla: "Plantilla", red: "Red", despliegue: "Despliegue" };
const QUE = { nuevo: "Nuevo", ya: "Ya está", emparejado: "Emparejada", conflicto: "Choca", no: "No viene" };
const CHAPA = { nuevo: "listo", conflicto: "paso", no: "error" };
const ESTADOS = { trayendo: "Trayendo", pausada: "En pausa", cancelada: "Cancelada", acabada: "Terminada", interrumpida: "Se interrumpió", fallo: "Se ha parado", deshecha: "Deshecha" };
const POR_VEZ = 100;
const n = (x) => x.toLocaleString("es-ES");
const gigas = (b) => (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
const boton = (texto, onclick, clase = "suave", mas = {}) => h("button", { type: "button", class: clase || null, onclick, ...mas }, texto);

export function traerCentro() {
  let reloj = 0, cerrado = false, elegido = { grupos: new Set(), docentes: new Set() }, decisiones = {}, proveedor = "", tope = 100;
  const cuerpo = h("div", { class: "mudanza" });
  const d = dialogo("Traer un centro", cuerpo, h("div", { class: "fila pie" }, boton("Cerrar", () => d.close())));
  d.classList.add("ancho");
  d.addEventListener("close", () => { cerrado = true; clearTimeout(reloj); });
  const pedido = () => ({ solo: { grupos: [...elegido.grupos], docentes: [...elegido.docentes] }, personas: decisiones, proveedor, tope });
  const intentar = async (f, boton) => { if (boton) boton.disabled = true; try { await f(); } catch (e) { avisar(e.message, true); } if (boton?.isConnected) boton.disabled = false; };

  async function estado() {
    clearTimeout(reloj);
    let r;
    try { r = await api("mudanza-centro"); } catch (e) { if (!cerrado) { avisar(e.message, true); reloj = setTimeout(estado, 10000); } return; }
    if (cerrado) return;
    const o = r.obra;
    if (o?.estado === "trayendo") { enMarcha(o, r); reloj = setTimeout(estado, 1500); }
    else if (o && o.estado !== "deshecha") acabada(o, r);
    else inicio(r);
  }

  function lineas(l, decidir) {
    const zona = h("div", { class: "lineas", role: "list" }), mas = boton("Ver más", () => pon());
    let puestas = 0;
    const pon = () => {
      for (const x of l.slice(puestas, puestas += POR_VEZ)) zona.append(linea(x, decidir));
      mas.hidden = puestas >= l.length;
    };
    pon();
    return [zona, mas];
  }
  function linea(x, decidir) {
    return h("div", { class: "linea", role: "listitem" },
      h("div", { class: "fila" }, h("span", { class: "chapa " + (CHAPA[x.que] || "") }, QUE[x.que] || x.que), h("strong", {}, x.nombre || "(sin nombre)"), h("span", { class: "tenue" }, TIPOS[x.tipo] || x.tipo)),
      x.motivo && h("div", { class: "tenue" }, x.motivo),
      x.avisos.map((a) => h("div", { class: "tenue" }, "Revisar: " + a)),
      decidir && x.tipo === "persona" && (x.que === "conflicto" || decisiones[x.de]) && decision(x));
  }
  function decision(x) {
    const antes = decisiones[x.de] || { que: "dejar", usuario: "" };
    const otro = h("input", { type: "text", maxlength: 32, value: antes.usuario, "aria-label": `Usuario para ${x.nombre}`, placeholder: antes.que === "emparejar" ? "La que ya hay" : "Se elige solo" });
    otro.hidden = antes.que === "dejar";
    const cambia = () => { decisiones[x.de] = { que: que.value, usuario: otro.value.trim() }; otro.hidden = que.value === "dejar"; otro.placeholder = que.value === "emparejar" ? "La que ya hay" : "Se elige solo"; caduca(); };
    const que = h("select", { "aria-label": `Qué hacer con ${x.nombre}`, onchange: cambia },
      [["dejar", "No traerla"], ["otro", "Crearla con otro usuario"], ["emparejar", "Es la misma persona: emparejar"]].map(([v, t]) => h("option", { value: v, selected: v === antes.que }, t)));
    otro.addEventListener("input", cambia);
    return h("div", { class: "fila" }, x.cuenta && h("span", { class: "tenue" }, `Aquí: ${x.cuenta.nombre} (${x.cuenta.usuario})`), que, otro);
  }

  // Tras cambiar algo hay que volver a ensayar antes de traer.
  function caduca() {
    const b = cuerpo.querySelector("[data-traer]");
    if (b) { b.disabled = true; b.textContent = "Vuelve a ensayar"; }
  }

  function inicio(r) {
    const resultado = h("div", { "aria-live": "polite" });
    const acceso = r.proveedores.length > 0 && h("div", {}, h("label", { for: "m-acceso" }, "Enlazar las cuentas con el acceso del centro"),
      h("select", { id: "m-acceso", onchange: (ev) => { proveedor = ev.target.value; caduca(); } }, [["", "No enlazar"], ...r.proveedores.map((p) => [p.id, p.nombre])].map(([v, t]) => h("option", { value: v, selected: v === proveedor }, t))),
      h("p", { class: "tenue" }, "Sin enlazar, quien entre con el acceso del centro tendrá una cuenta nueva y distinta."));
    const ensayar = boton("Ensayar", (ev) => intentar(async () => {
      resultado.replaceChildren(h("p", { class: "cargando" }, "Leyendo la carpeta…"));
      try { enseñar(await api("mudanza-centro/ensayo", "POST", pedido()), resultado); } catch (e) { resultado.replaceChildren(h("p", { class: "nota mal", role: "alert" }, e.message)); }
    }, ev.currentTarget), "");
    cuerpo.replaceChildren(
      h("p", { class: "tenue" }, "Copia en el servidor la carpeta sacada del otro portal, con «mudanza.json» y los discos, aquí:"),
      h("p", {}, h("code", {}, r.carpeta)),
      r.archivo ? "" : h("p", { class: "nota" }, "Todavía no está «mudanza.json»."),
      h("p", { class: "nota guia" }, "No vienen las contraseñas ni los escritorios del alumnado. Las plantillas sí, y los despliegues llegan sin repartir."),
      acceso || "",
      h("div", { class: "fila" }, ensayar, boton("Mirar otra vez", () => estado()), r.traido > 0 && boton("Deshacer lo traído", () => deshacer(), "peligro")),
      resultado);
  }

  function enseñar(e, en) {
    const s = e.resumen;
    const casillas = (titulo, lista, en) => lista.length > 0 && h("details", {}, h("summary", {}, `${titulo} (${en.size || "todos"})`),
      h("div", { class: "eleccion" }, lista.map((x) => h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: en.has(x.de), onchange: (ev) => { ev.target.checked ? en.add(x.de) : en.delete(x.de); caduca(); } }), x.nombre || x.de))));
    const velocidad = h("input", { id: "m-tope", type: "number", min: 0, max: 100000, value: tope, oninput: (ev) => { tope = Math.max(0, Math.trunc(+ev.target.value) || 0); } });
    const traer = boton(`Traer (${n(s.nuevo + s.emparejado)})`, (ev) => confirmar("Traer el centro", `Se crearán ${n(s.nuevo)} cosas y se copiarán ${gigas(e.bytes)} de discos. Hay datos personales, muchos de menores: queda todo en el registro.`, "Traer",
      () => intentar(async () => { await api("mudanza-centro/traer", "POST", { ...pedido(), huella: e.huella }); await estado(); }, ev.currentTarget)), "", { "data-traer": true, disabled: !(s.nuevo + s.emparejado) });
    en.replaceChildren(
      h("h3", {}, "Ensayo: todavía no se ha tocado nada"),
      h("p", {}, `Nuevas: ${n(s.nuevo)} · ya están: ${n(s.ya)} · emparejadas: ${n(s.emparejado)} · chocan: ${n(s.conflicto)} · no vienen: ${n(s.no)} · por revisar: ${n(s.revisar)}. Discos: ${gigas(e.bytes)}; libre: ${gigas(e.libre)}.`),
      h("p", { class: "tenue" }, "Para traer solo una parte, elige grupos o docentes y ensaya otra vez."),
      casillas("Grupos", e.grupos, elegido.grupos) || "", casillas("Docentes", e.docentes, elegido.docentes) || "",
      ...lineas(e.lineas, true),
      h("label", { for: "m-tope" }, "Tope de lectura de discos, en MB por segundo (0: sin tope)"), velocidad,
      h("div", { class: "fila pie" }, traer));
  }

  function enMarcha(o) {
    const parar = (accion) => (ev) => intentar(async () => { await api("mudanza-centro/parar", "POST", { accion }); await estado(); }, ev.currentTarget);
    if (!cuerpo.querySelector("[data-marcha]")) cuerpo.replaceChildren(h("div", { "data-marcha": true },
      h("p", { role: "status" }), h("progress", { "aria-label": "Mudanza", max: 1 }), h("p", { class: "tenue" }),
      h("p", { class: "tenue" }, "Puedes cerrar esta ventana: sigue en el servidor. Al pausar, el disco que se esté copiando se empieza de nuevo al continuar."),
      h("div", { class: "fila" }, boton("Pausar", parar("pausar")), boton("Cancelar la mudanza", parar("cancelar"), "peligro"))));
    const [cuenta, , actual] = cuerpo.querySelectorAll("[data-marcha] > *");
    const texto = `${n(o.hecho)} de ${n(o.total)}`;
    if (cuenta.textContent !== texto) cuenta.textContent = texto;
    const barra = cuerpo.querySelector("progress"); barra.max = o.total || 1; barra.value = o.hecho;
    actual.textContent = o.actual ? o.actual + (o.disco ? ` · disco al ${o.disco} %` : "") : "";
  }

  function acabada(o, r) {
    const s = r.resumen, sigue = o.estado !== "acabada";
    cuerpo.replaceChildren(
      h("h3", {}, `${ESTADOS[o.estado] || o.estado}: ${n(o.hecho)} de ${n(o.total)}`),
      o.aviso && h("p", { class: "nota mal", role: "alert" }, o.aviso) || "",
      h("p", {}, `Traídas: ${n(s.nuevo)} · emparejadas: ${n(s.emparejado)} · ya estaban: ${n(s.ya)} · chocaban: ${n(s.conflicto)} · no han venido: ${n(s.no)} · por revisar: ${n(s.revisar)}.`),
      !sigue ? h("div", { class: "nota guia" }, h("p", {}, "Las cuentas sin enlazar no tienen contraseña: elígelas en «Personas» y pulsa «Contraseñas nuevas». No se ha mandado ningún correo."),
        h("p", {}, "Cuando lo hayas revisado, borra la carpeta del servidor: tiene datos personales. Pupitre no la borra."), h("p", {}, h("code", {}, r.carpeta))) : "",
      h("div", { class: "fila" },
        sigue && boton("Continuar", (ev) => intentar(async () => { await api("mudanza-centro/seguir", "POST", {}); await estado(); }, ev.currentTarget), ""),
        boton("Descargar el informe", (ev) => intentar(informe, ev.currentTarget)),
        boton("Traer más", () => inicio(r)),
        r.traido > 0 && boton("Deshacer lo traído", () => deshacer(), "peligro")),
      ...lineas(r.lineas, false));
  }

  async function informe() {
    const r = await fetch("/api/mudanza-centro/informe");
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se ha podido descargar.");
    descargar("mudanza.csv", await r.text());
  }

  function deshacer() {
    confirmar("Deshacer lo traído", "Se eliminan para siempre las cuentas, grupos, plantillas, redes y despliegues traídos que nadie haya usado. Lo usado se queda, y las cuentas que ya existían no se tocan.", "Deshacer", () => intentar(async () => {
      const x = await api("mudanza-centro/deshacer", "POST", { confirma: true });
      const zona = x.quedan.map((q) => h("li", {}, `${TIPOS[q.tipo]} «${q.nombre}»: ${q.motivo}.`));
      cuerpo.replaceChildren(h("p", { role: "status" }, `Quitadas: ${n(x.quitado)}. No se han podido quitar: ${n(x.quedan.length)}.`), zona.length ? h("ul", {}, zona) : "",
        zona.length ? h("p", { class: "tenue" }, "Las cuentas se eliminan en unos segundos: si quedan grupos o categorías, pulsa otra vez.") : "",
        h("div", { class: "fila" }, zona.length ? boton("Deshacer otra vez", () => deshacer(), "peligro") : "", boton("Volver", () => estado())));
    }));
  }

  cuerpo.replaceChildren(h("p", { class: "cargando" }, "Cargando…"));
  estado();
}
