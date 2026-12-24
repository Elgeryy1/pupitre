import { api, avisar, confirmar, cuadro, datos, descargar, dialogo, ganchos, h, yo } from "../nucleo.js";
// Capturas para Wireshark de una red de prácticas, y el aviso mientras alguien captura una red tuya.
const PROTOCOLOS = [["", "Todas"], ["arp", "ARP"], ["icmp", "ICMP (ping)"], ["tcp", "TCP"], ["udp", "UDP"], ["dhcp", "DHCP"], ["dns", "DNS"], ["ipv4", "IPv4"], ["ipv6", "IPv6"]];
const hora = (t, ms) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", second: "2-digit", ...(ms && { fractionalSecondDigits: 3 }) });
const tamano = (n) => n < 1 << 20 ? `${Math.ceil(n / 1024)} KB` : `${(n / (1 << 20)).toLocaleString("es-ES", { maximumFractionDigits: 1 })} MB`;
const deslizable = (tabla) => (tabla.tabIndex = 0, tabla); // para moverla con las flechas
const cuantas = (n) => `${n} ${n === 1 ? "trama" : "tramas"}`;

async function bajar(id) {
  try {
    const r = await fetch(`/api/capturas/${id}/archivo`);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se ha podido descargar.");
    descargar(/filename="([^"]+)"/.exec(r.headers.get("Content-Disposition"))?.[1] || "captura.pcapng", await r.blob());
  } catch (e) { avisar(e.message, true); }
}

export function capturar(red, nombre) {
  let reloj, viendo = null, filtro = "", pintado = "", ultimo = 0;
  const estado = h("p", { class: "tenue", role: "status" }), lista = h("div", { class: "cap-lista" }), tabla = h("div", { class: "cap-tramas" });
  const elegir = h("select", { id: "cap-filtro", onchange: (ev) => { filtro = ev.target.value; tramas(); } }, PROTOCOLOS.map(([v, t]) => h("option", { value: v }, t)));
  const vista = h("section", { hidden: true, "aria-label": "Últimas tramas" }, h("div", { class: "fila" }, h("label", { for: "cap-filtro" }, "Protocolo"), elegir), tabla);
  const d = dialogo(`Capturar el tráfico de «${nombre}»`,
    h("p", { class: "tenue" }, "Pulsa «Capturar», genera tráfico (un ping entre dos máquinas, por ejemplo), para y abre el archivo con Wireshark. Quien tenga una máquina en esta red ve un aviso mientras dura."),
    estado, lista, vista, h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar")));
  d.addEventListener("close", () => clearTimeout(reloj));
  const hacer = async (f) => { try { await f(); } catch (e) { avisar(e.message, true); } leer(); };
  async function tramas() {
    if (!viendo) return;
    try {
      const x = await api(`capturas/${viendo}/tramas?protocolo=${filtro}`);
      const firma = JSON.stringify([viendo, filtro, x.total, x.tramas.at(-1)?.hora]);
      if (tabla.dataset.firma === firma) return;
      tabla.dataset.firma = firma;
      tabla.replaceChildren(x.tramas.length ? deslizable(cuadro(["Hora", "Origen", "Destino", "Protocolo", "Resumen"], x.tramas.map((t) => [
        hora(t.hora, true), h("span", {}, t.origen, t.maquina && h("small", { class: "tenue" }, t.maquina)), t.destino, t.protocolo.toUpperCase(), t.resumen])))
        : h("p", { class: "tenue" }, x.total ? "Ninguna trama de ese protocolo." : "Todavía no hay tramas."),
      h("p", { class: "tenue" }, `${cuantas(x.total)} en total. Aquí se ${x.tramas.length === 1 ? "ve la última" : `ven las últimas ${x.tramas.length}`}, sin su contenido.`));
    } catch (e) { viendo = null; vista.hidden = true; avisar(e.message, true); }
  }
  function una(c) {
    const viva = !c.acabada, parar = () => hacer(() => api(`capturas/${c.id}/parar`, "POST"));
    return h("div", { class: "cap-una" }, h("div", {}, h("strong", {}, `${hora(c.desde)}${viva ? " · capturando" : ""}`),
      h("small", { class: "tenue" }, [cuantas(c.tramas), tamano(c.octetos), c.perdidas && `${cuantas(c.perdidas)} sin guardar porque no daba tiempo`, c.motivo].filter(Boolean).join(" · "))),
    h("div", { class: "fila" }, viva && h("button", { "data-k": "parar", onclick: parar }, "Parar"),
      !viva && h("button", { "data-k": "bajar" + c.id, onclick: () => bajar(c.id) }, "Descargar"),
      h("button", { class: "suave", "data-k": "ver" + c.id, "aria-pressed": viendo === c.id ? "true" : "false", onclick: () => { viendo = viendo === c.id ? null : c.id; vista.hidden = !viendo; pintado = ""; tabla.dataset.firma = ""; tramas(); leer(); } }, "Ver tramas"),
      !viva && h("button", { class: "suave", "data-k": "borrar" + c.id, onclick: () => confirmar("Borrar la captura", "No se podrá recuperar.", "Borrar", () => hacer(() => api("capturas/" + c.id, "DELETE"))) }, "Borrar")));
  }
  async function leer() {
    clearTimeout(reloj);
    if (!d.isConnected) return;
    const turno = ++ultimo;
    try {
      const x = await api(`redes/${red}/captura`);
      if (turno !== ultimo) return;
      const viva = x.capturas.find((c) => !c.acabada), firma = JSON.stringify([x, viendo]);
      const texto = viva ? `Capturando. Se para sola a las ${hora(viva.hasta)} o al llegar a ${x.megas} MB.` : x.motivo || (x.ocupada ? "Ya se está capturando esta red." : `Como mucho ${x.minutos} minutos y ${x.megas} MB. Se borran solas a las pocas horas.`);
      if (estado.textContent !== texto) estado.textContent = texto;
      if (firma !== pintado) {
        pintado = firma;
        const foco = lista.contains(document.activeElement) ? document.activeElement.dataset.k : null;
        lista.replaceChildren(...[
          !viva && x.puede && !x.ocupada && h("button", { "data-k": "empezar", onclick: (ev) => { ev.target.disabled = true; hacer(async () => { viendo = (await api(`redes/${red}/captura`, "POST")).captura.id; vista.hidden = false; }); } }, "Capturar"),
          x.otra && h("div", { class: "cap-una" }, h("p", { class: "sin-margen" }, `La está capturando ${x.otra.por} desde las ${hora(x.otra.desde)}.`), h("button", { class: "suave", "data-k": "otra", onclick: () => hacer(() => api(`capturas/${x.otra.id}/parar`, "POST")) }, "Parar la suya")),
          ...x.capturas.map(una)].filter(Boolean));
        if (foco) (lista.querySelector(`[data-k="${foco}"]`) || lista.querySelector("button"))?.focus();
      }
      await tramas();
      if (turno === ultimo) reloj = setTimeout(leer, viva || x.ocupada ? 2000 : 10000);
    } catch (e) { estado.textContent = e.message; lista.replaceChildren(); }
  }
  leer();
}

ganchos.opciones.push((e) => ["borrando", "creando"].includes(e.estado) ? [] : (e.redes || []).map((r) => [`Capturar tráfico de «${r.nombre}»`, () => capturar(r.id, r.nombre)]));
ganchos.chapas.push((e) => e.capturada ? [h("span", { class: "chapa paso", title: "Se está capturando el tráfico de una de sus redes" }, "Capturando")] : []);
ganchos.encima.push(() => {
  const redes = [...new Set(datos.escritorios.filter((e) => e.dueno === yo.id).flatMap((e) => e.capturada || []))];
  return redes.length ? [h("p", { class: "nota arriba", role: "status" }, h("strong", {}, "Se está capturando el tráfico de esta red: "), redes.map((r) => `«${r}»`).join(", "), ".")] : [];
});
