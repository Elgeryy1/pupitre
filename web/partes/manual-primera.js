// La primera vez: una bienvenida según quién entra, la primera clase en tres pasos y lo que falta para dejar listo el portal.
import { alMenos, api, avisar, boton, campo, credenciales, datos, dialogo, ganchos, gb, h, pintar, refrescar, yo } from "../nucleo.js";

const cuantas = (n) => `${n} ${n === 1 ? "persona" : "personas"}`;
const cerrar = async () => { try { await api("manual/bienvenida", "POST"); await refrescar(); } catch (e) { avisar(e.message, true); } };
const quitar = () => h("button", { class: "suave", "data-k": "quita-bienvenida", onclick: cerrar }, "Quitar este mensaje");

export function bienvenida() {
  // Quien administra tiene la lista entera en «Inicio»: en «Escritorios» basta con decir dónde está.
  if (yo.rol === "admin") return [h("section", { class: "caja bienvenida", "aria-label": "Bienvenida" }, h("p", { class: "hueco" }, "Para saber por dónde empezar, mira «Inicio»."), h("div", { class: "fila" }, h("a", { class: "boton suave", href: "#portada" }, "Ir a Inicio"), quitar()))];
  const nombre = yo.nombre.split(" ")[0], mio = datos.escritorios.find((e) => e.dueno === yo.id);
  if (alMenos("docente")) return [h("section", { class: "caja bienvenida", "aria-labelledby": "bienvenida" }, h("div", { class: "hueco" }, h("h2", { id: "bienvenida" }, `Hola, ${nombre}. Empieza por tu primera clase`), h("p", {}, "Cada persona tendrá su propio ordenador, que se abre desde el navegador. Son tres pasos y lo demás ya está elegido.")),
    h("div", { class: "fila" }, boton("clase", "Preparar mi primera clase", null, primeraClase), quitar()))];
  return [h("section", { class: "caja bienvenida", "aria-label": "Bienvenida" }, h("p", { class: "hueco" }, `Hola, ${nombre}. `, !mio ? "Aquí aparecerá tu ordenador de clase cuando te lo preparen." : mio.estado === "listo" ? "Este es tu ordenador de clase: pulsa «Abrir»." : "Este es tu ordenador de clase: pulsa «Iniciar» y, cuando esté en marcha, «Abrir»."), quitar())];
}

// Mi primera clase: a quién, con qué y empezar
export function primeraClase() {
  const grupos = [...datos.personas.filter((p) => p.rol === "alumno" && p.grupo).reduce((m, p) => m.set(p.categoria + "/" + p.grupo, [...(m.get(p.categoria + "/" + p.grupo) || []), p]), new Map())].sort((a, b) => a[1][0].grupo.localeCompare(b[1][0].grupo, "es", { numeric: true }));
  const modelos = datos.plantillas.filter((p) => p.estado === "lista" && p.activa), v = { quien: grupos[0]?.[0] || "", grupo: "", lista: "", modelo: modelos[0]?.id };
  const titulo = h("h3", { tabindex: "-1" }), cuerpo = h("div"), error = h("p", { class: "nota mal", role: "alert", hidden: true }), atras = h("button", { type: "button", class: "suave" }), sigue = h("button", { type: "submit" });
  const nombres = () => [...new Set(v.lista.split("\n").map((x) => x.trim()).filter(Boolean))], suyos = () => grupos.find(([k]) => k === v.quien)?.[1], cuantos = () => suyos()?.length ?? nombres().length, grupo = () => suyos()?.[0].grupo ?? v.grupo;
  const varias = datos.categorias.length > 1, opcion = (nombre, valor, actual, t, sub, alElegir) => h("label", { class: "opcion" }, h("input", { type: "radio", name: nombre, value: valor, checked: valor === actual, onchange: () => alElegir(valor) }), h("span", {}, h("strong", {}, t), sub && h("small", {}, sub)));
  let paso = 0, encender = true;
  const PASOS = [
    ["¿A quién?", () => {
      const cuenta = h("p", { class: "tenue", role: "status" }), contar = () => { cuenta.textContent = nombres().length ? cuantas(nombres().length) + "." : ""; };
      const nuevo = h("div", {}, campo(["grupo", "Nombre del grupo", { maxlength: 30, placeholder: "Por ejemplo, 1A", value: v.grupo }]), campo(["lista", "Alumnado, un nombre por línea", { filas: 6 }]), cuenta);
      nuevo.querySelector("textarea").value = v.lista;
      nuevo.addEventListener("input", (ev) => { v[ev.target.name] = ev.target.value; contar(); });
      const elegir = (x) => { v.quien = x; nuevo.hidden = !!x; for (const c of nuevo.querySelectorAll("input,textarea")) c.required = !x; };
      elegir(v.quien); contar();
      return [grupos.length > 0 && h("fieldset", { class: "elige-uno" }, h("legend", {}, "Grupo"), grupos.map(([k, l]) => opcion("quien", k, v.quien, l[0].grupo, cuantas(l.length) + (varias ? ` · ${datos.categorias.find((c) => c.id === l[0].categoria)?.nombre || ""}` : ""), elegir)), opcion("quien", "", v.quien, "Un grupo nuevo", "Escribe los nombres y Pupitre crea sus cuentas", elegir)), nuevo];
    }],
    ["¿Con qué ordenador?", () => modelos.length ? [h("p", { class: "tenue" }, "Cada persona recibe una copia del que elijas. Lo que haga en la suya no toca las demás."),
      h("fieldset", { class: "elige-uno" }, h("legend", {}, "Ordenador"), modelos.map((m) => opcion("modelo", m.id, v.modelo, m.nombre, m.detalle, (x) => { v.modelo = x; })))]
      : h("p", { class: "nota" }, "Todavía no hay ningún ordenador preparado para repartir. Pídeselo a quien administra el portal.")],
    ["Empezar", () => {
      const n = cuantos(), libre = datos.recursos.ram_max - datos.recursos.ram_uso;
      // Lo normal es 2 GB. Si así no caben todos encendidos, un poco menos cada uno.
      v.ram = [2048, 1536, 1024].find((r) => n * r <= libre) || 2048; const caben = Math.floor(libre / v.ram); encender = n <= caben;
      return [h("dl", {}, [["Para", `${grupo()}, ${cuantas(n)}`], ["Ordenador", modelos.find((m) => m.id === v.modelo).nombre], ["Cada uno", `${gb(v.ram)} de memoria, con internet`]].map(([a, b]) => h("div", { class: "dato" }, h("dt", {}, a), h("dd", {}, b)))),
        h("label", { class: "casilla" }, h("input", { type: "checkbox", checked: encender, onchange: (ev) => { encender = ev.target.checked; } }), "Encenderlos ahora"),
        n > caben && h("p", { class: "nota" }, `Ahora mismo ${caben === 1 ? "cabe 1 encendido" : `caben ${caben} encendidos`} a la vez en el servidor. Se crearán todos y cada persona encenderá el suyo al entrar, mientras quede sitio.`)];
    }]];
  function pinta() {
    titulo.textContent = `${paso + 1} de 3. ${PASOS[paso][0]}`; cuerpo.replaceChildren(...[PASOS[paso][1]()].flat().filter(Boolean)); error.hidden = true;
    atras.textContent = paso ? "Atrás" : "Cancelar"; sigue.textContent = paso < 2 ? "Siguiente" : "Empezar la clase"; sigue.disabled = paso === 1 && !modelos.length;
    if (d) titulo.focus();
  }
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault();
    if (paso === 0 && !v.quien && nombres().length > 40) { error.textContent = "Caben 40 nombres de una vez. Deja los demás para después."; error.hidden = false; return; }
    if (paso < 2) { paso++; return pinta(); }
    sigue.disabled = true; error.hidden = true;
    const equipo = { plantilla: v.modelo, ram: v.ram, cpu: 2, red: "internet" };
    try {
      const nuevas = suyos() ? null : (await api("clase", "POST", { ...equipo, grupo: v.grupo, nombres: nombres(), encender })).personas;
      if (!nuevas) await api("despliegues", "POST", { nombre: `Clase de ${grupo()}`.slice(0, 50), detalle: "", visible: true, restaurable: true, encender, para: [{ con: "grupo", valor: v.quien }], piezas: [{ nombre: modelos.find((m) => m.id === v.modelo).nombre.slice(0, 40), ...equipo }] });
      d.close(); api("manual/bienvenida", "POST").catch(() => {}).then(refrescar);
      if (nuevas?.some((p) => p.clave)) { credenciales(nuevas); [...document.querySelectorAll("dialog")].at(-1).addEventListener("close", () => despues(true)); } else despues(false);
    } catch (e) { error.textContent = e.message; error.hidden = false; sigue.disabled = false; }
  } }, titulo, cuerpo, error, h("div", { class: "fila pie" }, atras, sigue));
  let d; atras.onclick = () => { if (!paso) return d.close(); paso--; pinta(); };
  pinta(); d = dialogo("Mi primera clase", f); d.classList.add("primera");
}
function despues(cuentas) {
  const d = dialogo("Tu clase está en camino", h("ol", { class: "pasos" }, [cuentas && "Da a cada persona su usuario y su contraseña.", ["Que entren en ", h("strong", {}, location.host), " y pulsen «Abrir»."], ["En «Aula en vivo» verás todas las pantallas a la vez."]].filter(Boolean).map((x) => h("li", {}, h("span", {}, x)))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cerrar"), h("button", { onclick: () => { d.close(); location.hash = "aula"; } }, "Ver mi clase")));
}

// Lo que falta para dejar listo el portal. Lo comprueba el servidor; aquí solo se dice.
let falta = null, mirado = 0, firma = "";
async function mirar() {
  mirado = Date.now();
  try { falta = await api("manual/pendiente"); } catch { return; }
  const n = JSON.stringify(falta); if (n !== firma) { firma = n; pintar(true); }
}
const visible = () => yo?.rol === "admin" && ["#ayuda", "#portada"].includes(location.hash);
ganchos.datos.push(() => { if (visible() && Date.now() - mirado > 5000) mirar(); });
addEventListener("hashchange", () => { if (visible()) mirar(); });
// Primero los tres primeros pasos; lo que ya está hecho deja de verse.
export function pendientes() {
  if (!falta) { if (!mirado) mirar(); return null; }
  const c = falta.copias, m = falta.correo, clase = !!datos.despliegues?.length || datos.escritorios.some((e) => e.dueno !== yo.id && e.grupo);
  const l = [[falta.propias > 0 || clase, "Preparar una plantilla", falta.plantillas ? "Es el ordenador que se copia a cada persona. Hay uno de fábrica: puedes preparar el tuyo." : "Es el ordenador que se copia a cada persona.", "plantillas", "plantilla"],
    [falta.alumnado > 0, "Cuentas del alumnado", "Todo un curso de una vez, con una lista.", "personas", "alta-curso"],
    [clase, "Crear una clase", "Un escritorio para cada persona de un grupo.", null, "primera-clase"],
    [falta.docentes > 0, "Cuentas del profesorado", "Crea al menos una.", "personas", "alta-curso"],
    [c.activas && c.hecha && !c.fallo, "Copias de seguridad", c.fallo ? "La última ha fallado." : !c.activas ? "No se hacen solas todavía." : "Se hacen solas, pero aún no hay ninguna.", "copias", "copias"],
    [m.puesto && m.probado, "Correo", !m.puesto ? "Para que cada persona recupere su contraseña." : "Está puesto. Envíate una prueba.", "acceso", "acceso"]], hechas = l.filter(([si]) => si).length;
  return h("section", { class: "caja pendientes", "aria-labelledby": "pendientes" }, h("div", { class: "titular" }, h("div", {}, h("h2", { id: "pendientes" }, hechas === l.length ? "El portal está listo" : "Deja listo el portal"),
    h("span", { class: "tenue" }, hechas === l.length ? "No queda nada pendiente." : `${l.length - hechas === 1 ? "Queda 1 paso" : `Quedan ${l.length - hechas} pasos`}. Cada uno desaparece al hacerlo.`))),
    h("ul", {}, l.map(([si, t, sub, vista, pagina], i) => h("li", { class: si ? "hecha" : null, hidden: si }, h("span", { class: "marca-p", "aria-hidden": "true" }), h("div", { class: "hueco" }, h("strong", { id: "falta-" + i }, t), h("small", {}, sub)),
      !si && h("a", { href: "#ayuda/" + pagina, "data-k": "como-" + i, "aria-describedby": "falta-" + i }, "Cómo se hace"),
      !si && (vista ? h("a", { class: "boton suave", href: "#" + vista, "data-k": "hacer-" + i, "aria-describedby": "falta-" + i }, "Hacerlo") : h("button", { class: "suave", "data-k": "hacer-" + i, "aria-describedby": "falta-" + i, onclick: primeraClase }, "Hacerlo"))))));
}
