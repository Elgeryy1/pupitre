import { alMenos, api, avisar, boton, cargarCentro, centro, dialogo, ganchos, h, pintar } from "../nucleo.js";
import { marca } from "../dibujos.js";
// Nombre y logotipo del centro. Se cambian en «Servidor», y antes de guardar se ven en claro y en oscuro.
const TIPOS = ["image/png", "image/jpeg", "image/webp"], TOPE = 150 * 1024;
const enBase64 = (f) => new Promise((bien, mal) => { const l = new FileReader(); l.onload = () => bien(l.result.split(",")[1]); l.onerror = () => mal(new Error("No se ha podido leer el archivo.")); l.readAsDataURL(f); });

function cambiar() {
  let elegido, url = "";                  // elegido: undefined, el que había; null, ninguno; o el archivo nuevo
  const nombre = h("input", { id: "centro-nombre", maxlength: 60, value: centro.nombre || "", autocomplete: "off", oninput: () => ver() });
  const archivo = h("input", { id: "centro-logo", type: "file", accept: TIPOS.join(","), "aria-describedby": "centro-ayuda", onchange: () => {
    const f = archivo.files[0]; error.hidden = true;
    if (f && (!TIPOS.includes(f.type) || f.size > TOPE)) { archivo.value = ""; return fallo("Elige una imagen PNG, JPG o WEBP de hasta 150 KB."); }
    poner(f || undefined);
  } });
  const vistas = h("div", { class: "centro-vistas" }), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const quitar = h("button", { type: "button", class: "suave", onclick: () => { archivo.value = ""; poner(null); } }, "Quitar el logotipo");
  const fallo = (t) => { error.textContent = t; error.hidden = false; };
  const poner = (x) => { URL.revokeObjectURL(url); url = x ? URL.createObjectURL(x) : ""; elegido = x; ver(); };
  const ver = () => {
    const n = nombre.value.trim(), de = url || (elegido === undefined && centro.logo ? `/api/centro/logo?v=${centro.logo}` : "");
    quitar.hidden = !de;
    vistas.replaceChildren(...["claro", "oscuro"].map((t) => h("figure", {}, h("div", { class: "centro-vista " + t }, h("div", { class: n ? "logo centro" : "logo" },
      de ? h("img", { class: "logo-centro", src: de, alt: n }) : marca(), n ? h("span", {}, h("strong", {}, n), h("small", {}, "Pupitre")) : "Pupitre")), h("figcaption", { class: "tenue" }, "En " + t))));
  };
  const enviar = async (datos, b) => {
    b.disabled = true; error.hidden = true;
    try { await api("centro", "POST", datos); await cargarCentro(); d.close(); avisar("Guardado."); pintar(true); } catch (e) { fallo(e.message); b.disabled = false; }
  };
  const d = dialogo("Nombre y logotipo del centro",
    h("form", { onsubmit: async (ev) => {
      ev.preventDefault();
      const datos = { nombre: nombre.value.trim() };
      try { if (elegido !== undefined) datos.logo = elegido && await enBase64(elegido); } catch (e) { return fallo(e.message); }
      enviar(datos, ev.submitter);
    } },
    h("p", { class: "tenue" }, "Se ven al entrar, en el menú y en el título de la página, también sin haber entrado."),
    h("div", {}, h("label", { for: "centro-nombre" }, "Nombre del centro"), nombre),
    h("div", {}, h("label", { for: "centro-logo" }, "Logotipo"), archivo, h("div", { class: "tenue", id: "centro-ayuda" }, "PNG, JPG o WEBP, de hasta 150 KB y 2000 píxeles de lado. SVG no.")),
    vistas, error,
    h("div", { class: "fila" }, quitar, centro.nombre && h("button", { type: "button", class: "suave", onclick: (ev) => enviar({ nombre: "", logo: null }, ev.currentTarget) }, "Volver al de Pupitre")),
    h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { type: "submit" }, "Guardar"))));
  d.addEventListener("close", () => URL.revokeObjectURL(url));
  ver();
}

ganchos.servidor.push(() => alMenos("admin") && h("section", { class: "grupo c3" }, h("div", { class: "titular" },
  h("div", {}, h("h2", {}, "Tu centro"), h("span", { class: "tenue" }, centro.nombre || "Sin nombre ni logotipo propios")), boton("servidor", "Nombre y logotipo", "suave", cambiar, { "data-k": "centro" }))));
