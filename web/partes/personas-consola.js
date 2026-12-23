// En la consola también se ve siempre que se está mirando como otra persona.
import { apuntar, vigilar } from "./sesion.js";
const r = await fetch("/api/yo").then((x) => x.json()).catch(() => null), p = r?.persona;
if (p?.suplente) {
  const e = (t, ...hijos) => { const n = document.createElement(t); n.append(...hijos); return n; }, b = e("button", "Volver a mi cuenta"), d = e("div", e("span", "Estás viendo el escritorio como ", e("strong", p.nombre), `. Queda anotado a tu nombre, ${p.suplente}.`), b);
  d.className = "suplente"; d.setAttribute("role", "status"); document.body.prepend(d);
  b.onclick = async () => { const d = await fetch("/api/volver", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((x) => x.json()).catch(() => ({})); if (d.marca) localStorage.setItem("marca", d.marca); location.href = "/"; };
}
if (p && location.pathname === "/consola") vigilar(p.id, () => { apuntar(p.id); location.href = "/"; });
