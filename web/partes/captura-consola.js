// En la consola: aviso mientras alguien captura el tráfico de una red de este escritorio.
const id = new URLSearchParams(location.search).get("id") || "", sitio = document.createElement("span");
sitio.className = "senal viva cap-aviso"; sitio.setAttribute("role", "status"); sitio.hidden = true;
let pintado = "";
async function mirar() {
  try {
    const redes = document.hidden ? null : (await (await fetch("/api/estado")).json()).escritorios?.find((e) => e.id === id)?.capturada || [];
    if (redes && String(redes) !== pintado) {
      pintado = String(redes); sitio.hidden = !redes.length;
      sitio.textContent = redes.length ? `Se está capturando el tráfico de esta red: ${redes.map((r) => `«${r}»`).join(", ")}` : "";
    }
  } catch { /* la siguiente vuelta lo reintenta */ }
  setTimeout(mirar, 4000);
}
if (id && location.pathname !== "/enlace") { document.getElementById("extras").before(sitio); mirar(); }
