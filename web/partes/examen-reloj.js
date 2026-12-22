// La cuenta atrás usa la hora del servidor: el reloj de cada equipo puede ir mal, o haberlo cambiado alguien.
let mas = 0, visto = -Infinity, pregunta = null;
export const desfase = {
  ahora: () => Date.now() / 1000 + mas,
  fijar: (t) => { const antes = mas; mas = t - Date.now() / 1000; visto = performance.now(); return Math.abs(antes - mas) > 1; },
  poner: (f) => { pregunta = f; },
  async pedir() { if (performance.now() - visto < 60000) return false; visto = performance.now(); try { return this.fijar((await pregunta()).ahora); } catch { visto = -Infinity; return false; } },
};
const dos = (n) => String(n).padStart(2, "0");
export function cuenta(fin) {
  const s = Math.max(0, Math.round(fin - desfase.ahora())), m = Math.floor(s / 60);
  return m < 60 ? `${m}:${dos(s % 60)}` : `${Math.floor(m / 60)}:${dos(m % 60)}:${dos(s % 60)}`;
}
export const reloj = (t) => new Date(t * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
