// «?» en la barra del escritorio: se lee encima, sin salir ni cortar la pantalla. Fuera de «extras», que encoge los demás botones.
import { icono } from "../dibujos.js";
import { dialogo, fijar, h } from "../nucleo.js";
import { contenido, paginaDe, traer } from "./manual.js";

const barra = document.querySelector("header.barra"), r = new URLSearchParams(location.search).get("id") ? await fetch("/api/yo").then((x) => x.json()).catch(() => null) : null;
if (barra && r?.persona) {          // con un enlace directo no hay cuenta, ni ayuda que pedir
  fijar({ yo: r.persona });
  barra.append(h("button", { id: "manual", class: "suave", "aria-label": "Cómo se usa", title: "Cómo se usa", onclick: async () => {
    try { await traer(); } catch { return; }
    const p = paginaDe("consola"), d = dialogo(p.titulo, ...contenido(p, true), h("div", { class: "fila pie" }, h("a", { class: "boton suave", href: "/#ayuda", target: "_blank" }, "Toda la ayuda"), h("button", { onclick: () => d.close() }, "Cerrar")));
    d.classList.add("ayuda-consola");
    // Se empieza por el principio: el título tiene el foco y «Cerrar» está a mano.
    const t = d.querySelector("h2"); t.tabIndex = -1; t.after(h("button", { class: "cerrar", "aria-label": "Cerrar la ayuda", title: "Cerrar", onclick: () => d.close() }, icono("cierra")));
    t.focus(); d.scrollTop = 0;
  } }, icono("ayuda")));
}
