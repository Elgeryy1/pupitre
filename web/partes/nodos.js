import { alMenos, api, avisar, boton, confirmar, ganchos, h, intentar, pedir, pintar } from "../nucleo.js";
// Otros servidores que solo cargan escritorios. Se gestionan en «Servidor»; el alumnado no los ve.
let x = null, variosAlmacenes = false, reloj = 0, hora = 0, probando = null;
const aqui = () => location.hash.slice(1).split("/")[0];
async function leer() {
  clearTimeout(reloj); reloj = 0;
  if (!alMenos("admin")) return;
  try {
    const antes = JSON.stringify(x); x = await api("nodos"); hora = Date.now();
    if (x.nodos.length) variosAlmacenes = (await api("almacenes"))?.almacenes?.length > 1;
    if (probando) probada();
    if (aqui() === "servidor" && JSON.stringify(x) !== antes) pintar(true);
  } catch (e) { if (!x) avisar(e.message, true); }
  if (aqui() === "servidor") reloj = setTimeout(leer, probando || x?.nodos.some((n) => n.copias.length || n.estado === "conectando") ? 1500 : 8000);
}

const ESTADO = { conectado: ["listo", "Conectado"], mantenimiento: ["paso", "En mantenimiento"], "por-confirmar": ["paso", "Falta confirmarlo"], identidad: ["error", "Ha cambiado de identidad"], "sin-conexion": ["error", "Sin conexión"], conectando: ["", "Comprobando…"] };
const gb = (mb) => (mb / 1024).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
const libres = (bytes) => Math.floor(bytes / 2 ** 30) + " GB";

function probada() {
  const n = x.nodos.find((y) => y.id === probando.id);
  if (n && n.miradas <= probando.miradas && Date.now() < probando.fin) return;
  if (n) avisar(n.miradas <= probando.miradas ? `«${n.nombre}» no ha respondido todavía.` : ["conectado", "mantenimiento"].includes(n.estado) ? `«${n.nombre}» responde.` : `«${n.nombre}»: ${n.aviso || ESTADO[n.estado][1]}`, !["conectado", "mantenimiento"].includes(n.estado));
  probando = null;
}
const probar = (n) => { probando = { id: n.id, miradas: n.miradas, fin: Date.now() + 40000 }; intentar(() => api(`nodos/${n.id}/probar`, "POST", {})).then(leer); };

const CAMPO_RAM = (valor) => ["ram", "Memoria para escritorios, en MB", { type: "number", min: 0, value: valor, ayuda: "Con 0 se usa la del propio servidor, dejando un margen para su sistema." }];
const anadir = () => pedir("Añadir un servidor", "Antes, prepáralo como se explica en «Cómo preparar un servidor».",
  [["nombre", "Nombre", { maxlength: 40, placeholder: "Por ejemplo, Aula 2" }], ["direccion", "Dirección", { placeholder: "usuario@servidor", ayuda: "Si el puerto de SSH no es el 22: usuario@servidor:puerto." }], CAMPO_RAM(0)],
  "Añadir", async (v) => { await api("nodos", "POST", { ...v, ram: +v.ram }); avisar("Añadido. Comprueba su huella y confírmalo."); leer(); });
const cambiar = (n) => pedir(`Cambiar «${n.nombre}»`, "En mantenimiento no recibe escritorios nuevos. Los que ya tiene siguen funcionando.",
  [["direccion", "Dirección (usuario@servidor:puerto)", { value: n.direccion }], ["mantenimiento", "En mantenimiento", { type: "checkbox", checked: n.mantenimiento }], CAMPO_RAM(n.ram)],
  "Guardar", async (v) => { await api("nodos/" + n.id, "POST", { direccion: v.direccion, mantenimiento: v.mantenimiento, ram: +v.ram }); leer(); });
const aceptar = (n) => confirmar(n.estado === "identidad" ? `«${n.nombre}» no es el mismo` : `Confirmar «${n.nombre}»`,
  `${n.estado === "identidad" ? "En esa dirección responde otro equipo, o se ha reinstalado. Confírmalo solo si sabes por qué. " : ""}Compara esta huella con la que ves en ese servidor: ${n.huella}`,
  "Es la misma, confirmar", () => intentar(() => api(`nodos/${n.id}/confirmar`, "POST", { huella: n.huella })).then(leer));
const quitar = (n) => confirmar(`Quitar «${n.nombre}»`, "El portal deja de usarlo. En ese servidor no se borra nada.", "Quitar", () => intentar(() => api("nodos/" + n.id, "DELETE")).then(leer));

function fila(n) {
  const [color, texto] = ESTADO[n.estado], vivo = ["conectado", "mantenimiento"].includes(n.estado);
  return h("li", { "data-id": "nodo" + n.id }, h("div", { class: "junto" }, h("strong", {}, n.nombre), h("span", { class: "chapa " + color }, texto), h("span", { class: "tenue" }, n.direccion)),
    n.aviso && h("div", {}, n.aviso), n.detalle && h("div", { class: "tenue" }, "Detalle técnico: " + n.detalle), n.copias.map((c) => h("div", { role: "status" }, `Copiando una plantilla: ${c.hecho} %`)),
    h("div", { class: "tenue" }, [vivo && `${gb(n.ram_asignada || 0)} de ${gb(n.ram || n.ram_total)} de memoria asignada`, vivo && `${libres(n.disco_libre)} libres en disco`,
      `${n.escritorios} ${n.escritorios === 1 ? "escritorio" : "escritorios"}, ${n.encendidos} en marcha`].filter(Boolean).join(" · ")),
    h("div", { class: "fila" },
      ["por-confirmar", "identidad"].includes(n.estado) && h("button", { "data-k": "nc" + n.id, "aria-label": `Confirmar ${n.nombre}`, onclick: () => aceptar(n) }, "Confirmar"),
      h("button", { class: "suave", "data-k": "np" + n.id, "aria-label": `Probar conexión con ${n.nombre}`, disabled: probando?.id === n.id, onclick: () => probar(n) }, probando?.id === n.id ? "Probando…" : "Probar conexión"),
      h("button", { class: "suave", "data-k": "nm" + n.id, "aria-label": `Cambiar ${n.nombre}`, onclick: () => cambiar(n) }, "Cambiar"),
      h("button", { class: "suave", "data-k": "nq" + n.id, "aria-label": `Quitar ${n.nombre}`, disabled: n.escritorios > 0, title: n.escritorios > 0 ? "Antes hay que eliminar sus escritorios" : null, onclick: () => quitar(n) }, "Quitar")));
}
ganchos.servidor.push(() => {
  if (!reloj && Date.now() - hora > 1000) reloj = setTimeout(leer, x ? 8000 : 0);
  if (!x) return [];
  return [h("section", { class: "grupo c2 nodos" },
    h("div", { class: "titular" }, h("div", {}, h("h2", {}, "Otros servidores"), h("span", { class: "tenue" }, "Solo cargan escritorios. Se entra siempre por este portal.")), boton("mas", "Añadir servidor", "suave", anadir)),
    x.nodos.length ? h("ul", { class: "servidores" }, x.nodos.map(fila))
      : h("p", { class: "tenue" }, "No hay ninguno: todos los escritorios van en este equipo."),
    h("div", { class: "caja" }, h("details", {}, h("summary", {}, "Cómo preparar un servidor"),
      h("p", {}, "En ese servidor, instala Pupitre y la virtualización, y ejecuta:"), h("p", {}, h("code", { class: "orden" }, "pupitre nodo preparar")),
      x.clave ? [h("p", {}, "Después añade esta línea a ~/.ssh/authorized_keys del usuario con el que se conectará el portal, con la ruta real del programa:"),
        h("p", {}, h("code", { class: "orden" }, `restrict,command="/ruta/pupitre nodo" ${x.clave}`))]
        : h("p", { class: "tenue" }, "La clave del portal aparece aquí al añadir el primer servidor."),
      h("p", { class: "tenue" }, "La huella se ve allí con: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"))))];
});

// Administración puede elegir el servidor al crear. Sin elegir, va donde haya más sitio.
ganchos.datos.push(() => { if (alMenos("admin") && aqui() !== "servidor" && Date.now() - hora > 60000) { hora = Date.now(); leer(); } });
ganchos.campos.push(() => x?.nodos.length && alMenos("admin")
  ? [["nodo", "Servidor", { opciones: [["", "El que tenga más sitio"], ["0", "Este equipo"], ...x.nodos.filter((n) => n.estado === "conectado").map((n) => [String(n.id), n.nombre])],
    ayuda: variosAlmacenes && x.nodos.some((n) => n.estado === "conectado") ? "En otro servidor el disco se guarda allí, no en el almacén elegido." : null }]] : []);
