// En la consola: aviso mientras alguien captura el tráfico de una red de este escritorio.
const libre = location.pathname === "/enlace", id = new URLSearchParams(location.search).get("id") || "", sitio = document.createElement("span");
sitio.className = "senal viva cap-aviso"; sitio.setAttribute("role", "status"); sitio.hidden = true;
let pintado = "";
async function capturadas() {
  // Con un enlace directo no hay cuenta: se pregunta con la ficha del enlace.
  if (libre) return (await (await fetch("/api/enlace/ver", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ficha: location.hash.slice(1) }) })).json()).capturada || [];
  return (await (await fetch("/api/estado")).json()).escritorios?.find((e) => e.id === id)?.capturada || [];
}
async function mirar() {
  try {
    const redes = document.hidden ? null : await capturadas();
    if (redes && String(redes) !== pintado) {
      pintado = String(redes); sitio.hidden = !redes.length;
      sitio.textContent = redes.length ? `Se está capturando el tráfico de esta red: ${redes.map((r) => `«${r}»`).join(", ")}` : "";
    }
  } catch { /* la siguiente vuelta lo reintenta */ }
  setTimeout(mirar, 4000);
}
if (id || libre) { document.getElementById("extras").before(sitio); mirar(); }
