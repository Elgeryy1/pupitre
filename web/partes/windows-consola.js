// Guía para instalar y preparar un Windows, al lado de su pantalla. Solo la ve quien puede cambiar el escritorio y mientras falte prepararlo.
const id = encodeURIComponent(new URLSearchParams(location.search).get("id") || "");
const PASOS = [["Instalar", ["El CD arranca solo la primera vez. Puede tardar un minuto.", "Elige idioma y teclado, y marca que aceptas que se borre todo: el disco está vacío.",
  "Si pide una clave y la pondrás más tarde, pulsa «No tengo clave de producto». El centro necesita su licencia.", "En la edición, elige Education o Pro. Home sale marcada y no sirve para el escritorio remoto.",
  "Los términos de la licencia los aceptas tú, en nombre del centro."]],
["Primera vez", ["Para usar una cuenta local y no la de Microsoft: «Opciones de inicio de sesión» y «Unirse a un dominio en su lugar».", "Pon una contraseña: el escritorio remoto no deja entrar sin ella."]],
["Preparar", ["En el Explorador, abre el CD «Preparar Windows» y haz doble clic en «Preparar este Windows».", "Al terminar, Pupitre lo para y lo inicia solo. Después instala tus programas y guárdalo como plantilla."]]];
const h = (e, p = {}, ...x) => { const n = document.createElement(e); for (const [k, v] of Object.entries(p)) k.startsWith("on") ? n[k] = v : n.setAttribute(k, v); n.append(...x); return n; };
const caja = h("details", { class: "win-guia", open: "" }, h("summary", {}, "Guía para instalar Windows"),
  ...PASOS.map(([t, l]) => h("section", {}, h("strong", {}, t), h("ol", {}, ...l.map((x) => h("li", {}, x))))));
let puesta = false;
async function mirar() {
  try {
    const r = await fetch(`/api/windows/${id}`);
    if (!r.ok) return;                                  // no es un Windows o no lo puede cambiar
    const w = await r.json();
    if (w.paso === "preparado") return caja.remove();
    if (!puesta) { document.querySelector("header.barra").after(caja); puesta = true; }
    setTimeout(mirar, 20000);
  } catch { setTimeout(mirar, 20000); }
}
if (id) mirar();
