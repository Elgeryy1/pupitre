// Discos de los escritorios: el repaso, dentro de «Almacenamiento» (administración), y «Cuidar el disco» en la información de
// cada escritorio (gestión y administración).
import { alMenos, api, avisar, boton, confirmar, cuadro, cuando, ganchos, h, intentar, pedir, pintar, refrescar } from "../nucleo.js";

const RESULTADOS = { bien: ["listo", "Bien"], sitio: ["paso", "Con sitio perdido"], danado: ["error", "Dañado"], nose: ["paso", "No se ha podido comprobar"] };
let sabido = null, hora = 0, pidiendo = false, reloj = 0, todos = false;
const peso = (b) => b >= 2 ** 30 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.ceil(b / 2 ** 20).toLocaleString("es-ES") + " MB";
const seEspera = (b) => b >= 2 ** 20 ? `Se espera recuperar unos ${peso(b)}.` : b >= 0 ? "Se espera recuperar muy poco o nada." : "No se sabe cuánto se recuperará: compruébalo antes.";

// El paso por el que va, con su barra.
function marcha(texto) {
  const n = /\(paso (\d+) de (\d+)\)/.exec(texto);
  return h("div", { class: "marcha", role: "status" }, h("span", {}, texto || "En cola: se hace un disco cada vez."),
    n && h("progress", { max: +n[2], value: n[1] - 1, "aria-label": texto }));
}

async function leer() {
  if (pidiendo) return;
  clearTimeout(reloj); reloj = 0; pidiendo = true;
  let dato = sabido;
  try { dato = await api("cuidado/discos"); } catch { /* se deja lo último que se sabía */ }
  const cambia = JSON.stringify(dato) !== JSON.stringify(sabido);
  sabido = dato; hora = Date.now(); pidiendo = false;
  if (cambia && location.hash === "#almacenamiento") pintar(true);
}

const mandar = (d, accion, mas = {}) => intentar(() => api(`cuidado/discos/${d.id}/${accion}`, "POST", { cual: d.cual, ...mas })).then(leer);
const nombre = (d) => d.nombre + (d.cual === 2 ? " (segundo disco)" : "");

function acciones(d) {
  if (d.pedido || d.haciendo) return marcha(d.haciendo);
  if (!["apagado", "error"].includes(d.estado)) return h("span", { class: "tenue" }, "En uso");
  const de = `«${nombre(d)}» de ${d.dueno}`, b = (texto, clase, onclick) => h("button", { class: clase, onclick, "aria-label": `${texto}: ${de}` }, texto);
  return h("div", { class: "fila" },
    b("Comprobar", "suave", () => mandar(d, "comprobar")),
    d.cual === 1 && d.resultado === "danado" && b("Reparar", "", () => confirmar("¿Reparar el disco?",
      `El disco de ${de} está dañado. Se repara una copia y, solo si queda bien, ocupa su sitio. Puede que dentro falten o salgan mal algunos archivos. El disco de ahora se guarda como punto de recuperación. Mientras tanto no se podrá abrir.`,
      "Reparar", () => mandar(d, "reparar", { confirmar: true }))),
    d.cual === 1 && d.resultado !== "danado" && b(d.resultado === "sitio" ? "Recuperar sitio" : "Compactar", "suave", () => confirmar("¿Compactar el disco?",
      `${seEspera(d.previsto)} Se prepara un disco más pequeño para ${de}, se compara con el de ahora y, solo si es igual y se gana bastante, ocupa su sitio. Mientras tanto no se podrá abrir.`,
      "Compactar", () => mandar(d, "compactar", { confirmar: true }))));
}

function repaso() {
  const a = sabido.ajustes;
  pedir("Repaso nocturno de los discos", "Va de uno en uno y solo con los escritorios parados. Si alguien quiere abrir uno, lo deja. No coincide con las copias de seguridad ni con los exámenes.", [
    ["comprobar", "Comprobar los discos", { type: "checkbox", checked: a.comprobar }],
    ["compactar", "Compactar también", { type: "checkbox", checked: a.compactar, ayuda: "Solo si se gana bastante. Necesita sitio libre." }],
    [["hora", "Empieza a las", { type: "time", value: a.hora }], ["horas", "Horas seguidas, como mucho", { type: "number", min: 1, max: 12, value: a.horas }]],
  ], "Guardar", async (v) => { await api("cuidado/discos", "POST", { ...v, horas: +v.horas }); avisar("Guardado."); await leer(); });
}

export function estadoDiscos() {
  const ocupados = sabido?.discos.some((d) => d.pedido || d.haciendo);
  if (!pidiendo && (!sabido || Date.now() - hora > 15000)) reloj ||= setTimeout(leer, 0);
  else if (ocupados) reloj ||= setTimeout(() => { if (location.hash === "#almacenamiento") leer(); else reloj = 0; }, 2000);
  if (!sabido) return null;
  const peor = { danado: 0, sitio: 1, nose: 2 };
  const lista = [...sabido.discos].sort((a, b) => (peor[a.resultado] ?? 3) - (peor[b.resultado] ?? 3));
  // Lo que pide atención se ve siempre; el resto, al pedirlo.
  const ven = todos ? lista : lista.filter((d, i) => d.resultado === "danado" || d.pedido || d.haciendo || i < 8);
  const a = sabido.ajustes, noche = [a.comprobar && "comprueba", a.compactar && "compacta"].filter(Boolean).join(" y ");
  return h("section", { class: "grupo c3" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Estado de los discos"),
    h("span", { class: "tenue" }, noche ? `Cada noche desde las ${a.hora} se ${noche}` : "Sin repaso nocturno")), boton("ajustes", "Repaso nocturno", "suave", repaso)),
  !sabido.disponible && h("p", { class: "nota mal" }, "Falta «qemu-img» en el servidor: los discos no se pueden comprobar."),
  lista.length ? cuadro(["Escritorio", "Estado", "Última comprobación", ""], ven.map((d) => {
    const [clase, texto] = RESULTADOS[d.resultado] || ["", "Sin comprobar"];
    return [h("div", {}, nombre(d), h("div", { class: "tenue" }, d.dueno)), h("div", {}, h("span", { class: "chapa " + clase }, texto), d.nota && h("div", { class: "tenue" }, d.nota)),
      d.comprobado ? cuando(d.comprobado) : "Nunca", sabido.disponible ? acciones(d) : ""];
  })) : h("p", { class: "tenue" }, "No hay discos que mirar."),
  ven.length < lista.length && h("button", { class: "suave", onclick: () => { todos = true; pintar(true); } }, `Ver los ${lista.length}`));
}

// Dentro de la información del escritorio: plegado, y solo se ofrece lo que tiene sentido ahora.
function cuidarDisco(e) {
  const caja = h("div", { class: "cuida-caja" }, h("p", { class: "cargando" }, "Cargando…")), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  let reloj = 0, antes = "";
  async function cargar() {
    clearTimeout(reloj);
    if (!det.open || !det.closest("dialog")?.open) return;
    let x;
    try { x = await api("cuidado/discos/" + e.id); } catch (f) { caja.replaceChildren(h("p", { class: "nota mal" }, f.message)); return; }
    const huella = JSON.stringify({ ...x, libre: 0 });
    reloj = setTimeout(cargar, x.pedido || x.haciendo ? 1000 : 5000);
    if (huella === antes) return;
    if (antes) refrescar();
    antes = huella; mostrar(x);
  }
  async function orden(accion, mas = {}) {
    error.hidden = true;
    try { await api(`cuidado/discos/${e.id}/${accion}`, "POST", mas); } catch (f) { error.textContent = f.message; error.hidden = false; }
    await cargar();
  }
  function mostrar(x) {
    const de = `«${e.nombre}» de ${e.dueno_nombre}`, cerrado = " Mientras tanto no se podrá abrir, copiar ni eliminar.";
    const [clase, texto] = RESULTADOS[x.resultado] || ["", "Sin comprobar"], trabajando = x.pedido || x.haciendo, parado = ["apagado", "error"].includes(x.estado);
    const b = (rotulo, clase2, onclick) => h("button", { class: clase2, onclick }, rotulo);
    caja.replaceChildren(...[
      h("p", {}, h("span", { class: "chapa " + clase }, texto), x.comprobado ? h("span", { class: "tenue" }, " " + cuando(x.comprobado)) : null),
      x.nota && h("p", { class: "tenue" }, x.nota),
      !x.disponible && h("p", { class: "nota mal" }, "Falta «qemu-img» en el servidor."),
      trabajando ? marcha(x.haciendo) : !parado ? h("p", { class: "tenue" }, "Para el escritorio para cuidar su disco.") : x.disponible && h("div", { class: "fila" },
        b("Comprobar", "suave", () => orden("comprobar")),
        x.resultado === "danado" && b("Reparar", "", () => confirmar("¿Reparar el disco?",
          `El disco de ${de} está dañado. Se repara una copia y, solo si queda bien, ocupa su sitio. Puede que dentro falten o salgan mal algunos archivos. El disco de ahora se guarda como punto de recuperación.` + cerrado,
          "Reparar", () => orden("reparar", { confirmar: true }))),
        ["bien", "sitio"].includes(x.resultado) && b("Compactar", "suave", () => confirmar("¿Compactar el disco?",
          `${seEspera(x.previsto)} Hacen falta hasta ${peso(x.sitio)} libres (hay ${peso(x.libre)}). Se prepara un disco nuevo, se compara y solo si es igual ocupa el sitio del de ${de}.` + cerrado,
          "Compactar", () => orden("compactar"))),
        x.base && x.resultado !== "danado" && b("Soltar de la plantilla", "suave", () => confirmar("¿Soltar el disco de su plantilla?",
          `El disco de ${de} dejará de depender del de «${e.plantilla_nombre}». No se recupera sitio: ocupará hasta ${peso(x.sitio_suelto)} (hay ${peso(x.libre)} libres). «Restaurar» lo devolverá a la plantilla.` + cerrado,
          "Soltar", () => orden("soltar")))),
      parado && !trabajando && ["bien", "sitio"].includes(x.resultado) && x.previsto >= 0 && h("p", { class: "tenue" }, seEspera(x.previsto).replace("Se espera", "Al compactar se espera")),
      parado && !trabajando && !x.comprobado && h("p", { class: "tenue" }, "Compruébalo para saber cuánto se puede recuperar."),
      !x.base && h("p", { class: "tenue" }, "No depende del disco de ninguna plantilla."),
    ].filter(Boolean));
  }
  const det = h("details", { class: "cuida-disco", ontoggle: cargar }, h("summary", { class: "boton suave" }, "Cuidar el disco"), error, caja);
  return det;
}
ganchos.informacion.push((e) => alMenos("gestor") && !e.temporal ? cuidarDisco(e) : null);
