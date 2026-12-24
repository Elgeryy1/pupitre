// Dentro de la pantalla del escritorio: aviso antes de que se pare solo.
const id = new URLSearchParams(location.search).get("id") || "", franja = document.createElement("p"), boton = document.createElement("button"), texto = document.createElement("span");
const PORQUE = { reserva: "Termina la reserva", horario: "Acaba el horario", sitio: "Empieza una clase que necesita la memoria", grafica: "Otra persona tiene reservada la gráfica" };
franja.className = "aviso-fin"; franja.hidden = true; franja.setAttribute("role", "status");
boton.textContent = "Entendido"; boton.onclick = () => { visto = nivel; franja.hidden = true; };
franja.append(texto, boton); document.body.append(franja);
let visto = 99, nivel = 99;
async function mirar() {
  try {
    const f = (await (await fetch("/api/estado")).json()).escritorios?.find((e) => e.id === id)?.fin, m = f ? Math.max(0, Math.round((f.hora - Date.now() / 1000) / 60)) : 99;
    nivel = m <= 2 ? 1 : m <= 5 ? 2 : m <= 15 ? 3 : 99;             // vuelve a salir a los 5 y a los 2 minutos aunque se haya cerrado
    if (nivel === 99) { visto = 99; franja.hidden = true; } else {
      texto.textContent = `${PORQUE[f.por]}: el escritorio se para ${m ? `en ${m} ${m === 1 ? "minuto" : "minutos"}` : "ahora"}. Guarda tu trabajo.`;
      franja.classList.toggle("ya", nivel < 3); franja.hidden = nivel >= visto;
    }
  } catch { /* la siguiente vuelta lo reintenta */ }
  setTimeout(mirar, 20000);
}
if (id) mirar();
