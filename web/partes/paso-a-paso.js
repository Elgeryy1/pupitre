// Red paso a paso, dentro del mapa de Red viva: cada paquete espera hasta pulsar «Siguiente», o se graba para repasarlo.
import { api, h } from "../nucleo.js";

const TIPOS = [["arp", "ARP (quién tiene una dirección)"], ["icmp", "Ping"], ["dhcp", "DHCP (reparto de direcciones)"], ["dns", "DNS (nombres)"], ["tcp", "TCP: cómo empieza y acaba"], ["udp", "Otros UDP"], ["otro", "Lo demás"]];
const CORTO = { arp: "ARP", icmp: "Ping", dhcp: "DHCP", dns: "DNS", tcp: "TCP", udp: "UDP", otro: "Otro" };
const elegidos = new Set(["arp", "icmp", "dhcp", "dns", "tcp"]), entre = ["", ""];
let repintar = () => {}, mapa = null, abierto = false, grande = false, hasta = "arp";
// «sesion»: lo que contesta el portal. «repaso»: una grabación ya terminada, que se mira sin nada en marcha.
let sesion = null, repaso = null, indice = 0, motivo = "", ocupado = false, reloj, pintado = "", marca = "";

const panel = h("section", { class: "caja pp", "aria-label": "Red paso a paso" });
// Estos dos no se rehacen: así el lector de pantalla se entera y la cuenta atrás no cierra un desplegable abierto.
const dicho = h("p", { class: "pp-estado", role: "status" }), cuenta = h("p", { class: "tenue" });
const decir = (t) => { if (dicho.textContent !== t) dicho.textContent = t; return dicho; };
const nombre = (x) => x === "todos" ? "Todas" : x === "servicio" ? "El portal" : x === "nadie" ? "Nadie" : mapa?.nodos.find((n) => n.id === x)?.nombre || "Otro equipo";
const activa = () => !!sesion?.activa;
const estado = () => sesion?.estado;
const esperando = () => estado()?.pasos.find((p) => p.n === estado().actual);

function parar() {
  clearTimeout(reloj);
  if (activa() && mapa) api(`red-viva/${mapa.id}/paso`, "POST", { accion: "salir" }).catch(() => { /* sin preguntar, en segundos sigue solo */ });
  sesion = null;
}
async function pedir(cuerpo = {}) {
  const id = mapa.id;
  ocupado = !!cuerpo.accion;
  clearTimeout(reloj);
  try {
    const x = await api(`red-viva/${id}/paso`, "POST", cuerpo);
    if (mapa?.id !== id || !abierto) return;
    sesion = x; motivo = x.motivo || "";
    // La grabación terminada se guarda aquí y se deja de grabar: ya no hace falta nada en marcha.
    if (x.activa && x.grabar && x.estado && !x.estado.grabando) { repaso = x.estado.pasos; indice = 0; parar(); }
  } catch (e) { motivo = e.message; sesion = null; }
  ocupado = false;
  clearTimeout(reloj);
  if (activa()) reloj = setTimeout(vuelta, 700);
  pinta();
}
const vuelta = () => { if (activa() && mapa) pedir(); };
const orden = (accion, mas = {}) => pedir({ accion, ...mas });
function empezar(modo) {
  repaso = null; motivo = "";
  pedir({ accion: "empezar", modo, tipos: [...elegidos], entre: entre[0] && entre[1] ? entre : null });
}
function cerrar() { parar(); abierto = grande = false; repaso = null; motivo = ""; pinta(); }
addEventListener("hashchange", () => { if (location.hash.slice(1).split("/")[1] !== String(mapa?.id)) { parar(); abierto = grande = false; repaso = null; } });
addEventListener("keydown", (e) => { if (e.key === "Escape" && grande) { grande = false; pinta(); } });

const boton = (k, texto, f, mas = {}) => h("button", { class: mas.class ?? "suave", "data-k": "pp-" + k, type: "button", onclick: f, ...mas }, texto);
function formulario() {
  const casilla = ([v, t]) => h("label", { class: "pp-casilla" }, h("input", { type: "checkbox", "data-k": "pp-t-" + v, checked: elegidos.has(v), onchange: (e) => { e.target.checked ? elegidos.add(v) : elegidos.delete(v); pinta(); } }), t);
  const maquina = (i) => h("select", { "data-k": "pp-e" + i, "aria-label": i ? "Segunda máquina" : "Primera máquina", value: entre[i], onchange: (e) => { entre[i] = e.target.value; } },
    h("option", { value: "" }, "Cualquiera"), mapa.nodos.map((n) => { const o = h("option", { value: n.id }, n.nombre); o.selected = entre[i] === n.id; return o; }));
  return [
    sesion?.lleva && h("p", { class: "nota" }, `Ahora lo está llevando ${sesion.lleva}.`),
    h("p", {}, "Mira qué se dicen las máquinas, paquete a paquete y explicado. Solo se miran las cabeceras, nunca el contenido."),
    h("fieldset", {}, h("legend", {}, "Qué paquetes"), TIPOS.map(casilla)),
    h("div", { class: "fila pp-entre" }, h("span", {}, "Solo entre"), maquina(0), h("span", {}, "y"), maquina(1)),
    h("div", { class: "fila" }, boton("grabar", "Grabar y repasar", () => empezar("grabar"), { class: "", disabled: !elegidos.size }),
      boton("empezar", "Detener cada paquete", () => empezar("paso"), { disabled: !elegidos.size })),
    h("p", { class: "tenue" }, "Grabar no detiene nada: graba un minuto y después se repasa despacio."),
    h("p", { class: "tenue" }, "Detener no congela ninguna máquina, así que pueden cansarse de esperar: un ping puede darse por perdido o una consulta de nombres fallar. Vuelven a intentarlo. Usa las máquinas en otra ventana y deja esta abierta."),
  ];
}
function ficha(p) {
  return h("article", { class: "pp-paquete" },
    h("p", { class: "pp-camino" }, h("span", {}, h("small", {}, "De"), h("strong", {}, nombre(p.de))), h("span", { "aria-hidden": "true", class: "pp-flecha" }, "→"), h("span", {}, h("small", {}, "A"), h("strong", {}, nombre(p.a)))),
    h("h3", {}, h("span", { class: "chapa paso" }, CORTO[p.tipo]), " ", p.titulo),
    p.a === "nadie" && h("p", { class: "nota" }, "Nadie en esta red tiene la tarjeta de destino: este paquete se perderá."),
    mapa.nodos.find((n) => n.id === p.a)?.cortado && h("p", { class: "nota" }, "El destino tiene el cable cortado: no le llegará."),
    p.repetida > 0 && h("p", { class: "nota guia" }, `Ha vuelto a mandar lo mismo ${p.repetida} ${p.repetida === 1 ? "vez" : "veces"} porque nadie le contestaba.`),
    p.capas.map((c) => h("section", { class: "pp-capa" }, h("h4", {}, c.nombre), h("ul", {}, c.datos.map((d) => h("li", {}, d))))));
}
function lista(pasos, actual, ver) {
  return h("details", { class: "pp-lista", "data-k": "pp-lista" }, h("summary", {}, `Paquetes vistos: ${pasos.length}`),
    h("ol", {}, pasos.map((p, i) => h("li", { value: p.n }, ver ? boton("p" + p.n, `${nombre(p.de)} → ${nombre(p.a)}: ${p.titulo}`, () => ver(i), { class: "suave", "aria-current": p.n === actual ? "true" : null })
      : h("span", {}, `${nombre(p.de)} → ${nombre(p.a)}: ${p.titulo}`)))));
}
function paso_a_paso() {
  const e = estado(), p = esperando();
  if (!e) return [h("p", { class: "cargando" }, "Preparando…"), boton("salir", "Salir", cerrar)];
  return [
    h("div", { class: "fila pp-mandos" },
      boton("siguiente", "Siguiente", () => !ocupado && p && orden("siguiente", { n: p.n }), { class: "pp-grande", "aria-disabled": String(!p) }),
      h("select", { "data-k": "pp-hasta", "aria-label": "Seguir hasta el próximo paquete de tipo", value: hasta, onchange: (ev) => { hasta = ev.target.value; } }, TIPOS.map(([v]) => { const o = h("option", { value: v }, CORTO[v]); o.selected = v === hasta; return o; })),
      boton("seguir", "Seguir hasta ese", () => orden("seguir", { tipo: hasta }), { disabled: !e.detener }),
      e.detener ? boton("pasar", "Dejar pasar todo", () => orden("pasar")) : boton("detener", "Volver a detener", () => orden("detener"), { class: "" }),
      boton("salir", "Salir", cerrar)),
    decir(!e.detener ? "Ahora todo pasa sin detenerse." : p ? "Un paquete está esperando."
      : e.buscando ? `Pasa todo hasta el próximo ${CORTO[e.buscando]}.` : "Esperando el siguiente paquete. Prueba con un ping desde una máquina."),
    e.cola > 1 && h("p", { class: "tenue" }, `Detrás esperan ${e.cola - 1} más.`),
    p && cuenta,
    e.llenas > 0 && h("p", { class: "tenue" }, `La cola se ha llenado: ${e.llenas} han pasado sin detenerse.`),
    p && ficha(p),
    e.pasos.length > 0 && lista(e.pasos, e.actual, null),
  ];
}
function grabando() {
  const n = estado()?.pasos.length || 0;
  return [decir(n ? "Grabando sin detener nada." : "Grabando sin detener nada. Prueba con un ping desde una máquina."),
    h("p", {}, `${n} ${n === 1 ? "paquete" : "paquetes"}`),
    h("div", { class: "fila" }, boton("parar", "Parar y repasar", () => orden("parar"), { class: "pp-grande" }), boton("salir", "Salir", cerrar))];
}
function repasar() {
  const p = repaso[indice];
  const ir = (i) => { indice = Math.max(0, Math.min(repaso.length - 1, i)); pinta(); };
  return [h("div", { class: "fila pp-mandos" },
    boton("anterior", "Anterior", () => ir(indice - 1), { "aria-disabled": String(indice === 0) }),
    boton("siguiente", "Siguiente", () => ir(indice + 1), { class: "pp-grande", "aria-disabled": String(indice >= repaso.length - 1) }),
    boton("otra", "Otra vez", () => { repaso = null; pinta(); }), boton("salir", "Salir", cerrar)),
  decir(p ? `Paquete ${indice + 1} de ${repaso.length}` : "No ha pasado ningún paquete de los elegidos."),
  p && ficha(p), p && lista(repaso, p.n, ir)];
}
// Lo que se marca en el mapa: de dónde sale y a dónde va el paquete que se está viendo.
const visto = () => !abierto ? null : repaso ? repaso[indice] : esperando();
function pinta() {
  const de = visto(), nueva = abierto + (de ? de.de + ">" + de.a + de.n : "");
  if (abierto && mapa) {
    panel.classList.toggle("grande", grande);
    if (estado()?.actual) cuenta.textContent = `Si no pulsas, sigue solo en ${estado().quedan} s.`;
    const firma = JSON.stringify([mapa.id, mapa.nodos.map((n) => [n.id, n.nombre, !!n.cortado]), sesion && { ...sesion, estado: estado() && { ...estado(), quedan: 0 } }, repaso && [indice, repaso.length], motivo, grande, [...elegidos]]);
    if (firma !== pintado) {
      pintado = firma;
      const foco = panel.contains(document.activeElement) ? document.activeElement.dataset.k : null, abierta = panel.querySelector(".pp-lista")?.open;
      panel.replaceChildren(...[h("div", { class: "fila pp-cabeza" }, h("h2", {}, repaso ? "Repaso" : "Paso a paso"), h("span", { class: "hueco" }),
        boton("grande", grande ? "Ver normal" : "Para proyectar", () => { grande = !grande; pinta(); }, { "aria-pressed": String(grande) }), !activa() && !repaso && boton("cerrar", "Cerrar", cerrar)),
      motivo && h("p", { class: "nota mal", role: "alert" }, motivo),
      repaso ? repasar() : !activa() ? formulario() : sesion.grabar ? grabando() : paso_a_paso()].flat(2).filter(Boolean));
      if (abierta) { const l = panel.querySelector(".pp-lista"); if (l) l.open = true; }
      if (foco) (panel.querySelector(`[data-k="${CSS.escape(foco)}"]`) || panel.querySelector(".pp-grande"))?.focus({ preventScroll: true });
    }
  }
  if (nueva !== marca) { marca = nueva; repintar(); }
}

export const pasoAPaso = {
  // Lo llama el mapa al pintarse.
  boton(m, alPintar) {
    repintar = alPintar;
    if (mapa && mapa.id !== m.id) { parar(); abierto = grande = false; repaso = null; }
    mapa = m;
    return h("button", { class: abierto ? "" : "suave", "data-k": "pp-abrir", "aria-pressed": String(abierto), onclick: () => { if (abierto) return cerrar(), repintar(); abierto = true; pinta(); pedir(); } }, "Paso a paso");
  },
  panel: () => abierto && (pinta(), panel),
  marcar(hojas, centro) {
    const p = visto(), destinos = !p ? [] : p.a === "todos" ? [...hojas.keys()].filter((id) => id !== p.de) : [p.a];
    centro.classList.toggle("pp-por", !!p);
    for (const [id, x] of hojas) {
      const sale = p?.de === id, entra = destinos.includes(id);
      x.g.classList.toggle("pp-de", sale); x.g.classList.toggle("pp-a", entra); x.linea.classList.toggle("pp-camino", sale || entra);
      if (sale || entra) x.t[2].textContent = sale ? "Sale de aquí" : "Va aquí";
    }
  },
};
