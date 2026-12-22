// Paso entre Pupitre y la web de un escritorio. La dirección se puede guardar o repartir: el permiso se comprueba aquí cada vez.
import { api, h, puerta } from "./nucleo.js";

const q = new URLSearchParams(location.search), id = q.get("id") || "", puerto = +(q.get("puerto") || 0), SABIDO = "webs-avisado";
document.documentElement.dataset.tema = localStorage.getItem("tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
const caja = (titulo, texto, ...nodos) => puerta(titulo, texto, h("div", { class: "apila" }, nodos));

async function abrir() {
  try { const r = await api(`entradas/${encodeURIComponent(id)}/web`, "POST", { puerto }); location.replace(r.url); } catch (e) {
    caja("No se puede ver esta web", e.message, h("button", { onclick: () => { caja("Un momento", "Probando otra vez…"); abrir(); } }, "Volver a probar"), h("a", { class: "boton suave", href: "/" }, "Ir a Pupitre"));
  }
}
try {
  const { persona } = await api("yo");
  if (!persona || persona.cambiar) caja("Entra en Pupitre", "Para ver esta web hace falta tu cuenta. Entra y vuelve a abrir este enlace.", h("a", { class: "boton", href: "/" }, "Entrar"));
  else {
    const x = await api("entradas/" + encodeURIComponent(id));
    if (x.propio || localStorage.getItem(SABIDO)) await abrir();
    else {
      const no = h("input", { type: "checkbox" });
      caja(`La web de ${x.persona}`, "La ha hecho una persona, no Pupitre. Si te pide una contraseña, no pongas la de Pupitre ni la de tu correo.",
        h("label", { class: "casilla" }, no, "No volver a avisar"), h("button", { id: "ver", onclick: () => { if (no.checked) localStorage.setItem(SABIDO, "1"); abrir(); } }, "Ver la web"));
      document.getElementById("ver")?.focus();
    }
  }
} catch (e) { caja("No se puede ver esta web", e.message, h("a", { class: "boton", href: "/" }, "Ir a Pupitre")); }
