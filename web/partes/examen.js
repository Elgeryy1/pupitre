import { alMenos, api, avisar, boton, cinta, confirmar, cuadro, datos, dialogo, enviado, ganchos, h, intentar, menuDe, pintar, refrescar, vacio, yo } from "../nucleo.js";
import { VIVO, abrir } from "../app.js";
import { icono } from "../dibujos.js";
import { ambitos, mirar } from "./aula.js";
import { AVISO_VIDEO, avisoVideo, cuenta, desfase, reloj as hora } from "./examen-reloj.js";
import { ajustes, ver as verVideo } from "./examen-video.js";
import { preparar } from "./examen-preparar.js";
// Modo examen: seguirlo y cerrarlo. Los límites los pone el servidor; aquí solo se eligen y se enseñan.
const cuando = (t) => { const d = new Date(t * 1000); return d.toDateString() === new Date().toDateString() ? `Hoy a las ${hora(t)}` : `${d.toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long" }).replace(/^./, (c) => c.toUpperCase())}, a las ${hora(t)}`; };
const quedan = (fin) => h("span", { class: "cuenta-atras", "data-fin": fin }, cuenta(fin)), personas = (n) => n === 1 ? "1 persona" : `${n} personas`, veces = (n) => n === 1 ? "1 vez" : `${n} veces`;
setInterval(() => { for (const e of document.querySelectorAll("[data-fin]")) { e.textContent = cuenta(+e.dataset.fin); e.classList.toggle("ya", +e.dataset.fin - desfase.ahora() < 300); } }, 1000);
const LIMITE = "Esto limita el escritorio virtual. Lo que haya alrededor, como el móvil o el ordenador desde el que se conecta cada persona, no lo ve Pupitre: la vigilancia del aula sigue siendo tuya.";
const orden = (x, que, cuerpo, bien) => intentar(() => api(`examenes/${x.id}/${que}`, "POST", cuerpo), bien);
const nuevo = () => ambitos().length ? preparar(null, LIMITE) : avisar("Primero prepara una clase o un despliegue.", true);

function masTiempo(x, u) {
  const tenia = u ? u.extra : x.minutos, n = h("input", { type: "number", min: 1, max: 600, value: 10, required: true, "aria-label": "Minutos de más" }), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const d = dialogo(u ? `Más tiempo para ${u.nombre}` : "Más tiempo para todos", h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); const f = ev.target;
    try { await api(`examenes/${x.id}/tiempo`, "POST", { minutos: +n.value, tenia, ...(u ? { persona: u.persona } : {}) }); enviado(f); d.close(); } catch (e) { error.textContent = e.message; error.hidden = false; }
    refrescar();
  } }, h("p", { class: "tenue" }, !u ? "Se suma a lo que le queda a cada persona que sigue haciéndolo." : u.fase === "hecho" ? "Ya había acabado: se desbloquea su escritorio, vuelve a tener los límites y al final se guarda otro punto." : `Ahora acaba a las ${hora(u.fin)}. Los demás no lo ven.`),
  h("div", { class: "fila cuanto" }, [5, 10, 15, 30].map((m) => h("button", { type: "button", class: "suave corta", onclick: () => { n.value = m; } }, `${m} min`)), n), error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { type: "submit" }, "Dar más tiempo"))));
}
function situacion(u) {
  if (u.fase === "cerrando") return h("span", { class: "chapa paso" }, "Guardando");
  if (u.fase === "hecho") return h("span", { class: "chapa " + (u.guardado ? "listo" : "error") }, u.guardado ? u.bloqueado ? "Guardado y bloqueado" : "Guardado" : "Sin guardar");
  if (u.conectado) return h("span", { class: "chapa listo" }, "Dentro");
  return u.entro ? h("span", { class: "chapa error" }, `Sin conexión desde las ${hora(u.salio || u.entro)}`) : h("span", { class: "chapa" }, "No ha entrado");
}
const cortada = (u) => u.video?.va === "cortada" && `Sin grabar desde las ${hora(u.video.desde)}. ${u.video.por} El examen sigue y se vuelve a intentar.`;
function grabacion(u) {
  const v = u.video; if (!v) return false;
  if (v.va === "cortada") return h("div", { class: "apura" }, cortada(u));
  const t = { graba: v.lento ? "Grabando con menos imágenes: el servidor va justo" : "Grabando", espera: "Falta que lea el aviso de grabación", apagado: "Sin grabar: el escritorio está apagado", empieza: "Empezando a grabar" }[v.va];
  const roto = v.cortes > 0 && h("div", { class: "tenue" }, `La grabación se cortó ${veces(v.cortes)} y siguió`);
  return t ? [h("div", { class: v.va === "graba" ? "grabando" : "tenue" }, t), roto] : v.hay ? [ h("div", { class: "tenue" }, v.conservar ? "Grabación conservada" : `Grabación hasta el ${new Date(v.borra * 1000).toLocaleDateString("es-ES", { day: "numeric", month: "long" })}`), roto] : false;
}
function fila(x, u, varios) {
  const e = datos.escritorios.find((y) => y.id === u.escritorio), vivo = e && VIVO.includes(e.estado), quien = { persona: u.persona };
  return [[h("strong", {}, u.nombre), varios && h("div", { class: "tenue" }, u.equipo || "")],
    [situacion(u), u.cortes > 0 && h("div", { class: "tenue" }, `Se ha desconectado ${veces(u.cortes)}`), u.sin_cortar && h("div", { class: "apura" }, u.fase === "hecho" ? "Aún no se le ha devuelto la red. Se sigue intentando." : "No se ha podido cortar su red. Se sigue intentando."), grabacion(u), u.aviso && h("div", { class: "tenue" }, u.aviso)],
    [u.fase === "dentro" ? [quedan(u.fin), h("div", { class: "tenue" }, `Hasta las ${hora(u.fin)}`)] : "–", u.extra > 0 && h("div", { class: "tenue" }, `${u.extra} min más`)],
    u.intentos.length ? h("ul", { class: "intentos" }, u.intentos.map((i) => h("li", {}, i.que, h("span", { class: "tenue" }, ` · ${veces(i.veces)}, a las ${hora(i.ultimo)}`)))) : h("span", { class: "tenue" }, "Nada"),
    h("div", { class: "fila" }, vivo && boton("ojo", "Mirar", "suave corta", () => mirar(e), { "data-k": "xm" + u.escritorio }), x.ve_video && u.video?.hay && boton("iniciar", "Ver grabación", "suave corta", () => verVideo(x, u), { "data-k": "xv" + u.escritorio }), u.fase === "hecho" && u.bloqueado && boton("candado", "Desbloquear", "suave corta", () => orden(x, "desbloquear", quien, "Desbloqueado."), { "data-k": "xd" + u.escritorio }),
      menuDe("x" + x.id + u.escritorio, [u.fase !== "cerrando" && e && ["Dar más tiempo", () => masTiempo(x, u)], u.fase === "hecho" && e && !vivo && ["Encender para corregir", () => intentar(() => api(`escritorios/${e.id}/encender`, "POST"))],
        u.fase === "dentro" && ["Terminar para esta persona", () => confirmar(`Terminar el examen de ${u.nombre}`, "Se cierra su escritorio, se guarda un punto y ya no puede seguir. Al resto no le afecta.", "Terminar", () => orden(x, "terminar", quien)), 1]]))];
}
function resumen(x) {
  const us = x.puestos, va = us.filter((u) => u.fase === "dentro"), hechos = us.length - va.length;
  if (x.estado === "acabado") return us.length ? `${us.filter((u) => u.guardado).length} de ${us.length} con el trabajo guardado` : "";
  return [[va.filter((u) => u.conectado).length, "dentro"], [va.filter((u) => !u.conectado && u.entro).length, "sin conexión"], [va.filter((u) => !u.entro).length, "por entrar"], [hechos, hechos === 1 ? "ha acabado" : "han acabado"]].filter((p) => p[0]).map((p) => p.join(" ")).filter(Boolean).join(", ");
}
function enMarcha(x) {
  const us = x.puestos, van = us.filter((u) => u.fase === "dentro").length, bloqueados = us.filter((u) => u.bloqueado).length;
  return h("section", { class: "caja examen", "data-id": x.id }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, x.titulo), h("span", { class: "tenue" }, [x.ambito.nombre, `${x.minutos} min desde las ${hora(x.empieza)}`, resumen(x)].filter(Boolean).join(" · "))),
    x.estado === "marcha" && [boton("mas", "Más tiempo para todos", "suave", () => masTiempo(x), { "data-k": "xt" + x.id }),
      boton("parar", "Terminar", "fuerte", () => confirmar(`Terminar «${x.titulo}»`, `${van === 1 ? "Una persona sigue" : `${van} personas siguen`} haciéndolo. Se cierran sus escritorios y se guarda un punto de cada uno.`, "Terminar", () => orden(x, "terminar", {})), { "data-k": "xf" + x.id }),
      menuDe("a" + x.id, [["Anular", () => confirmar(`Anular «${x.titulo}»`, "Se quitan los límites y todo sigue como si no hubiera examen. No se para ni se guarda nada.", "Anular", () => orden(x, "anular", {}, "Examen anulado.")), 1]])],
    x.estado === "acabado" && [bloqueados > 1 && boton("candado", "Desbloquear todos", "suave", () => orden(x, "desbloquear", {}, "Desbloqueados."), { "data-k": "xb" + x.id }),
      !bloqueados && menuDe("a" + x.id, [["Quitar de la lista", () => confirmar(`Quitar «${x.titulo}»`, x.grabar ? "Se borran este resumen y todas sus grabaciones, también las conservadas. Los puntos guardados de cada escritorio se quedan." : "Se borra este resumen. Los puntos guardados de cada escritorio se conservan.", "Quitar", () => intentar(() => api("examenes/" + x.id, "DELETE"))), 1]])]),
  x.aviso && h("p", { class: "nota" }, x.aviso), h("p", { class: "tenue" }, [...x.limites, x.grabar && "Se graba la pantalla"].filter(Boolean).join(" · ") || "Sin límites"), x.nota && h("p", { class: "tenue" }, x.nota),
  us.length > 0 && cuadro(["Persona", "Ahora", "Le queda", "Ha intentado", ""], us.map((u) => fila(x, u, us.length > x.total))));
}
const programado = (x) => h("section", { class: "caja examen", "data-id": x.id }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, x.titulo), h("span", { class: "tenue" }, `${cuando(x.empieza)} · ${x.minutos} min · ${x.ambito.nombre}, ${personas(x.total)} · ${x.autor_nombre}`)),
  boton("iniciar", "Empezar ya", "suave", () => confirmar(`Empezar «${x.titulo}»`, "Empieza ahora para todos, con el tiempo completo.", "Empezar", () => orden(x, "empezar", {})), { "data-k": "xe" + x.id }),
  x.aviso && h("span", { class: "chapa error", title: x.aviso }, "Poco disco"), menuDe("a" + x.id, [["Cambiar", () => preparar(x, LIMITE)], ["Eliminar", () => confirmar(`Eliminar «${x.titulo}»`, "Todavía no ha empezado. Solo se borra lo que has preparado.", "Eliminar", () => intentar(() => api("examenes/" + x.id, "DELETE"))), 1]])),
h("p", { class: "tenue" }, [...x.limites, x.grabar && "Se graba la pantalla"].filter(Boolean).join(" · ") || "Sin límites", x.extra.length > 0 && ` · Con tiempo extra: ${personas(x.extra.length)}`));
function ver() {
  const l = datos.examenes || [], de = (...e) => l.filter((x) => e.includes(x.estado)), apartado = (t, xs, f) => xs.length > 0 && h("section", {}, h("h2", { class: "aparte" }, t), xs.map(f));
  const cabeza = cinta("Exámenes", "Un rato con límites, y el trabajo guardado al acabar"), b = boton("mas", "Preparar un examen", null, nuevo, { "data-k": "xn" }), honesto = h("p", { class: "nota guia" }, LIMITE);
  if (!l.length) return [cabeza, vacio("Prepara tu primer examen", "Eliges el grupo, la duración y qué se permite. Al acabar se guarda un punto de cada escritorio.", b), honesto];
  return [cabeza, h("div", { class: "util" }, h("span", { class: "hueco" }), yo.rol === "admin" && boton("ajustes", "Grabaciones", "suave", ajustes, { "data-k": "xg" }), b), honesto, de("marcha", "cerrando").map(enMarcha), apartado("Próximos", de("programado"), programado), apartado("Acabados", de("acabado"), enMarcha)];
}
ganchos.vistas.push({ id: "examenes", titulo: "Exámenes", ver, icono: "reloj", rol: "docente", seccion: "Docencia", orden: 16 });
ganchos.chapas.push((e) => !e.examen ? [] : [e.examen.fase === "hecho" ? h("span", { class: "chapa", title: `Bloqueado desde el examen «${e.examen.titulo}»` }, icono("candado"), "Bloqueado") : h("span", { class: "chapa paso", title: `Examen «${e.examen.titulo}»` }, icono("reloj"), "Examen")]);

// Encima de cualquier vista
ganchos.encima.push(() => {
  const rotas = (datos.examenes || []).flatMap((x) => x.puestos.filter(cortada).map((u) => h("div", { class: "nota mal franjas", role: "alert" }, icono("grabar"), h("span", { class: "hueco" }, h("strong", {}, `No se está grabando a ${u.nombre}. `), cortada(u)))));
  if (alMenos("docente")) return location.hash === "#examenes" ? rotas : [...rotas, ...(datos.examenes || []).filter((x) => x.estado === "marcha").map((x) => h("div", { class: "nota guia franjas" }, icono("reloj"), h("span", { class: "hueco" }, h("strong", {}, `Examen «${x.titulo}» en marcha`), ` en ${x.ambito.nombre}.`), h("a", { class: "boton suave", href: "#examenes" }, "Ver cómo va")))];
  const mios = (datos.examen || []).map((x) => {
    const e = datos.escritorios.find((y) => y.id === x.escritorio);
    if (x.fase !== "dentro") return h("div", { class: "nota guia franjas" }, icono(x.bloqueado ? "candado" : "reloj"), h("span", { class: "hueco" }, h("strong", {}, `El examen «${x.titulo}» ha terminado. `), x.fase === "cerrando" ? "Se está guardando tu trabajo." : x.guardado ? "Tu trabajo está guardado." : "No se ha podido guardar tu trabajo: díselo a tu docente."));
    const falta = x.grabar && !x.enterado, entra = e && VIVO.includes(e.estado), leido = () => intentar(async () => { await api(`examenes/escritorio/${x.escritorio}/enterado`, "POST", {}); if (entra) abrir(e); });
    return h("section", { class: "caja mi-examen", "aria-label": "Examen en marcha" }, h("div", { class: "titular" }, h("div", {}, h("h2", {}, x.titulo), h("span", { class: "tenue" }, `Acaba a las ${hora(x.fin)}`)), h("div", { class: "queda" }, quedan(x.fin), h("small", {}, "te quedan")),
      !falta && entra && boton("abrir", "Abrir", null, () => abrir(e), { "data-k": "xa" + x.escritorio })),
    x.grabar && h("div", { class: "nota graba-aviso" }, h("strong", {}, AVISO_VIDEO + "."), falta && [h("p", {}, avisoVideo(x.dias)), h("button", { onclick: leido, "data-k": "xl" + x.escritorio }, entra ? "Enterado, entrar" : "Enterado")]),
    x.detalle && h("p", { class: "enunciado" }, x.detalle), x.limites.length > 0 && h("div", { class: "fila" }, x.limites.map((t) => h("span", { class: "ficha" }, t))), h("p", { class: "tenue" }, "Guarda a menudo. Al acabar se cierra solo y se conserva lo que haya guardado en el escritorio."));
  });
  return [...mios, ...(datos.proximos || []).map((x) => h("div", { class: "nota guia franjas" }, icono("reloj"), h("span", { class: "hueco" }, h("strong", {}, `Examen «${x.titulo}». `), `${cuando(x.empieza)}, ${x.minutos} minutos.${x.limites.length ? ` ${x.limites.map((t, n) => n ? t[0].toLowerCase() + t.slice(1) : t).join(", ")}.` : ""}${x.grabar ? ` ${AVISO_VIDEO}.` : ""}`)))];
});
desfase.poner(() => api("examenes/hora"));
ganchos.datos.push(() => { if (yo && (datos.examen?.length || datos.examenes?.length)) desfase.pedir().then((cambia) => cambia && pintar(true)); });
