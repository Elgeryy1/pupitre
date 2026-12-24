import { h } from "../nucleo.js";
// Una pantalla en directo, solo de ida: el servidor manda recortes JPEG y dónde está el puntero.
export function verEmision(id) {
  const lienzo = h("canvas"), puntero = h("div", { class: "puntero", hidden: true }), nodo = h("div", { class: "emision", "data-id": "emision" + id }, lienzo, puntero, h("p", { class: "cargando" }, "Conectando…"));
  const ctx = lienzo.getContext("2d");
  let ws, reloj, fin = false, cola = Promise.resolve();
  async function pintar(dato) {
    if (typeof dato === "string") {
      const { x, y } = JSON.parse(dato), r = Math.min(lienzo.clientWidth / lienzo.width, lienzo.clientHeight / lienzo.height);
      puntero.hidden = x == null;
      if (x != null) puntero.style.transform = `translate(${(lienzo.clientWidth - lienzo.width * r) / 2 + x * r}px,${(lienzo.clientHeight - lienzo.height * r) / 2 + y * r}px)`;
      return;
    }
    const v = new DataView(dato), [an, al, x, y] = [0, 2, 4, 6].map((i) => v.getUint16(i)), foto = await createImageBitmap(new Blob([new Uint8Array(dato, 12)], { type: "image/jpeg" }));
    if (lienzo.width !== an || lienzo.height !== al) { lienzo.width = an; lienzo.height = al; }
    ctx.drawImage(foto, x, y); foto.close(); nodo.classList.add("viva");
  }
  function abrir() {
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/escritorios/${encodeURIComponent(id)}/emision/pantalla`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (ev) => { cola = cola.then(() => pintar(ev.data)).catch(() => {}); };
    ws.onclose = () => { nodo.classList.remove("viva"); if (!fin) reloj = setTimeout(abrir, 2000); };
  }
  abrir();
  return { nodo, parar() { fin = true; clearTimeout(reloj); ws.close(); nodo.remove(); } };
}
