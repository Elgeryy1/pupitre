import { alMenos, api, avisar, boton, cinta, compartir, cuadro, datos, dialogo, ganchos, h, intentar, menuDe, pedir, pintar, refrescar, vacio, yo } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { grupos, reservar, saltar } from "./recursos-reservas.js";
import { pedirTopes } from "./recursos-servidor.js";
import { confirmarBorrado } from "./efecto.js";
import { capturar } from "./captura.js";
import { apartadoCentro, camposCentro, chapasCentro, compartirCentro, delCentro } from "./redes-centro.js";
// Redes de prácticas y lo que cada escritorio enseña de sus recursos.
let redes = null;
const leer = async () => { try { redes = await api("redes"); pintar(true); } catch (e) { avisar(e.message, true); } };
const cuantos = (n) => `${n} ${n === 1 ? "escritorio" : "escritorios"}`, hora = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
const choca = (r) => { if (r.aviso) avisar(r.aviso, true); };
const despues = (r) => { choca(r); avisar(!r.hechos ? "Ya estaban todos conectados." : `${cuantos(r.hechos)} ${r.hechos === 1 ? "conectado" : "conectados"}.${r.marcha ? " Los que están en marcha la tendrán cuando se paren y se vuelvan a iniciar." : ""}`); };

const camposRed = (r = {}) => [["nombre", "Nombre", { maxlength: 40, value: r.nombre || "", placeholder: "Por ejemplo, Cliente y servidor" }], ...(r.id ? [] : [["grupo", "Grupo", { opciones: grupos().map(([k, t]) => [k, t]) }]]),
  ["rango", "Rango de direcciones", { required: false, value: r.rango || "", placeholder: "Automático", ayuda: "Por ejemplo, 192.168.10.0/24. Las direcciones bajas quedan libres para ponerlas a mano." }],
  ["dhcp", "Dar direcciones automáticamente", { type: "checkbox", checked: r.dhcp !== false }], ["falsear", "Permitir cambiar la dirección MAC, para prácticas de seguridad o de puentes", { type: "checkbox", checked: !!r.falsear }],
  ...(r.clase === "personal" ? [] : [["proteger", h("span", {}, "Proteger las direcciones automáticas", h("small", { class: "tenue" }, "Nadie puede usar la de otro escritorio ni repartir direcciones por su cuenta. Quítalo para practicar la suplantación. Si van a montar su propio servidor DHCP, quita también las direcciones automáticas. Las puestas a mano, los enrutadores y las máquinas virtuales funcionan igual.")), { type: "checkbox", checked: r.id ? r.proteger : true }]]),
  ...(r.id ? [] : [["todos", "Conectar ya todos los escritorios del grupo", { type: "checkbox", checked: true }]])];
function nuevaRed() {
  if (!grupos().length) return avisar("Primero prepara una clase: las redes se crean para un grupo.", true);
  pedir("Nueva red de prácticas", "Los escritorios conectados se ven entre ellos y con nadie más: ni con la red del centro, ni con el servidor, ni con otras redes.", camposRed(), "Crear red", async (v) => {
    const [categoria, ...g] = v.grupo.split("/"), r = await api("redes", "POST", { ...v, categoria, grupo: g.join("/") });
    if (v.todos) despues(await api(`redes/${r.id}/conectar`, "POST", { grupo: v.grupo })); leer();
  });
}
const elegirGrupo = (titulo, texto, boton, ruta) => pedir(titulo, texto, [["grupo", "Grupo", { opciones: grupos().map(([k, t, n]) => [k, `${t}, ${cuantos(n)}`]) }]], boton, async (v) => { despues(await api(ruta, "POST", v)); leer(); });
function tarjetaRed(r, n) {
  const centro = r.clase === "centro", editar = () => pedir("Editar la red", !r.puente && "Si cambias el rango, las direcciones nuevas llegan al renovar o reiniciar el escritorio.", centro ? [...camposCentro(r), ...(r.puente ? [] : camposRed({ ...r, clase: "grupo" }).slice(1))] : camposRed(r), "Guardar", async (v) => { choca(await api("redes/" + r.id, "POST", { ...v, rango: v.rango || r.rango })); leer(); });
  const quitar = (e) => intentar(() => api(`redes/${r.id}/conectar`, "POST", { escritorios: [e.id], quitar: true }), "Desconectado.").then(leer);
  return h("section", { class: "caja franja red-p c" + n % 6 }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, r.nombre + (r.clase === "personal" ? ` de ${r.de}` : "")), centro && r.detalle && h("p", { class: "tenue" }, r.detalle), h("div", { class: "fila" }, centro && chapasCentro(r), r.grupo && h("span", { class: "chapa" }, r.grupo), !r.puente && [h("code", {}, r.rango), h("span", { class: "tenue" }, r.dhcp ? "Direcciones automáticas" : "Direcciones a mano")], r.falsear && h("span", { class: "chapa paso" }, "MAC libre"), r.clase === "grupo" && r.dhcp && !r.proteger && h("span", { class: "chapa paso", title: "Un escritorio puede hacerse pasar por otro. Se cambia en «Editar»." }, "Sin proteger"))),
    r.mia && !r.puente && h("a", { class: "boton suave", href: "#red-viva/" + r.id }, "Mapa"),
    !r.puente && h("button", { class: "suave", "aria-label": `Capturar el tráfico de «${r.nombre}»`, onclick: () => capturar(r.id, r.nombre) }, "Capturar"),
    (r.mia && r.clase === "grupo" || centro && grupos().length > 0) && boton("mas", "Conectar un grupo", "suave", () => elegirGrupo(`Conectar a «${r.nombre}»`, "Se añade esta red a todos los escritorios del grupo.", "Conectar", `redes/${r.id}/conectar`)),
    r.mia && menuDe("red" + r.id, [["Editar", editar],
      r.clase === "grupo" && ["Compartir", () => compartir(`Quién puede usar «${r.nombre}»`, r.compartida, async (con) => { await api(`redes/${r.id}/compartir`, "POST", { con }); leer(); })],
      centro && ["Compartir", () => compartirCentro(r, leer)],
      ["Eliminar", () => confirmarBorrado(`Eliminar «${r.nombre}»`, "redes/" + r.id, {}, [`Se desconecta de ${cuantos(r.total)}. Los escritorios no se borran.`, "Los escritorios no se borran."], "Eliminar", async (ruta) => { await api(ruta, "DELETE"); avisar("Red eliminada."); await leer(); }), 1]].filter(Boolean))),
  r.escritorios.length ? cuadro(["Escritorio", "De", "Dirección", "Estado", ""], r.escritorios.map((e) => [h("strong", {}, e.nombre), e.dueno, e.ip ? h("code", {}, e.ip) : r.puente ? "La que le dé esa red" : "La que se ponga", h("span", { class: "chapa" + (e.unido ? " listo" : "") }, e.unido ? "Conectado" : ["listo", "arrancando"].includes(e.estado) ? "Al volver a iniciarlo" : "Parado"),
    h("td", { class: "fin" }, (r.mia || centro) && h("button", { class: "suave", onclick: () => quitar(e) }, "Quitar"))])) : h("p", { class: "tenue" }, r.total ? "Los conectados son de otros grupos." : "Aún no hay escritorios conectados."));
}
function verRedes() {
  if (!redes) { leer(); return [h("p", { class: "cargando" }, "Cargando…")]; }
  const personales = () => elegirGrupo("Una red personal para cada persona", "Los escritorios de una misma persona se ven entre ellos, y nadie más. Sirve si cada cual monta su cliente y su servidor.", "Dar redes personales", "redes-personales");
  const practicas = redes.filter((r) => r.clase !== "centro");
  return [cinta("Redes de prácticas", "Redes cerradas para que los escritorios de una clase se vean entre ellos"), h("div", { class: "util" }, h("p", { class: "tenue" }, "No tocan la red del centro."), h("span", { class: "hueco" }), grupos().length > 0 && boton("personas", "Redes personales", "suave", personales), boton("mas", "Nueva red", null, nuevaRed)),
    practicas.length ? h("div", { class: "redes-p" }, practicas.map(tarjetaRed)) : vacio("Monta un cliente y un servidor", "Crea una red para tu grupo y conecta sus escritorios. Seguirán teniendo internet aparte, si lo tenían.", h("div", { class: "fila centro" }, boton("mas", "Nueva red", null, nuevaRed))), ...apartadoCentro(redes.filter((r) => r.clase === "centro").map(tarjetaRed), leer)];
}

// Redes de un escritorio, en orden: la primera es la primera tarjeta que ve el sistema.
async function redesDe(e) {
  let x; try { x = await api("recursos/escritorio/" + e.id); } catch (err) { return avisar(err.message, true); }
  const todas = [{ id: 0, nombre: "Internet", detalle: "Sin acceso a la red del centro" }, ...x.redes.map((r) => ({ ...r, detalle: r.clase === "centro" ? (r.detalle || "Red del centro") + (r.puente ? ". Para quitarla, para antes el escritorio" : "") : r.clase === "personal" ? "Solo para los escritorios de esta persona" : "Red de prácticas" }))];
  if (!x.personal) todas.push({ id: "personal", nombre: "Red personal", detalle: "Solo para los escritorios de esta persona" });
  for (const t of x.tarjetas) if (!todas.some((r) => r.id === t.red)) todas.push({ id: t.red, nombre: t.nombre, detalle: t.clase === "centro" ? "Red del centro" : "Red de prácticas" });
  let puestas = x.tarjetas.map((t) => t.red), ip = null;
  const cuerpo = h("div", { class: "orden-redes" }), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const mover = (id, d) => { const i = puestas.indexOf(id); [puestas[i], puestas[i + d]] = [puestas[i + d], puestas[i]]; pinta(id); };
  function pinta(foco) {
    const en = puestas.map((id) => todas.find((r) => r.id === id)), fuera = todas.filter((r) => !puestas.includes(r.id));
    const una = (r, i) => { const t = x.tarjetas.find((y) => y.red === r.id), bloqueada = r.id === 0 && x.fijo; return h("div", { class: "una-red" }, h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: i >= 0, disabled: bloqueada, "data-r": r.id, onchange: () => { puestas = i >= 0 ? puestas.filter((y) => y !== r.id) : [...puestas, r.id]; pinta(r.id); } }),
      h("span", {}, h("strong", {}, r.nombre), h("small", { class: "tenue" }, t?.ip ? `${t.ip} · ${t.mac}` : t?.mac || r.detalle), r.id === 0 && ip && h("small", { class: "tenue" }, ip.length ? [h("code", {}, ip.join(", ")), " · Dirección interna: desde fuera no se llega con ella"] : "Ahora no se puede saber su dirección"), t?.sin_permiso && h("small", { class: "tenue" }, "Ya no se comparte con su dueño: al iniciarlo se quitará"), t && r.id !== 0 && x.marcha && !t.unida && h("small", { class: "tenue" }, "Se conecta al volver a iniciarlo"), t?.cortada && h("small", { class: "tenue" }, h("strong", {}, "Cable cortado. "), h("a", { href: "#red-viva/" + r.id }, "Verlo en el mapa")))),
    i >= 0 && puestas.length > 1 && h("div", { class: "fila" }, h("button", { class: "suave cuadro sube", "aria-label": `Subir ${r.nombre}`, disabled: i === 0, onclick: () => mover(r.id, -1) }, icono("baja")), h("button", { class: "suave cuadro", "aria-label": `Bajar ${r.nombre}`, disabled: i === puestas.length - 1, onclick: () => mover(r.id, 1) }, icono("baja")))); };
    cuerpo.replaceChildren(...en.map(una), ...fuera.map((r) => una(r, -1)));
    if (foco !== undefined) cuerpo.querySelector(`[data-r="${foco}"]`)?.focus();
  }
  pinta();
  const d = dialogo(`Redes de «${e.nombre}»`, h("p", { class: "tenue" }, "La primera de la lista es la primera tarjeta de red del escritorio. Quitar una red la corta al momento; añadirla cuenta desde el siguiente inicio."), x.fijo && h("p", { class: "nota guia" }, "Si tiene internet o no lo decide quien te dio el escritorio."), x.choque && h("p", { class: "nota mal" }, x.choque), cuerpo, error,
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { onclick: async (ev) => {
      ev.target.disabled = true; try { choca(await api(`recursos/escritorio/${e.id}/redes`, "POST", { redes: puestas })); d.close(); avisar("Redes guardadas."); refrescar(); if (redes) leer(); } catch (err) { error.textContent = err.message; error.hidden = false; ev.target.disabled = false; }
    } }, "Guardar")));
  // Solo la dice el propio escritorio: se le pregunta aparte, para no hacer esperar al cuadro.
  if (x.marcha && x.tarjetas.some((t) => t.red === 0)) api(`recursos/escritorio/${e.id}/ip`).then((r) => { if (d.open) { ip = r.ip; pinta(cuerpo.contains(document.activeElement) ? +document.activeElement.dataset.r : undefined); } }, () => {});
}
const marcables = () => datos.reservables.filter((r) => r.id !== "memoria");
function usosDe(e) {
  const l = [...marcables(), ...e.recursos.filter((r) => !marcables().some((x) => x.id === r.id))], nombre = (r) => r.id === "tarjeta" ? "Necesita gráfica" : r.nombre, marcas = l.map((r) => [r.id, h("input", { type: "checkbox", checked: e.recursos.some((x) => x.id === r.id) })]);
  const d = dialogo(`Recursos de «${e.nombre}»`, h("p", { class: "tenue" }, "Lo que marques pasa a hacer falta para iniciarlo. Cuenta desde el siguiente inicio."), l.map((r, i) => h("label", { class: "casilla" }, marcas[i][1], nombre(r))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { onclick: () => { d.close(); intentar(() => api(`recursos/escritorio/${e.id}/usos`, "POST", { usos: marcas.filter(([, i]) => i.checked).map(([id]) => id) }), "Recursos guardados."); } }, "Guardar")));
}
async function topesDe(e) {
  let x; try { x = await api("recursos/escritorio/" + e.id); } catch (err) { return avisar(err.message, true); }
  pedirTopes(`Límites de «${e.nombre}»`, yo.rol === "admin" ? "Deja un hueco vacío para usar los de su categoría, o pon 0 para no limitar." : "Puedes bajarlos. Deja un hueco vacío para usar los de su categoría.", Object.fromEntries(Object.entries(x.limites).filter(([k, v]) => v !== x.heredados[k])), x.heredados, (limites) => api(`recursos/escritorio/${e.id}/limites`, "POST", { limites }));
}

ganchos.vistas.push({ id: "redes", titulo: "Redes de prácticas", icono: "enlace", rol: "docente", seccion: "Docencia", orden: 30, ver: verRedes, al_entrar: () => { redes = null; } });
ganchos.opciones.push((e) => ["borrando", "creando"].includes(e.estado) || e.limitado ? [] : [["Redes", () => redesDe(e)], (marcables().length > 0 || e.recursos.length > 0) && ["Recursos reservables", () => usosDe(e)],
  datos.reservables.length > 0 && (alMenos("docente") || e.recursos.length > 0) && ["Reservar", () => reservar({ escritorio: e.id, recurso: e.recursos[0]?.id || datos.reservables[0].id })], alMenos("docente") && ["Límites de velocidad", () => topesDe(e)]].filter(Boolean));
ganchos.chapas.push((e) => [e.fin && ["listo", "arrancando"].includes(e.estado) && h("span", { class: "chapa paso", title: "Se parará solo a esa hora" }, `Hasta las ${hora(e.fin.hora)}`), e.recursos.some((r) => r.id === "grafica") && h("span", { class: "chapa", title: "Aceleración 3D" }, "3D"), e.recursos.some((r) => r.id === "tarjeta") && h("span", { class: "chapa", title: "Necesita una tarjeta gráfica entera" }, "Gráfica")].filter(Boolean));
ganchos.informacion.push((e) => [e.redes.length > 0 && h("p", { class: "fila" }, h("strong", {}, "Redes"), e.redes.map((r) => h("span", { class: "ficha" }, icono("enlace"), r.nombre))), e.recursos.length > 0 && h("p", { class: "fila" }, h("strong", {}, "Con reserva"), e.recursos.map((r) => h("span", { class: "ficha" }, icono("reserva"), r.nombre)))].filter(Boolean));
ganchos.campos.push(() => [["red_practicas", delCentro().length ? "Otra red" : "Red de prácticas", { opciones: [...(datos.redes_plantillas ? [["", "La de la plantilla, si tiene"], ["ninguna", "Ninguna"]] : [["", "Ninguna"]]), ["personal", "La personal de cada persona"], ...datos.redes_usables.map((r) => [String(r.id), r.nombre])] }], ...(marcables().length ? [["recurso", "Recurso con reserva", { opciones: [["", "Ninguno"], ...marcables().map((r) => [r.id, r.nombre])] }]] : [])]);
const PORQUE = { reserva: "termina la reserva", horario: "acaba el horario", sitio: "empieza una clase que necesita la memoria", grafica: "otra persona tiene reservada la gráfica" };
ganchos.encima.push(() => {
  const mios = datos.escritorios.filter((e) => e.dueno === yo.id && e.fin && e.estado === "listo"), h1 = new Map();
  for (const e of datos.escritorios) if (e.fin?.horario) h1.set(e.fin.horario, [e.fin.hora, (h1.get(e.fin.horario)?.[1] || 0) + 1]);
  return [...datos.recados.map((r) => h("p", { class: "nota recado", role: "status" }, h("span", {}, r.texto), h("button", { class: "limpio", "aria-label": "Quitar el aviso", onclick: () => intentar(() => api("recados/" + r.id, "DELETE")) }, icono("cierra")))),
    ...mios.map((e) => h("p", { class: "nota" }, `«${e.nombre}» se parará a las ${hora(e.fin.hora)}: ${PORQUE[e.fin.por]}. Guarda tu trabajo.`)),
    ...[...h1].map(([id, [t, n]]) => h("p", { class: "nota recado" }, h("span", {}, `A las ${hora(t)} se ${n === 1 ? "parará 1 escritorio" : `pararán ${n} escritorios`} por horario.`), h("button", { class: "suave", onclick: () => saltar(id) }, "Hoy no")))];
});
