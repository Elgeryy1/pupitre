// Red viva: el mapa de una red de prácticas, con el cable de cada máquina y cuánto pasa por él.
import { ROLES, alMenos, api, avisar, boton, cinta, cuadro, datos, ganchos, h, pintar, vacio, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { pasoAPaso } from "./paso-a-paso.js";

const ANCHO = 140, ALTO = 62, NS = "http://www.w3.org/2000/svg";
let avisos = { cortes: [], miran: [], mapas: false, pasos: [] }, visto = 0, pedida = "";
let lista = null, mapa = null, trafico = null, mirando = false, fallo = "", elegida = null, zoom = 0, posiciones = {}, arrastre = null, reloj, hechoMapa = 0, hechoTrafico = 0, ocupado = false;
const forma = { leer: () => { try { return localStorage.getItem("redviva-forma"); } catch { return null; } }, poner: (v) => { try { localStorage.setItem("redviva-forma", v); } catch { /* sin almacenamiento, no se recuerda */ } } };
const aqui = () => location.hash.slice(1).split("/")[0] === "red-viva", idRed = () => aqui() ? location.hash.slice(1).split("/")[1] || "" : "";

// Lo que se enseña sin abrir el mapa: cables cortados y quién mira.
async function verAvisos() {
  if (!yo || Date.now() - visto < 4500 || !(alMenos("docente") || datos?.escritorios.some((e) => e.redes.length))) return;
  visto = Date.now();
  let x; try { x = await api("red-viva/avisos"); } catch { return; }
  if (JSON.stringify(x) === JSON.stringify(avisos)) return;
  avisos = x; pintar(true);
}
ganchos.datos.push(verAvisos);
ganchos.salir.push(() => { avisos = { cortes: [], miran: [], mapas: false, pasos: [] }; visto = 0; lista = mapa = trafico = null; mirando = false; });
const cortesDe = (e) => avisos.cortes.filter((c) => c.escritorio === e.id);
ganchos.chapas.push((e) => cortesDe(e).length > 0 && h("span", { class: "chapa paso", title: "No pasa nada por esa red hasta que se conecte" }, "Cable cortado"));
ganchos.informacion.push((e) => cortesDe(e).map((c) => h("p", { class: "nota mal" }, `Cable cortado en la red «${c.red_nombre}», por ${c.por}.`)));
ganchos.encima.push(() => {
  const mios = avisos.cortes.filter((c) => datos.escritorios.some((e) => e.id === c.escritorio && e.dueno === yo.id)), ajenos = avisos.cortes.length - mios.length;
  return [...(avisos.pasos || []).map((p) => h("p", { class: "nota", role: "status" }, p.grabar ? `${p.quien} está grabando los paquetes de la red «${p.red_nombre}» para repasarlos: solo las cabeceras.`
      : `La red «${p.red_nombre}» está en paso a paso (la lleva ${p.quien}): sus paquetes esperan, así que puede ir muy lenta.`)),
    ...avisos.miran.map((m) => h("p", { class: "nota", role: "status" }, `${m.quienes.join(", ")} está mirando el tráfico de la red «${m.red_nombre}»: qué habla con qué y cuánto, nunca el contenido.`)),
    ...mios.map((c) => h("p", { class: "nota", role: "status" }, `El cable de «${c.nombre}» en la red «${c.red_nombre}» está cortado (lo cortó ${c.por}).`)),
    ajenos > 0 && !aqui() && h("p", { class: "nota" }, ajenos === 1 ? "Hay 1 cable cortado en los escritorios a tu cargo. " : `Hay ${ajenos} cables cortados en los escritorios a tu cargo. `, h("a", { href: "#red-viva/" + avisos.cortes.find((c) => !mios.includes(c)).red }, "Ver el mapa"))].filter(Boolean);
});

// Carga
const raiz = h("div", { class: "rv" });
async function vuelta() {
  clearTimeout(reloj);
  if (!yo || !aqui()) { mirando = false; return; }
  const id = idRed();
  if (id !== pedida) { pedida = id; mapa = trafico = null; centrada = null; mirando = false; elegida = null; fallo = ""; zoom = 0; hechoMapa = 0; posiciones = leerSitios(id); pinta(); }
  if (!ocupado && !document.hidden) {
    ocupado = true;
    try {
      if (!id) { if (Date.now() - hechoMapa > 3000) { hechoMapa = Date.now(); lista = await api("red-viva"); fallo = ""; pinta(); } }
      else {
        if (Date.now() - hechoMapa > 2500) { hechoMapa = Date.now(); const x = await api("red-viva/" + id); if (pedida === id) { mapa = x; fallo = ""; pinta(); } }
        if (mirando && Date.now() - hechoTrafico > 1500) { hechoTrafico = Date.now(); const x = await api(`red-viva/${id}/trafico`, "POST"); if (pedida === id && mirando) { trafico = x; pinta(); } }
      }
    } catch (e) { fallo = e.message; mirando = false; trafico = null; pinta(); }
    ocupado = false;
  }
  reloj = setTimeout(vuelta, 700);
}
const ya = () => { hechoMapa = hechoTrafico = 0; vuelta(); };
addEventListener("hashchange", () => { if (aqui()) ya(); });
async function cable(n, cortar) {
  try { await api(`red-viva/${mapa.id}/cable`, "POST", { escritorio: n.id, cortar }); avisar(cortar ? `Cable de «${n.nombre}» cortado.` : `Cable de «${n.nombre}» conectado.`); } catch (e) { avisar(e.message, true); }
  visto = 0; verAvisos(); ya();
}

// Sitio de cada máquina: en un anillo alrededor de la red, o en dos si son muchas. Lo que se mueve a mano se recuerda.
const clave = (id) => `redviva-${yo?.id}-${id}`;
function leerSitios(id) { try { return JSON.parse(localStorage.getItem(clave(id))) || {}; } catch { return {}; } }
function guardarSitios() { try { localStorage.setItem(clave(mapa.id), JSON.stringify(posiciones)); } catch { /* sin almacenamiento, no se recuerda */ } }
function sitios(nodos) {
  const n = nodos.length, dentro = n > 14 ? Math.round(n * 0.38) : n, radio = (k, minimo) => Math.max(minimo, (k * 158) / (2 * Math.PI)), r1 = radio(dentro, 190), r2 = radio(n - dentro, r1 + 140), l = {};
  nodos.forEach((x, i) => {
    const fuera = i >= dentro, k = fuera ? n - dentro : dentro, a = -Math.PI / 2 + (2 * Math.PI * ((fuera ? i - dentro : i) + (fuera ? 0.5 : 0))) / k, r = fuera ? r2 : r1;
    l[x.id] = posiciones[x.id] || [Math.round(Math.cos(a) * r * 1.12), Math.round(Math.sin(a) * r * 0.86)];
  });
  return l;
}

// Dibujo. Los nodos se conservan entre vueltas: así no se pierden el foco ni el movimiento de los enlaces.
const svg = (etiqueta, props = {}, ...hijos) => { const e = document.createElementNS(NS, etiqueta); for (const [k, v] of Object.entries(props)) if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v); e.append(...hijos); return e; };
const corto = (t, n = 17) => t.length > n ? t.slice(0, n - 1) + "…" : t;
const situacion = (n) => n.cortado && !n.examen ? "Cable cortado" : !n.encendido ? "Apagado" : n.unido ? "Conectado" : "Sin unir";
const hojas = new Map();
const lineas = svg("g"), maquinas = svg("g"), centro = svg("g", { class: "centro", "aria-hidden": "true" }, svg("rect", { x: -92, y: -30, width: 184, height: 60, rx: 30 }), svg("text", { y: -4 }), svg("text", { y: 15, class: "menor" }));
const lienzo = svg("svg", { class: "rv-mapa", role: "group" }, lineas, centro, maquinas), marco = h("div", { class: "rv-marco" }, lienzo);
let lugar = {}, caja = [0, 0, 1, 1], dibujada = null, centrada = null;
const punto = (ev) => { const p = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(lienzo.getScreenCTM().inverse()); return [Math.round(p.x), Math.round(p.y)]; };
function hoja(n) {
  const t = [0, 1, 2].map((i) => svg("text", { y: -12 + i * 17, class: i ? "menor" : "" })), linea = svg("line", { x1: 0, y1: 0 }), aspa = svg("path", { class: "aspa", d: "M-7 -7L7 7M7 -7L-7 7" });
  const g = svg("g", { tabindex: 0, role: "button", "data-k": "rv-n-" + n.id,
    onkeydown: (ev) => {
      const d = { ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20] }[ev.key];
      if (d) { ev.preventDefault(); posiciones[n.id] = [lugar[n.id][0] + d[0], lugar[n.id][1] + d[1]]; guardarSitios(); pinta(); }
      else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); elegir(n.id); }
    },
    onpointerdown: (ev) => { if (ev.button) return; ev.preventDefault(); g.focus({ preventScroll: true }); g.setPointerCapture(ev.pointerId); const [x, y] = punto(ev); arrastre = { id: n.id, x, y, de: [...lugar[n.id]], movido: false }; },
    onpointermove: (ev) => { if (arrastre?.id !== n.id) return; const [x, y] = punto(ev), dx = x - arrastre.x, dy = y - arrastre.y; if (!arrastre.movido && Math.hypot(dx, dy) < 6) return; arrastre.movido = true; posiciones[n.id] = [arrastre.de[0] + dx, arrastre.de[1] + dy]; lugar[n.id] = posiciones[n.id]; colocar(hojas.get(n.id), lugar[n.id]); },
    onpointerup: () => { const a = arrastre; arrastre = null; if (!a) return; if (!a.movido) return elegir(n.id); guardarSitios(); pinta(); },
    onpointercancel: () => { arrastre = null; },
  }, svg("rect", { x: -ANCHO / 2, y: -ALTO / 2, width: ANCHO, height: ALTO, rx: 10 }), ...t);
  return { g, t, linea, aspa };
}
function colocar(x, [px, py]) { x.g.setAttribute("transform", `translate(${px} ${py})`); x.linea.setAttribute("x2", px); x.linea.setAttribute("y2", py); x.aspa.setAttribute("transform", `translate(${px / 2} ${py / 2})`); }
const elegir = (id) => { elegida = elegida === id ? null : id; pinta(); };
const octetosDe = (id) => (trafico?.flujos || []).reduce((s, f) => s + (f.de === id || f.a === id ? f.octetos : 0), 0);
function dibujar() {
  if (dibujada !== mapa.id) { dibujada = mapa.id; hojas.clear(); lineas.replaceChildren(); maquinas.replaceChildren(); }
  lugar = sitios(mapa.nodos);
  for (const [id, x] of hojas) if (!mapa.nodos.some((n) => n.id === id)) { x.g.remove(); x.linea.remove(); x.aspa.remove(); hojas.delete(id); }
  for (const n of mapa.nodos) {
    let x = hojas.get(n.id);
    if (!x) { hojas.set(n.id, x = hoja(n)); maquinas.append(x.g); lineas.append(x.linea, x.aspa); }
    const cortado = !!n.cortado && !n.examen, unido = n.unido && !cortado, o = unido && mirando ? octetosDe(n.id) : 0, ritmo = !o ? "" : o < 2000 ? " v1" : o < 50000 ? " v2" : " v3";
    x.g.setAttribute("class", "nodo" + (n.encendido ? "" : " apagado") + (cortado ? " cortado" : "") + (elegida === n.id ? " elegido" : ""));
    x.g.setAttribute("aria-label", `${n.nombre}, de ${n.dueno}. ${situacion(n)}${n.ip ? ". " + n.ip : ""}`); x.g.setAttribute("aria-pressed", String(elegida === n.id));
    x.t[0].textContent = corto(n.nombre); x.t[1].textContent = corto(n.dueno, 20); x.t[2].textContent = situacion(n);
    x.linea.setAttribute("class", "enlace" + (cortado ? " cortado" : unido ? "" : " apagado") + ritmo); x.aspa.style.display = cortado ? "" : "none";
    colocar(x, lugar[n.id]);
  }
  pasoAPaso.marcar(hojas, centro);
  centro.children[1].textContent = corto(mapa.nombre, 22); centro.children[2].textContent = mapa.rango;
  if (arrastre) return;                                // mientras se arrastra, el encuadre no se mueve
  const l = Object.values(lugar), xs = l.map((p) => p[0]), ys = l.map((p) => p[1]);
  caja = [Math.min(-100, ...xs.map((v) => v - ANCHO / 2)) - 14, Math.min(-50, ...ys.map((v) => v - ALTO / 2)) - 14, 0, 0];
  caja[2] = Math.max(100, ...xs.map((v) => v + ANCHO / 2)) + 14 - caja[0]; caja[3] = Math.max(50, ...ys.map((v) => v + ALTO / 2)) + 14 - caja[1];
  lienzo.setAttribute("viewBox", caja.join(" ")); lienzo.setAttribute("aria-label", `Mapa de la red «${mapa.nombre}»: ${mapa.nodos.length} máquinas. Pulsa una para cortar o conectar su cable; con las flechas se mueve.`);
  talla();
}
// Sin tocar el zoom, entra entero; en pantallas pequeñas no baja de lo que se puede leer y se desplaza.
function talla() {
  const hueco = marco.clientWidth || document.querySelector("main")?.clientWidth || 800;
  const z = zoom || Math.min(1, Math.max(0.6, Math.min((hueco - 4) / caja[2], (innerHeight * 0.75 - 4) / caja[3])));
  lienzo.setAttribute("width", Math.round(caja[2] * z));
  lienzo.setAttribute("height", Math.round(caja[3] * z));
}
const acercar = (f) => { zoom = Math.min(1.6, Math.max(0.35, (lienzo.getAttribute("width") / caja[2]) * f)); talla(); };

// La vista
const boton_cable = (n, k) => h("button", { class: n.cortado ? "" : "suave", "data-k": k + n.id, disabled: !n.puede, title: n.puede ? null : n.examen ? "Está en un examen" : "Lo ha cortado tu docente", "aria-label": `${n.cortado ? "Conectar" : "Cortar"} el cable de ${n.nombre}`, onclick: () => cable(n, !n.cortado) }, n.cortado ? "Conectar el cable" : "Cortar el cable");
const tamano = (x) => x < 1000 ? `${Math.round(x)} B/s` : x < 1e6 ? `${(x / 1000).toLocaleString("es-ES", { maximumFractionDigits: 1 })} kB/s` : `${(x / 1e6).toLocaleString("es-ES", { maximumFractionDigits: 1 })} MB/s`;
const TIPOS = { arp: "ARP", dhcp: "DHCP", dns: "DNS", icmp: "ICMP", tcp: "TCP", udp: "UDP", otro: "Otro" };
function tablaTrafico() {
  const nombre = (x) => x === "todos" ? "Todos los de la red" : x === "servicio" ? "Servicio de direcciones" : x === "otro" ? "Otro equipo" : mapa.nodos.find((n) => n.id === x)?.nombre || "Otro equipo";
  const l = [...(trafico?.flujos || [])].sort((a, b) => b.octetos - a.octetos).slice(0, 60);
  return h("section", { class: "caja rv-trafico", "aria-label": "Tráfico" }, h("div", { class: "fila" }, h("h2", {}, "Tráfico"), trafico?.prueba && h("span", { class: "chapa paso" }, "De prueba")),
    h("p", { class: "tenue" }, trafico?.prueba ? "Este portal usa el motor de pruebas, sin máquinas: estas cifras son inventadas para enseñar cómo se ve." : "Media de los últimos segundos. Solo se miran las cabeceras: ni el contenido ni los nombres que se buscan."),
    l.length ? cuadro(["De", "A", "Tipo", "Tramas/s", "Cantidad"], l.map((f) => [nombre(f.de), nombre(f.a), TIPOS[f.tipo] + (f.puerto ? " " + f.puerto : ""), f.tramas.toLocaleString("es-ES"), tamano(f.octetos)]))
      : h("p", {}, trafico ? "Ahora mismo no pasa nada." : "Contando…"));
}
function poner(...hijos) {
  const foco = raiz.contains(document.activeElement) ? document.activeElement.dataset.k : null, x = marco.scrollLeft, y = marco.scrollTop;
  // El panel de paso a paso no se mueve de su sitio: si no, se le cerrarían los desplegables a cada vuelta.
  const nuevos = hijos.flat().filter(Boolean), fijo = nuevos.find((n) => n.classList.contains("pp") && n.parentNode === raiz), i = nuevos.indexOf(fijo);
  if (!fijo) raiz.replaceChildren(...nuevos);
  else { for (const n of [...raiz.children]) if (n !== fijo) n.remove(); fijo.before(...nuevos.slice(0, i)); fijo.after(...nuevos.slice(i + 1)); }
  marco.scrollLeft = x; marco.scrollTop = y;
  if (foco) raiz.querySelector(`[data-k="${CSS.escape(foco)}"]`)?.focus({ preventScroll: true });
}
function pinta() {
  if (!aqui()) return;
  const error = fallo && h("p", { class: "nota mal", role: "alert" }, fallo);
  if (!pedida) return poner(error, !lista ? !fallo && h("p", { class: "cargando" }, "Cargando…") : lista.length ? h("div", { class: "rv-lista" }, lista.map((r) => h("a", { class: "caja franja c" + r.id % 6, href: "#red-viva/" + r.id, "data-k": "rv-r-" + r.id }, h("h2", {}, r.nombre + (r.clase === "personal" ? ` de ${r.de}` : "")), h("p", { class: "tenue" }, `${r.total} ${r.total === 1 ? "máquina" : "máquinas"}${r.cortados ? ` · ${r.cortados} con el cable cortado` : ""}`))))
    : vacio("Aún no hay mapas", alMenos("docente") ? "Crea una red de prácticas y conecta escritorios: aquí se verá su mapa." : "Verás el mapa de una red cuando sea tuya y todas sus máquinas también."));
  const volver = h("a", { class: "boton suave", href: "#red-viva", "data-k": "rv-volver" }, "Todas las redes");
  if (!mapa) return poner(volver, error || h("p", { class: "cargando" }, "Cargando…"));
  const tabla = forma.leer() === "tabla", n = mapa.nodos.find((x) => x.id === elegida);
  const segmento = (v, t) => h("button", { class: "suave", "data-k": "rv-" + v, "aria-pressed": String((v === "tabla") === tabla), onclick: () => { forma.poner(v); pinta(); } }, t);
  if (!tabla && mapa.nodos.length) dibujar();
  poner(
    h("div", { class: "util" }, volver, h("h2", {}, mapa.nombre), h("span", { class: "hueco" }), h("div", { class: "fila", role: "group", "aria-label": "Cómo verlo" }, segmento("mapa", "Mapa"), segmento("tabla", "Tabla")),
      h("button", { class: mirando ? "" : "suave", "data-k": "rv-mirar", "aria-pressed": String(mirando), onclick: () => { mirando = !mirando; trafico = null; hechoTrafico = 0; pinta(); vuelta(); } }, icono("ojo"), "Ver el tráfico"), pasoAPaso.boton(mapa, pinta)),
    error,
    mirando && h("p", { class: "nota guia", role: "status" }, "Mientras miras, quienes están en esta red ven un aviso con tu nombre."),
    !mirando && mapa.miran.length > 0 && h("p", { class: "nota", role: "status" }, `Mirando el tráfico: ${mapa.miran.join(", ")}.`),
    pasoAPaso.panel(),
    mapa.otros > 0 && h("p", { class: "tenue" }, `Hay ${mapa.otros} más de otros grupos, que no se enseñan.`),
    !mapa.nodos.length ? h("p", { class: "tenue" }, "No hay escritorios que enseñar en esta red.")
      : tabla ? h("div", { class: "caja" }, cuadro(["Escritorio", "De", "Dirección", "Estado", "Cable"], mapa.nodos.map((x) => [h("strong", {}, x.nombre), x.dueno, x.ip ? h("code", {}, x.ip) : "La que se ponga", situacion(x) + (x.cortado && !x.examen ? `, por ${x.cortado.por}` : ""), boton_cable(x, "rv-t-")])))
        : [h("div", { class: "fila" }, h("button", { class: "suave cuadro", "aria-label": "Alejar", "data-k": "rv-menos", onclick: () => acercar(0.8) }, "−"), h("button", { class: "suave cuadro", "aria-label": "Acercar", "data-k": "rv-mas", onclick: () => acercar(1.25) }, "+"),
          h("button", { class: "suave", "data-k": "rv-ordenar", onclick: () => { posiciones = {}; zoom = 0; guardarSitios(); pinta(); } }, "Colocar solas")), marco,
          h("section", { class: "caja rv-ficha", "aria-live": "polite" }, n ? [h("div", {}, h("h2", {}, n.nombre), h("p", { class: "tenue" }, `${n.dueno} · ${situacion(n)}${n.ip ? " · " + n.ip : ""}`), n.cortado && h("p", { class: "nota mal" }, n.examen ? "Tiene el cable cortado, pero en el examen manda el examen." : `Cortado por ${n.cortado.por}.`)), boton_cable(n, "rv-f-")] : h("p", { class: "tenue" }, "Pulsa una máquina para cortar o conectar su cable."))],
    mirando && tablaTrafico());
  if (tabla) return;
  talla();
  // La primera vez que se ve una red, con la red en medio de lo que se ve.
  if (centrada !== mapa.id && marco.clientWidth) { centrada = mapa.id; marco.scrollLeft = (marco.scrollWidth - marco.clientWidth) / 2; marco.scrollTop = (marco.scrollHeight - marco.clientHeight) / 2; }
}

ganchos.vistas.push({ id: "red-viva", titulo: "Red viva", icono: "red", rol: ROLES[0], orden: 31, get seccion() { return alMenos("docente") ? "Docencia" : ""; }, si: () => alMenos("docente") || avisos.mapas,
  ver: () => { if (idRed() !== pedida || !raiz.childElementCount) { pedida = null; lista = null; } setTimeout(() => { vuelta(); }); return [cinta("Red viva", "El mapa de tus redes de prácticas: conectar, cortar y ver el tráfico"), raiz]; } });
