// Máquina mínima: al elegir una plantilla mínima, el desplegable de memoria ofrece también menos de 1 GB.
import { h, datos, gb, rams, esMinima } from "../nucleo.js";

// Lo más pequeño que contiene a la vez este desplegable y la elección de plantilla. No sale de su formulario.
function caja(s) {
  for (let n = s.parentElement; n; n = n.parentElement) {
    if (n.querySelector('[name="plantilla"]')) return n;
    if (n.matches("form, dialog")) return null;
  }
}
function ajustar(cambiada) {
  if (!datos) return;
  for (const s of document.querySelectorAll('select[name="ram"]')) {
    const c = caja(s);
    if (!c || (cambiada && !c.contains(cambiada))) continue;
    const t = c.querySelector('select[name="plantilla"], input[name="plantilla"]:checked')?.value;
    const lista = rams(t).map(String), minima = esMinima(t);
    if (!cambiada && s.options.length === lista.length) continue;
    // A una mínima se le proponen 512 MB; a las demás, lo que hubiera o 2 GB.
    const antes = s.value, nueva = minima && (cambiada || antes === "2048") ? "512" : lista.includes(antes) ? antes : "2048";
    s.replaceChildren(...lista.map((r) => h("option", { value: r }, gb(+r))));
    s.value = nueva;
  }
}
addEventListener("change", (e) => { if (e.target.name === "plantilla") ajustar(e.target); });
new MutationObserver(() => ajustar()).observe(document.body, { childList: true, subtree: true });
