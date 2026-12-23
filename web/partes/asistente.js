import { icono } from "../dibujos.js";
import { api, avisar, boton, credenciales, datos, dialogo, ganchos, h, intentar, refrescar } from "../nucleo.js";

const hora = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });

// Lo que pide el asistente se aprueba siempre en un diálogo aparte: si los botones estuvieran en la franja, al contestar una
// subiría la siguiente y un doble clic la aprobaría sin leerla.
function revisar(x) {
  let hecho = false;
  const responder = async (que) => {
    if (hecho) return; hecho = true;
    try {
      const r = await api(`asistente/peticiones/${x.id}/${que}`, "POST"); d.close();
      const mal = r.personas ? [] : r.resultado?.fallos || [];       // los de una clase salen con sus contraseñas
      avisar(que === "rechazar" ? "No se hará." : mal.length ? `Hecho en ${r.resultado.hechos}. No se ha podido en: ${mal.join(" ")}` : "Permitido.", mal.length > 0);
      if (r.personas) credenciales(r.personas, r.fallos);
    } catch (e) { d.close(); avisar(e.message, true); }
    refrescar();
  };
  const d = dialogo("Tu asistente de IA pide permiso", h("h3", { class: "pide" }, x.titulo), h("p", {}, x.consecuencia),
    h("h4", {}, x.afecta.length > 1 ? `Afecta a ${x.afecta.length}` : "Afecta a"), h("ul", { class: "afecta", tabindex: "0" }, x.afecta.map((t) => h("li", {}, t))),
    h("p", { class: "tenue" }, `Lo pide un programa con tu clave «${x.clave}», a las ${hora(x.creada)}. Si no lo esperabas, di que no y anula la clave en «API».`),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => responder("rechazar") }, "No permitir"), h("button", { class: "fuerte", onclick: () => responder("aprobar") }, "Permitir")));
}
ganchos.encima.push(() => [
  ...(datos.peticiones_ia || []).map((x) => h("div", { class: "caja franjas pide-ia", role: "status" }, icono("asistente"), h("div", { class: "hueco" }, h("strong", {}, x.titulo), h("div", { class: "tenue" }, x.estado === "haciendo" ? "Se está haciendo…" : `Lo pide tu asistente de IA. Espera hasta las ${hora(x.caduca)}.`)),
    x.estado === "pendiente" && h("button", { "data-k": "ia" + x.id, onclick: () => revisar(x) }, "Revisar"))),
  ...(datos.permisos_ia || []).map((x) => h("div", { class: "caja franjas pide-ia", role: "status" }, icono("asistente"), h("div", { class: "hueco" }, h("strong", {}, `Tu asistente de IA puede trabajar en «${x.nombre}» de ${x.de}`), h("div", { class: "tenue" }, `Hasta las ${hora(x.hasta)}, con la clave «${x.clave}».`)),
    h("button", { class: "suave", "data-k": "pi" + x.escritorio, onclick: () => intentar(() => api("asistente/permisos/" + x.escritorio, "DELETE"), "Permiso retirado.") }, "Retirar"))),
]);

// Cómo conectarlo, en la vista «API»
function copiable(texto) {
  const pre = h("pre", { tabindex: "0" }, texto);
  return h("div", { class: "copiable" }, pre, h("button", { class: "suave corta-ia", onclick: async () => { try { await navigator.clipboard.writeText(texto); avisar("Copiado."); } catch { getSelection().selectAllChildren(pre); avisar("Pulsa Ctrl+C para copiarlo."); } } }, "Copiar"));
}
ganchos.api.push(() => {
  const casa = "$HOME\\pupitre";
  return h("section", { class: "grupo c1" }, h("div", { class: "titular" }, h("h2", {}, "Conectar un asistente de IA")), h("div", { class: "caja" },
    h("p", {}, "Con tu propio Claude puedes pedir «prepara SMX 1A con Apache», «quién no ha empezado» o «mira por qué a Ana no le arranca el servicio». Lo que borra o afecta a otras personas no se hace hasta que lo apruebas aquí."),
    h("ol", { class: "pasos-ia" },
      h("li", {}, "Crea arriba una clave de tipo «Asistente»."),
      h("li", {}, "Descarga el programa. Necesita ", h("a", { href: "https://docs.astral.sh/uv/getting-started/installation/", target: "_blank", rel: "noreferrer" }, "uv"), " (", h("code", {}, "winget install --id=astral-sh.uv -e"), ").", h("div", { class: "fila" }, boton("descarga", "Descargar pupitre_mcp.py", "suave", () => { location.href = "/api/asistente/pupitre_mcp.py"; }))),
      h("li", {}, "En PowerShell, guarda la clave en tu cuenta de Windows. Te la pide sin mostrarla.", copiable(`New-Item -ItemType Directory -Force "${casa}" | Out-Null\nMove-Item -Force "$HOME\\Downloads\\pupitre_mcp.py" "${casa}"\n$c = Read-Host "Clave de Pupitre" -AsSecureString\n$env:PUPITRE_CLAVE = [Net.NetworkCredential]::new("", $c).Password\n[Environment]::SetEnvironmentVariable("PUPITRE_CLAVE", $env:PUPITRE_CLAVE, "User")\n$env:PUPITRE_URL = "${location.origin}"\nuv run --script "${casa}\\pupitre_mcp.py" --comprobar`)),
      h("li", {}, "Si dice «Conectado», añádelo a Claude Code y ábrelo de nuevo.", copiable(`claude mcp add --scope user pupitre --env PUPITRE_URL=${location.origin} '--' uv run --script "${casa}\\pupitre_mcp.py"`))),
    h("p", { class: "nota" }, "Lo que lea tu asistente (nombres, órdenes, pantallas) sale hacia el servicio de IA que uses. Pregunta en tu centro si puedes hacerlo con datos del alumnado, y no le des una clave de tipo «Todo».")));
});
