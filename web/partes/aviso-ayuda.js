// Avisa a quien da clase de que alguien pide ayuda, aunque esté en otra pestaña. Lo activa cada persona, en cada navegador.
import { alMenos, avisar, datos, ganchos, h, yo } from "../nucleo.js";
const CLAVE = "aviso-ayuda", puede = () => isSecureContext && "Notification" in window;
const activo = () => puede() && Notification.permission === "granted" && localStorage.getItem(CLAVE) === String(yo?.id);
let vistas = null, de = null;              // peticiones ya conocidas, y de quién es la sesión

ganchos.datos.push(() => {
  if (!alMenos("docente") || !datos.ayudas) { vistas = null; return; }
  const antes = de === yo.id && vistas, nuevas = antes ? datos.ayudas.filter((x) => !antes.has(x.id)) : [];      // al entrar no se avisa de lo que ya estaba en la cola
  de = yo.id; vistas = new Set(datos.ayudas.map((x) => x.id));
  if (!nuevas.length || !document.hidden || !activo()) return;
  // Con la misma etiqueta, el siguiente sustituye al anterior: una clase entera no llena la pantalla de avisos.
  const n = new Notification(nuevas.length === 1 ? `${nuevas[0].nombre} pide ayuda` : `${nuevas.length} personas piden ayuda`, { body: datos.ayudas.length > nuevas.length ? `Hay ${datos.ayudas.length} en la cola.` : "Pulsa para ir al aula.", tag: "pupitre-ayuda", renotify: true, icon: "/web/icono.svg" });
  n.onclick = () => { window.focus(); location.hash = "aula"; n.close(); };
});

ganchos.cuenta.push(() => {
  if (!alMenos("docente")) return [];
  const id = "aviso-ayuda", nota = h("p", { class: "tenue", id: id + "-a", role: "status" }), marca = h("input", { type: "checkbox", id, checked: activo(), disabled: !puede(), "aria-describedby": id + "-a" });
  const explica = () => { nota.textContent = !puede() ? "Este navegador solo lo permite si Pupitre se abre con HTTPS. El número de peticiones sale siempre en el título de la pestaña."
    : Notification.permission === "denied" ? "El navegador tiene bloqueados los avisos de esta página. Permítelos en el candado de la barra de direcciones." : "Sale el nombre de la persona. Si proyectas tu pantalla, lo verá la clase."; };
  marca.addEventListener("change", async () => {
    if (!marca.checked) { localStorage.removeItem(CLAVE); return; }
    if (await Notification.requestPermission() === "granted") { localStorage.setItem(CLAVE, String(yo.id)); avisar("Te avisaremos cuando no tengas Pupitre a la vista."); } else marca.checked = false;
    explica();
  });
  explica(); return [h("div", {}, h("label", { class: "casilla" }, marca, "Avisarme cuando alguien pida ayuda"), nota)];
});
