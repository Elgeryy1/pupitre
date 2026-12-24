// El mismo botón en la consola. Con un enlace directo no hay cuenta, y no sale.
import { api, fijar, h } from "../nucleo.js";
import { porQue } from "./diagnostico.js";

const id = new URLSearchParams(location.search).get("id") || "";
if (location.pathname !== "/enlace" && id) {
  api("yo").then((r) => {
    if (!r.persona) return;
    fijar({ yo: r.persona });
    document.getElementById("extras").after(h("button", { class: "suave", id: "porque", onclick: () => porQue(id, true) }, "¿No va?"));
  }).catch(() => {});
}
