import { alMenos, api, avisar, confirmar, ganchos, h, intentar, pedir, pintar } from "../nucleo.js";
// El almacén de paquetes, dentro de «Servidor». El servidor decide todo; aquí solo se enseña y se cambia.
let x = null, hora = 0, leyendo = false;
async function leer() {
  if (leyendo || !alMenos("admin")) return;
  leyendo = true;
  try { const antes = JSON.stringify(x); x = await api("almacen-paquetes"); if (JSON.stringify(x) !== antes) pintar(true); } catch (e) { avisar(e.message, true); }
  hora = Date.now(); leyendo = false;
}
const tam = (n) => (n >= 2 ** 30 ? [n / 2 ** 30, " GB"] : [n / 2 ** 20, " MB"]).reduce((v, u) => v.toLocaleString("es-ES", { maximumFractionDigits: 1 }) + u);
const guardar = async (v) => { await api("almacen-paquetes", "POST", v); avisar("Guardado."); await leer(); };
function cambiar() {
  pedir("Almacén de paquetes", "Los escritorios Debian y Ubuntu con internet bajan sus paquetes por el servidor, que se los guarda para los demás. No da internet a los que no la tienen. Mientras esté puesto, los repositorios de la lista que vayan por https pasan a http; la firma de los paquetes se sigue comprobando en cada escritorio.",
    [["activo", "Usar el almacén", { type: "checkbox", checked: x.activo }], ["tope_gb", "Disco como mucho (GB)", { type: "number", min: 1, max: 500, value: x.tope_gb, ayuda: "Al llegar, se borra lo que hace más que no se pide." }],
      ["sitios", "Repositorios, uno por línea", { filas: 6 }]],
    "Guardar", (v) => guardar({ activo: v.activo, tope_gb: +v.tope_gb, sitios: v.sitios.split(/\s+/).filter(Boolean) }));
  document.getElementById("c-sitios").value = x.sitios.join("\n");
}
ganchos.servidor.push(() => {
  if (Date.now() - hora > 5000) setTimeout(leer, 0);
  if (!x) return [];
  return [h("section", { class: "grupo c4" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Almacén de paquetes"), h("span", { class: "tenue" }, x.activo ? "Lo ya bajado no se vuelve a bajar de internet" : "Desactivado")),
    x.archivos > 0 && h("button", { class: "suave", onclick: () => confirmar("Vaciar el almacén", "Se borran los paquetes guardados. Se volverán a bajar de internet cuando alguien los pida.", "Vaciar", () => intentar(() => api("almacen-paquetes/vaciar", "POST")).then(leer)) }, "Vaciar"),
    h("button", { class: "suave", onclick: cambiar }, "Cambiar")),
  x.activo && !x.abierta && h("p", { class: "nota mal", role: "status" }, "Aún no está en marcha. Si no cambia en un minuto, mira el registro del servicio. Mientras, los escritorios bajan directamente de internet."),
  h("div", { class: "caja" }, h("dl", { class: "ficha-s" }, [["Guardado", `${tam(x.ocupado)} de ${x.tope_gb} GB (${x.archivos} archivos)`], ["Bajado de internet", tam(x.de_fuera)], ["Entregado a los escritorios", tam(x.servidos)]]
    .map(([k, t]) => h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, t)))),
  h("p", { class: "tenue" }, "Las cifras de internet y entregado cuentan desde que se puso en marcha el portal.")))];
});
