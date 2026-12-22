import { avisar, dialogo, h } from "../nucleo.js";
// Lo que comparten la lista de escritorios y la consola sobre los visores que son programas.
export const COMO = { navegador: "En el navegador", programa: "Programa de escritorio", rdp: "Escritorio remoto" };
// Lo último que eligió esta persona, en este equipo y para ese escritorio: abrir uno con RDP no cambia cómo se abren los demás.
export const recordar = (yo, id, v) => localStorage.setItem(`visor-${yo}-${id}`, v), ultimo = (yo, id) => localStorage.getItem(`visor-${yo}-${id}`) || "navegador";
const PASOS = {
  programa: ["Se abre con virt-viewer (Remote Viewer), gratuito para Windows y Linux. En Linux está en el paquete «virt-viewer».", "Lleva sonido, varias pantallas y tus dispositivos USB: menú «Archivo», «Selección de dispositivos USB».", "Mayús+F11 pone y quita la pantalla completa. Mayús+F12 libera el ratón."],
  rdp: ["Se abre con «Conexión a Escritorio remoto», que ya viene en Windows. En Linux, con Remmina; en Mac, tabletas y móviles, con Windows App.", "Te pedirá el usuario y la contraseña de dentro del escritorio.", "El aviso sobre el certificado es normal: lo crea el propio escritorio."],
};
export function ayudaDe(v, nombre) {
  if (localStorage.getItem("ayuda-" + v)) return document.getElementById("avisos") && avisar(`Abre «${nombre}». Vale durante un minuto y medio.`);
  const no = h("input", { type: "checkbox" }), d = dialogo("Abre el archivo descargado", h("p", {}, "Se ha descargado ", h("strong", {}, nombre), ". Ábrelo ahora: vale durante un minuto y medio y no sirve para otra persona."),
    h("ul", {}, PASOS[v].map((t) => h("li", {}, t))), h("label", { class: "casilla" }, no, "No volver a mostrar"), h("div", { class: "fila pie" }, h("button", { onclick: () => { if (no.checked) localStorage.setItem("ayuda-" + v, "1"); d.close(); } }, "Entendido")));
}
