// Aviso de apagado automático sobre la pantalla del escritorio.
const id = encodeURIComponent(new URLSearchParams(location.search).get("id") || ""), texto = document.createElement("span"), boton = document.createElement("button"), banda = document.createElement("div");
let cerrado = 0;
banda.className = "banda-apaga"; banda.hidden = true; banda.setAttribute("role", "status"); boton.type = "button"; banda.append(texto, boton);
document.querySelector("header.barra").after(banda);
async function mirar() {
  try {
    const r = await fetch(`/api/equipos/${id}/aviso`), a = r.ok ? await r.json() : {}, hora = a.apaga && new Date(a.apaga * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
    banda.hidden = !a.apaga || a.apaga === cerrado;
    if (a.apaga) {
      const frase = a.por === "tiempo" ? `Se parará a las ${hora}: es su tiempo máximo. Guarda tu trabajo.` : `Se parará a las ${hora} por falta de uso.`;
      if (texto.textContent !== frase) texto.textContent = frase;
      boton.textContent = !a.puede ? "Entendido" : a.por === "tiempo" ? "Dar 30 minutos más" : "Seguir usándolo";
      boton.onclick = async () => {
        if (!a.puede) { cerrado = a.apaga; banda.hidden = true; return; }
        boton.disabled = true;
        try { await fetch(`/api/equipos/${id}/seguir`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); } catch { /* se verá en la próxima vuelta */ }
        boton.disabled = false; mirar();
      };
    }
  } catch { /* sin conexión: ya lo dice la barra */ }
}
if (id) { mirar(); setInterval(mirar, 15000); }      // con un enlace directo no hay cuenta a la que avisar
