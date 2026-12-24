import { api, avisar, datos, dialogo, enviado, h, refrescar } from "../nucleo.js";
import { ambitos } from "./aula.js";
// Formulario para preparar un examen o cambiar uno que no ha empezado.
const RED = [["nada", "Sin red: ni internet ni redes de prácticas"], ["practicas", "Sin internet, con las redes de prácticas"], ["todo", "Con internet, como siempre"]];
const DEJA = [["portapapeles", "Copiar y pegar con el equipo de fuera"], ["archivos", "Recibir y entregar archivos desde Pupitre"], ["sonido", "Sonido"], ["usb", "Aparatos USB"], ["programa", "Abrirlo con el programa de escritorio"], ["rdp", "Abrirlo con escritorio remoto"], ["enlace", "Entrar con un enlace directo"], ["otros", "Usar sus otros escritorios"]];
const DEL_RDP = ["portapapeles", "archivos", "sonido", "usb"];         // con escritorio remoto no se pueden quitar: va cifrado
const partir = (a) => { const i = a.indexOf(":"); return { tipo: a.slice(0, i), valor: a.slice(i + 1) }; };
const dos = (n) => String(n).padStart(2, "0"), local = (d) => `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}T${dos(d.getHours())}:${dos(d.getMinutes())}`;

export function preparar(x, limite) {
  const l = ambitos(), v = x || { titulo: "", detalle: "", minutos: 55, al_acabar: "bloquear", encender: true, extra: [], permite: { red: "nada" }, plantilla: "" }, extra = new Map(v.extra.map((e) => [e.persona, e.minutos]));
  const id = (n) => ({ id: "x-" + n, name: n }), linea = (t, n, control, ayuda) => h("div", {}, h("label", { for: "x-" + n }, t), control, ayuda && h("div", { class: "tenue" }, ayuda));
  const elegir = (n, ops, valor, mas) => h("select", { ...id(n), ...mas }, ops.map(([k, t]) => h("option", { value: k, selected: k === valor }, t)));
  const ambito = h("select", { ...id("ambito"), onchange: () => { extra.clear(); gente(); } }, ["Grupos", "Despliegues"].map((g) => { const s = l.filter((a) => a[2] === g); return s.length > 0 && h("optgroup", { label: g }, s.map(([k, t]) => h("option", { value: k, selected: !!x && k === `${x.ambito.tipo}:${x.ambito.valor}` }, t))); }));
  const plantilla = h("select", { ...id("plantilla"), onchange: () => pintaExtra() }), cajaPlantilla = linea("Qué escritorios", "plantilla", plantilla), cajaExtra = h("div", { class: "extras-examen" });
  const alumnado = new Set(datos.personas.filter((p) => p.rol === "alumno").map((p) => p.id));
  const suyos = () => { const { tipo, valor } = partir(ambito.value); return datos.escritorios.filter((e) => alumnado.has(e.dueno) && (tipo === "grupo" ? e.categoria + "/" + e.grupo === valor : e.despliegue === valor)); };
  function gente() {
    const p = new Map(suyos().map((e) => [e.plantilla, e.plantilla_nombre]));
    plantilla.replaceChildren(h("option", { value: "" }, "Todos los de cada persona"), ...[...p].map(([k, t]) => h("option", { value: k, selected: k === v.plantilla }, `Solo los de «${t}»`)));
    cajaPlantilla.hidden = p.size < 2; pintaExtra();
  }
  function pintaExtra() {
    const p = new Map(suyos().filter((e) => !plantilla.value || e.plantilla === plantilla.value).map((e) => [e.dueno, e.dueno_nombre]));
    for (const k of extra.keys()) if (!p.has(k)) extra.delete(k);
    const libres = [...p].filter(([k]) => !extra.has(k)).sort((a, b) => a[1].localeCompare(b[1], "es"));
    cajaExtra.replaceChildren(...[...extra].map(([k, m]) => h("div", { class: "fila" }, h("span", { class: "hueco" }, p.get(k)), h("input", { type: "number", min: 1, max: 600, value: m, required: true, "aria-label": "Minutos de más para " + p.get(k), oninput: (ev) => extra.set(k, +ev.target.value) }), h("span", {}, "min"),
      h("button", { type: "button", class: "suave corta", "aria-label": "Quitar el tiempo extra de " + p.get(k), onclick: () => { extra.delete(k); pintaExtra(); } }, "Quitar"))));
    if (libres.length) cajaExtra.append(h("select", { "aria-label": "Dar tiempo extra a", onchange: (ev) => { extra.set(+ev.target.value, Math.max(1, Math.round((+f.elements.minutos.value || 60) / 4))); pintaExtra(); } }, h("option", { value: "" }, extra.size ? "Añadir a otra persona…" : "Nadie. Elige a quien necesite más…"), libres.map(([k, t]) => h("option", { value: k }, t))));
  }
  const texto = () => x ? "Guardar cambios" : cuando.value === "ya" ? "Empezar el examen" : "Programar";
  const cuando = elegir("cuando", [["ya", "Ahora mismo"], ["hora", "A una hora"]], x ? "hora" : "ya", { onchange: () => { cajaHora.hidden = cuando.value === "ya"; enviar.textContent = texto(); }, disabled: !!x });
  const cajaHora = linea("Día y hora", "empieza", h("input", { ...id("empieza"), "data-libre": !x, type: "datetime-local", value: local(x ? new Date(x.empieza * 1000) : new Date(Math.ceil(Date.now() / 3600000) * 3600000)) }));
  cajaHora.hidden = !x;
  const marca = {};
  for (const [k] of DEJA) marca[k] = h("input", { type: "checkbox", checked: v.permite[k], onchange: () => {
    if (k === "rdp" && marca.rdp.checked) for (const o of DEL_RDP) marca[o].checked = true; else if (DEL_RDP.includes(k) && !marca[k].checked) marca.rdp.checked = false;
  } });
  const puede = datos.grabaciones?.puede, graba = h("input", { ...id("grabar"), type: "checkbox", checked: v.grabar, disabled: !puede && !v.grabar, onchange: () => { if (graba.checked) marca.rdp.checked = marca.enlace.checked = false; } });
  for (const k of ["rdp", "enlace"]) marca[k].addEventListener("change", () => { if (marca[k].checked) graba.checked = false; });
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, texto());
  const f = h("form", { class: "prepara-examen", onsubmit: async (ev) => {
    ev.preventDefault(); enviar.disabled = true; error.hidden = true;
    const e = f.elements, ya = cuando.value === "ya";
    const cuerpo = { titulo: e.titulo.value, detalle: e.detalle.value, ambito: partir(ambito.value), plantilla: plantilla.value, minutos: +e.minutos.value, extra: [...extra].map(([persona, minutos]) => ({ persona, minutos })), empieza: ya ? null : new Date(e.empieza.value).getTime() / 1000,
      permite: { red: e.red.value, ...Object.fromEntries(DEJA.map(([k]) => [k, marca[k].checked])) }, al_acabar: e.al_acabar.value, encender: e.encender.checked, grabar: graba.checked };
    try { const r = await api("examenes" + (x ? "/" + x.id : ""), "POST", cuerpo); enviado(f); d.close(); avisar(x ? "Cambios guardados." : ya ? "El examen ha empezado." : "Examen programado."); r.avisos.forEach((t) => avisar(t)); refrescar(); } catch (err) { error.textContent = err.message; error.hidden = false; }
    enviar.disabled = false;
  } }, linea("Título", "titulo", h("input", { ...id("titulo"), required: true, maxlength: 50, autocomplete: "off", value: v.titulo })), linea("Instrucciones", "detalle", h("textarea", { ...id("detalle"), rows: 3, maxlength: 1000, value: v.detalle }), "Se ven durante todo el examen. Puedes dejarlo vacío."),
  linea("Para quién", "ambito", ambito), cajaPlantilla, h("div", { class: "dos" }, linea("Empieza", "cuando", cuando), linea("Duración en minutos", "minutos", h("input", { ...id("minutos"), type: "number", min: 1, max: 600, required: true, value: v.minutos }))), cajaHora,
  h("fieldset", {}, h("legend", {}, "Tiempo extra"), cajaExtra, h("p", { class: "tenue" }, "Cada persona solo ve su propia hora de acabar. Aquí no se pide ni se guarda el motivo.")),
  h("fieldset", {}, h("legend", {}, "Qué se permite"), linea("Red", "red", elegir("red", RED, v.permite.red)), h("div", { class: "permite" }, DEJA.map(([k, t]) => h("label", { class: "casilla" }, marca[k], t))), h("p", { class: "tenue" }, limite)),
  h("fieldset", {}, h("legend", {}, "Grabación"), h("label", { class: "casilla" }, graba, "Grabar la pantalla de cada escritorio durante el examen"), h("p", { class: "tenue" }, puede ? `Cada persona lee el aviso y lo confirma antes de entrar. Sin cámara, micrófono, sonido ni teclas. Solo la ves tú y quien administra el portal, y se borra a los ${datos.grabaciones.dias} días.` : "Para grabar hace falta instalar el paquete ffmpeg en el servidor. Díselo a quien lo administra."),
    puede && h("p", { class: "tenue" }, "Son datos personales. Antes de usarla, consúltalo con la persona delegada de protección de datos de tu centro e informa a las familias. Ayuda a revisar lo que pasó, no detecta copias.")),
  h("fieldset", {}, h("legend", {}, "Al acabar"), elegir("al_acabar", [["bloquear", "Guardar un punto, parar y bloquear"], ["parar", "Guardar un punto y parar"]], v.al_acabar, { "aria-label": "Al acabar" }), h("p", { class: "tenue" }, "Bloqueado, el alumnado no vuelve a abrirlo hasta que tú quieras. Tú sí puedes, para corregir.")),
  h("label", { class: "casilla" }, h("input", { ...id("encender"), type: "checkbox", checked: v.encender }), "Encender los escritorios al empezar"),
  error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar));
  gente();
  const d = dialogo(x ? "Cambiar el examen" : "Preparar un examen", f);
}
