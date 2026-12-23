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
  } }, icono("ayuda")));
}
