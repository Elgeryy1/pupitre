// «Laboratorio de timos»: visor seguro de correos ficticios (dominios .example/.invalid).
// Todo se pinta como texto plano con h(); nunca se interpreta HTML ni se activan enlaces.
import { alMenos, api, avisar, cinta, confirmar, consultar, cuadro, dialogo, formulario, ganchos, h, intentar, senas, vacio, volver } from "../nucleo.js";

let sesiones = [], escenarios = [], senales = [], actual = null, correoSel = null, resultados = null;

const boton = (texto, onclick, clase) => h("button", { type: "button", class: clase || null, onclick }, texto);
const estadoDe = (texto) => h("span", { class: "chapa" }, texto);

async function cargar() {
  try {
    sesiones = await api("timos/sesiones");
    if (alMenos("docente")) {
      const cat = await api("timos/escenarios");
      escenarios = cat.escenarios || [];
      senales = cat.senales || [];
    }
    if (actual && !sesiones.some((s) => s.id === actual.id)) {
      actual = null;
      correoSel = null;
      resultados = null;
    }
    if (actual) {
      actual = await api("timos/sesiones/" + encodeURIComponent(actual.id));
      if (alMenos("docente")) {
        resultados = await api("timos/sesiones/" + encodeURIComponent(actual.id) + "/resultados");
      }
      if (!correoSel || !actual.correos.some((c) => c.id === correoSel)) {
        correoSel = actual.correos[0]?.id || null;
      }
    }
  } catch (err) {
    avisar(err.message, true);
  }
}

async function abrirSesion(id) {
  try {
    actual = await api("timos/sesiones/" + encodeURIComponent(id));
    correoSel = actual.correos[0]?.id || null;
    resultados = alMenos("docente") ? await api("timos/sesiones/" + encodeURIComponent(id) + "/resultados") : null;
    pintarVista();
  } catch (err) {
    avisar(err.message, true);
  }
}

function pintarVista() {
  const cont = document.querySelector(".tm-raiz");
  if (!cont) return;
  const foco = senas(document.activeElement);
  cont.replaceChildren(construirContenido());
  volver(foco);                                   // se pinta todo de nuevo y el foco no se puede quedar en ningún sitio
}

async function crearSesion() {
  if (!escenarios.length) {        // se piden al entrar en la página: con la red lenta puede que aún no estén, o que fallaran
    const cat = await consultar(() => api("timos/escenarios"));
    if (!cat) return;
    if (!cat.escenarios?.length) return avisar("No han llegado los escenarios. Vuelve a probar en un momento.", true);
    escenarios = cat.escenarios; senales = cat.senales || [];
  }
  const opts = escenarios.map((e) => [e.id, `${e.titulo} (${e.nivel}, ${e.correos} correos)`]);
  const x = dialogo("Nueva sesión de laboratorio de timos",
    h("p", { class: "tenue" }, "Solo correos de empresas inventadas (.example/.invalid). No se envía nada ni hay enlaces activos."),
    formulario([
      ["titulo", "Título", { required: true, maxlength: 120, placeholder: "Ej.: Práctica 1 — detectar timos" }],
      ["escenario", "Escenario", { opciones: opts }],
      ["grupo", "Grupo (opcional, vacío = todos tus alumnos)", { maxlength: 80, required: false }],
      ["nota", "Indicaciones para la clase (opcional)", { maxlength: 500, required: false }],
      ["anonimo", "Modo anónimo en resultados de clase", { type: "checkbox" }],
    ], "Crear sesión", async (v) => {
      const r = await api("timos/sesiones", "POST", {
        titulo: v.titulo,
        escenario: v.escenario,
        grupo: v.grupo || "",
        nota: v.nota || "",
        anonimo: !!v.anonimo,
      });
      x.close();
      avisar(`Sesión creada (${r.alumnos} persona${r.alumnos === 1 ? "" : "s"}).`);
      await cargar();
      if (r.id) await abrirSesion(r.id);
    }, h("button", { type: "button", class: "suave", onclick: () => x.close() }, "Cancelar")));
}

function verCorreo(s, c) {
  const resp = c.respuesta || null;
  const cerrada = s.solucion !== 0;
  const seleccion = new Set(resp?.senales || []);
  let veredicto = resp?.veredicto || "";
  const notaInput = h("textarea", {
    id: "tm-justificacion",
    rows: 2,
    maxlength: 500,
    disabled: cerrada || alMenos("docente") && !s.matriculado,
    placeholder: "Explica brevemente qué te llamó la atención (opcional).",
  }, resp?.explicacion || "");

  const checks = (s.senales || senales).map((sen) => {
    const inp = h("input", {
      type: "checkbox",
      value: sen.id,
      checked: seleccion.has(sen.id),
      disabled: cerrada || alMenos("docente") && !s.matriculado,
    });
    return h("label", { class: "tm-senal" }, inp, h("span", {}, sen.texto));
  });

  const btnTimo = h("button", {
    type: "button",
    class: veredicto === "timo" ? "tm-sel-timo" : "suave",
    disabled: cerrada || alMenos("docente") && !s.matriculado,
    onclick: () => { veredicto = "timo"; actualizarBotones(); },
  }, "Es un timo");
  const btnLegit = h("button", {
    type: "button",
    class: veredicto === "legitimo" ? "tm-sel-legit" : "suave",
    disabled: cerrada || alMenos("docente") && !s.matriculado,
    onclick: () => { veredicto = "legitimo"; actualizarBotones(); },
  }, "Es legítimo");
  const actualizarBotones = () => {
    btnTimo.className = veredicto === "timo" ? "tm-sel-timo" : "suave";
    btnLegit.className = veredicto === "legitimo" ? "tm-sel-legit" : "suave";
  };

  const guardar = () => intentar(async () => {
    if (!veredicto) return avisar("Elige primero si es un timo o legítimo.", true);
    const marcadas = checks.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => i.value);
    await api(`timos/sesiones/${encodeURIComponent(s.id)}/correos/${encodeURIComponent(c.id)}/responder`, "POST", {
      veredicto,
      senales: marcadas,
      explicacion: notaInput.value,
    });
    avisar("Respuesta guardada.");
    await abrirSesion(s.id);
  });

  const pedirPista = () => intentar(async () => {
    await api(`timos/sesiones/${encodeURIComponent(s.id)}/correos/${encodeURIComponent(c.id)}/pista`, "POST", {});
    await abrirSesion(s.id);
  });

  const cab = c.cabeceras;
  return h("article", { class: "tm-correo caja" },
    h("header", { class: "tm-correo-cab" },
      h("h3", {}, c.asunto),
      h("p", { class: "tenue" }, `Fecha: ${c.fecha} · Empresa simulada: ${c.empresa_real}`),
      h("p", { class: "nota tm-aislado" }, "Visor seguro: texto plano sin HTML, sin imágenes externas y sin enlaces activos.")),
    h("details", { class: "tm-cabeceras", open: true },
      h("summary", {}, "Cabeceras técnicas"),
      h("dl", { class: "tm-dl" },
        h("dt", {}, "De"), h("dd", {}, cab.de),
        h("dt", {}, "Responder a"), h("dd", {}, cab.responder_a),
        h("dt", {}, "Return-Path"), h("dd", {}, cab.retorno),
        h("dt", {}, "SPF"), h("dd", {}, cab.spf),
        h("dt", {}, "DKIM"), h("dd", {}, cab.dkim),
        h("dt", {}, "DMARC"), h("dd", {}, cab.dmarc),
        h("dt", {}, "Received"), h("dd", {}, cab.recibido))),
    h("div", { class: "tm-cuerpo" }, ...c.cuerpo.map((p) => h("p", {}, p))),
    c.enlaces.length > 0 && h("section", { class: "tm-bloque" },
      h("h4", {}, "Enlaces detectados (desactivados)"),
      ...c.enlaces.map((e) => h("div", { class: "tm-enlace" },
        h("div", {}, h("strong", {}, "Texto visible: "), h("code", {}, e.texto)),
        h("div", {}, h("strong", {}, "Destino real: "), h("code", {}, e.destino)),
        e.aviso && h("p", { class: "tenue" }, e.aviso)))),
    c.adjuntos.length > 0 && h("section", { class: "tm-bloque" },
      h("h4", {}, "Adjuntos ficticios (no descargables)"),
      ...c.adjuntos.map((a) => h("div", { class: "tm-adjunto" },
        h("strong", {}, a.nombre),
        h("span", { class: "tenue" }, ` · ${a.tipo} · ${a.tamano} · riesgo: ${a.riesgo}`),
        h("div", { class: "tenue" }, `SHA-256 ficticio: ${a.huella}`)))),
    h("div", { class: "fila" },
      h("a", {
        class: "boton suave",
        href: `/api/timos/sesiones/${encodeURIComponent(s.id)}/correos/${encodeURIComponent(c.id)}/archivo`,
        download: `correo-ficticio-${c.id}.txt`,
      }, "Descargar copia inerte (.txt)"),
      s.matriculado && !c.pista && s.solucion !== 1 && boton("Pedir pista", pedirPista, "suave")),
    c.pista && h("p", { class: "nota guia" }, h("strong", {}, "Pista: "), c.pista),
    s.matriculado && h("section", { class: "tm-bloque tm-responder" },
      h("h4", {}, cerrada ? "Tu respuesta (cerrada)" : "Tu veredicto"),
      h("div", { class: "fila" }, btnTimo, btnLegit),
      h("div", { class: "tm-senales" }, ...checks),
      h("div", {}, h("label", { for: "tm-justificacion" }, "Justificación (opcional)"), notaInput),
      !cerrada && h("div", { class: "fila" }, boton("Guardar respuesta", guardar))),
    s.solucion === 2 && !alMenos("docente") && h("p", { class: "nota" }, "La solución se mostró y volvió a ocultarse. Ya no se admiten cambios."),
    typeof c.es_timo === "boolean" && h("section", { class: "tm-bloque tm-solucion" },
      h("h4", {}, c.es_timo ? "Solución: ES UN TIMO" : "Solución: ES LEGÍTIMO"),
      h("p", {}, c.explicacion),
      c.senales?.length > 0 && h("p", { class: "tenue" }, "Señales clave: " + c.senales.map((id) => (s.senales || senales).find((x) => x.id === id)?.texto || id).join(" · "))));
}

function verDetalle(s) {
  const c = s.correos.find((x) => x.id === correoSel) || s.correos[0];
  const estado = s.solucion === 0 ? "Abierta" : s.solucion === 1 ? "Solución visible" : "Cerrada (solución oculta)";
  const accionesDocente = alMenos("docente") && h("div", { class: "fila" },
    boton(s.solucion === 1 ? "Ocultar solución" : "Mostrar solución", () => intentar(async () => {
      await api(`timos/sesiones/${encodeURIComponent(s.id)}/solucion`, "POST", { mostrar: s.solucion !== 1 });
      await abrirSesion(s.id);
    }), "suave"),
    boton("Borrar sesión", () => confirmar("¿Borrar esta sesión?", "Se perderán las respuestas guardadas del alumnado.", "Borrar sesión", () => intentar(async () => {
      await api(`timos/sesiones/${encodeURIComponent(s.id)}`, "DELETE");
      actual = null;
      correoSel = null;
      resultados = null;
      await cargar();
      pintarVista();
    })), "peligro"));

  const resumenClase = alMenos("docente") && resultados && h("details", { class: "caja tm-resumen" },
    h("summary", {}, `Resultados de la clase (${resultados.participacion.con_respuestas}/${resultados.participacion.total} con respuestas${s.anonimo ? ", anónimo" : ""})`),
    cuadro(["Correo", "Respuestas", "Aciertos", "Falsos +", "Falsos −", "Pistas"],
      resultados.por_correo.map((r) => [r.asunto, String(r.respuestas), String(r.aciertos), String(r.falsos_positivos), String(r.falsos_negativos), String(r.pistas)])));

  return h("div", { class: "tm-detalle" },
    h("div", { class: "fila tm-cab-detalle" },
      boton("← Volver", () => { actual = null; correoSel = null; resultados = null; pintarVista(); }, "suave"),
      h("h2", {}, s.titulo),
      estadoDe(estado),
      s.anonimo && estadoDe("Anónimo")),
    s.nota && h("p", { class: "nota" }, s.nota),
    accionesDocente,
    resumenClase,
    h("div", { class: "tm-disposicion" },
      h("nav", { class: "tm-bandeja", "aria-label": "Correos ficticios" },
        ...s.correos.map((x) => {
          const marca = x.respuesta?.veredicto === "timo" ? "Timo" : x.respuesta?.veredicto === "legitimo" ? "Legítimo" : "Sin responder";
          return h("button", {
            type: "button",
            class: "tm-item" + (c && c.id === x.id ? " activo" : ""),
            onclick: () => { correoSel = x.id; pintarVista(); },
          }, h("strong", {}, x.asunto), h("small", { class: "tenue debajo" }, `${x.cabeceras.de} · ${marca}`));
        })),
      c && verCorreo(s, c)));
}

function construirContenido() {
  if (actual) return verDetalle(actual);
  return h("div", { class: "tm-lista" },
    cinta("Laboratorio de timos", "Analiza correos ficticios de empresas inventadas sin peligro. Ningún enlace ni adjunto es real."),
    alMenos("docente") && h("div", { class: "fila" }, boton("Nueva sesión", crearSesion)),
    sesiones.length === 0
      ? vacio("Sin sesiones", alMenos("docente") ? "Todavía no hay sesiones. Crea una para tu clase." : "No tienes sesiones asignadas.")
      : cuadro(
        alMenos("docente") ? ["Sesión", "Escenario", "Estado", "Participación", ""] : ["Sesión", "Escenario", "Estado", "Tu progreso", ""],
        sesiones.map((s) => {
          const est = s.solucion === 0 ? "Abierta" : s.solucion === 1 ? "Solución visible" : "Cerrada";
          const prog = alMenos("docente")
            ? `${s.completados}/${s.alumnos} completos`
            : `${s.respondidos}/${s.total_correos} respondidos`;
          return [
            s.titulo,
            s.escenario_titulo,
            est,
            prog,
            boton("Abrir", () => abrirSesion(s.id), "suave"),
          ];
        })));
}

let pedido = false;
function verTimos() {
  if (!pedido) { pedido = true; cargar().then(pintarVista); }
  return h("section", { class: "tm-raiz" }, construirContenido());
}

ganchos.vistas.push({
  id: "timos",
  titulo: "Laboratorio de timos",
  icono: "escudo",
  rol: "alumno",
  seccion: "Docencia",
  orden: 58,
  ver: verTimos,
  al_entrar: async () => { pedido = true; await cargar(); pintarVista(); },
});
