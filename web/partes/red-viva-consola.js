// En la consola: si a este escritorio le han cortado el cable, o si alguien mira el tráfico de una de sus redes.
import { h } from "../nucleo.js";

const id = new URLSearchParams(location.search).get("id") || "", barra = document.getElementById("extras");
const sitio = h("span", { class: "rv-consola", role: "status" });
let pintado = "";
async function mirar() {
  try {
    const r = document.hidden ? null : await fetch(`/api/red-viva/escritorio/${encodeURIComponent(id)}`);
    if (r?.ok) {
      const x = await r.json(), l = [...x.cortes.map((c) => `Cable cortado en «${c.red_nombre}» por ${c.por}`), ...x.miran.map((m) => `${m.quienes.join(", ")} mira el tráfico de «${m.red_nombre}»`),
        ...(x.pasos || []).map((p) => p.grabar ? `${p.quien} graba los paquetes de «${p.red_nombre}»` : `«${p.red_nombre}» está en paso a paso: los paquetes esperan`)];
      if (JSON.stringify(l) !== pintado) { pintado = JSON.stringify(l); sitio.replaceChildren(...l.map((t) => h("span", { class: "senal viva" }, t))); }
    }
  } catch { /* la siguiente vuelta lo reintenta */ }
  setTimeout(mirar, 4000);
}
if (id && location.pathname !== "/enlace") { barra.prepend(sitio); mirar(); }
