// Estado de los discos de los escritorios, dentro de «Almacenamiento». Solo administración.
import { api, avisar, boton, confirmar, cuadro, cuando, h, intentar, pedir, pintar } from "../nucleo.js";

const RESULTADOS = { bien: ["listo", "Bien"], sitio: ["paso", "Con sitio perdido"], danado: ["error", "Dañado"], nose: ["paso", "No se ha podido comprobar"] };
let sabido = null, hora = 0, pidiendo = false, reloj = 0, todos = false;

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
  if (d.pedido || d.haciendo) return h("span", { class: "tenue", role: "status" }, d.haciendo || "En cola");
  if (!["apagado", "error"].includes(d.estado)) return h("span", { class: "tenue" }, "En uso");
  const de = `«${nombre(d)}» de ${d.dueno}`, b = (texto, clase, onclick) => h("button", { class: clase, onclick, "aria-label": `${texto}: ${de}` }, texto);
  return h("div", { class: "fila" },
    b("Comprobar", "suave", () => mandar(d, "comprobar")),
    d.cual === 1 && d.resultado === "danado" && b("Reparar", "", () => confirmar("¿Reparar el disco?",
      `El disco de ${de} está dañado. Se repara una copia y, solo si queda bien, ocupa su sitio. Puede que dentro falten o salgan mal algunos archivos. El disco de ahora se guarda como punto de recuperación. Mientras tanto no se podrá abrir.`,
      "Reparar", () => mandar(d, "reparar", { confirmar: true }))),
    d.cual === 1 && d.resultado !== "danado" && b(d.resultado === "sitio" ? "Recuperar sitio" : "Compactar", "suave", () => confirmar("¿Compactar el disco?",
      `Se prepara un disco más pequeño para ${de}, se compara con el de ahora y, solo si es igual y se gana bastante, ocupa su sitio. Mientras tanto no se podrá abrir.`,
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
