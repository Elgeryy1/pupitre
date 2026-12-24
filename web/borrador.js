// Lo escrito en un formulario no se pierde: se guarda en este navegador, por persona y por elemento, hasta que se envía bien, se descarta,
// se sale a propósito o pasan unas horas. Vale para todo <form> hecho con h(); aquí no se envía nunca nada solo.
// Nunca se guardan contraseñas, claves, códigos ni archivos: por el tipo del campo, por su nombre y por la marca «data-secreto».
// Fuera de ahí: «data-sin-borrador» (un campo o un formulario entero), «data-libre» (un valor de partida que cambia solo) y, en formularios
// con filas que se añaden, «data-mas» (el botón, con el selector de las filas) y «data-quita» (el botón de cada fila).
const VIDA = 6 * 3600000, TOPE = 30, LARGO = 100000, PREFIJO = "borrador:";
const SECRETO = /clave|contrase|passw|secret|token|c[oó]digo|\bpin\b/i;

// Si el navegador no deja guardar nada, el portal sigue igual: lo que haga falta se queda en memoria.
for (const n of ["localStorage", "sessionStorage"]) {
  try { window[n].getItem(""); } catch {
    const m = new Map();
    Object.defineProperty(window, n, { configurable: true, value: { getItem: (k) => m.has(k) ? m.get(k) : null, setItem: (k, v) => { m.set(k, String(v)); }, removeItem: (k) => { m.delete(k); }, key: (i) => [...m.keys()][i] ?? null, get length() { return m.size; } } });
  }
}
// Y si está lleno, apuntar un ajuste no puede romper el botón que lo apunta.
const escribirYa = window.Storage?.prototype.setItem;
if (escribirYa) Storage.prototype.setItem = function (k, v) { try { escribirYa.call(this, k, v); } catch { /* lleno */ } };

const resumen = (t) => { let x = 2166136261; for (let i = 0; i < t.length; i++) x = Math.imul(x ^ t.charCodeAt(i), 16777619); return (x >>> 0).toString(36); };
const claves = () => { const l = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k?.startsWith(PREFIJO)) l.push(k); } return l; };
const leer = (k) => { try { const d = JSON.parse(localStorage.getItem(k)); return d && Date.now() - d.t < VIDA && Array.isArray(d.v) ? d : null; } catch { return null; } };
const quitar = (k) => { try { localStorage.removeItem(k); } catch { /* no había nada */ } };
// Fuera lo caducado; y si sobran, lo más antiguo.
function limpiar(sobran = 0) {
  try {
    const l = claves().map((k) => [k, leer(k)?.t || 0]).sort((a, b) => b[1] - a[1]);
    l.forEach(([k, t], i) => { if (!t || i >= TOPE - sobran) quitar(k); });
  } catch { /* sin almacenamiento */ }
}
function escribir(k, d) {
  const t = JSON.stringify(d); if (t.length > LARGO) return;
  if (localStorage.getItem(k) === null) limpiar(1);
  for (let vez = 0; vez < 2; vez++) {
    try { if (escribirYa && localStorage instanceof Storage) escribirYa.call(localStorage, k, t); else localStorage.setItem(k, t); return; } catch { limpiar(TOPE / 2); }
  }
}

let persona = "";
export function deQuien(yo) { persona = yo ? `${yo.id}.${yo.usuario}${yo.suplente ? ".suplente" : ""}` : ""; limpiar(); }
// Al salir a propósito: nada de lo escrito queda en el equipo.
export function olvidarTodo() { try { const mio = PREFIJO + persona.replace(/\.suplente$/, ""); for (const k of claves()) if (k.startsWith(mio + ":") || k.startsWith(mio + ".suplente:")) quitar(k); } catch { /* sin almacenamiento */ } }

// Qué elemento se ha pulsado para abrir el formulario: así el borrador de uno no sale en otro.
let origen = ["", "", false];
addEventListener("click", (ev) => {
  const b = ev.target.closest?.("button, a, [role=button]"); if (!b || b.closest("form")) return;
  const c = b.closest("[data-k], [data-id]:not(main), tr, li"), id = c?.dataset.k || c?.dataset.id;
  origen = [id || c?.firstElementChild?.textContent || "", b.getAttribute("aria-label") || b.textContent, !!id];
}, true);

const vetado = (x) => ["password", "file", "hidden", "submit", "button", "reset", "image", "search"].includes(x.type) || x.readOnly || /password|one-time-code|^cc-/.test(x.getAttribute("autocomplete") || "")
  || x.closest("[data-secreto], [data-sin-borrador]") || (x.type !== "checkbox" && x.type !== "radio" && x.tagName !== "SELECT" && SECRETO.test([x.name, x.id, x.getAttribute("aria-label"), x.placeholder, x.labels?.[0]?.textContent].join(" ")));
const marca = (x) => x.type === "checkbox" || x.type === "radio";
const valor = (x) => marca(x) ? (x.checked ? "1" : "0") : x.value;
const rotulo = (x) => ((marca(x) || x.tagName !== "SELECT" ? x.labels?.[0]?.textContent : x.labels?.[0]?.childNodes[0]?.textContent) || x.getAttribute("aria-label") || x.name || "un campo").trim().slice(0, 60);
function campos(f) {
  const m = new Map(), veces = new Map();
  for (const x of f.querySelectorAll("input, select, textarea")) {
    if (vetado(x)) continue;
    let id = x.name || x.dataset.k || x.getAttribute("aria-label") || (marca(x) ? x.labels?.[0]?.textContent : x.id) || x.type;
    if (x.type === "radio") id += "=" + (x.value === "on" ? x.labels?.[0]?.textContent : x.value);
    const n = veces.get(id) || 0; veces.set(id, n + 1); m.set(id + "#" + n, x);
  }
  return m;
}
function poner(x, v) {
  if (x.disabled || x.matches(":disabled")) return false;
  if (x.type === "radio" && v === "0") return true;
  if (marca(x)) x.checked = v === "1";
  else { const antes = x.value; x.value = v; if (x.tagName === "SELECT" && x.value !== v) { x.value = antes; return false; } }
  for (const t of ["input", "change"]) x.dispatchEvent(new Event(t, { bubbles: true }));
  return true;
}

const vivos = new WeakMap();
let enviando = null;                        // el último formulario enviado, mientras no se sabe cómo ha ido
export function enviado(f) { vivos.get(f)?.listo(); }
export function fallido(f, e) { if (!e?.red) vivos.get(f)?.dudoso(false); }
export function contestado() { enviando?.dudoso(false); enviando = null; }
export function descartar(donde) { for (const f of donde.matches("form") ? [donde] : donde.querySelectorAll("form")) enviado(f); }

export function recordar(f) {
  if (!persona || vivos.has(f) || f.method === "post" || f.closest("[data-sin-borrador]")) return;
  const dialogo = f.closest("dialog"), titulo = dialogo?.getAttribute("aria-label") || f.closest(".caja")?.querySelector("h1, h2, h3")?.textContent || "";
  const [elemento, pulsado, fijo] = dialogo ? origen : ["", f.closest("[data-id]:not(main)")?.dataset.id || f.className, false];
  const k = PREFIJO + persona + ":" + resumen(JSON.stringify([location.pathname, location.search, location.hash, elemento, pulsado, fijo ? "" : titulo, [...document.querySelectorAll("form")].filter((x) => x.closest("dialog") === dialogo).indexOf(f)]));
  // «inicial»: lo que traía cada campo al abrirlo. Los que aparecen después no tienen.
  const inicial = new Map([...campos(f)].map(([id, x]) => [id, x.dataset.libre !== undefined ? null : valor(x)]));
  const filas = () => [...f.querySelectorAll("[data-mas]")].map((b) => [b.dataset.mas, f.querySelectorAll(b.dataset.mas).length]), alPrincipio = new Map(filas());
  const base = () => Object.fromEntries([...inicial].filter(([, v]) => v !== null).map(([id, v]) => [id, resumen(v)]));
  // «escritos»: lo que se guarda. «esperan»: lo guardado cuyo campo aún no está. «chocan»: lo que no se ha puesto para no pisar.
  const escritos = new Map(), esperan = new Set(), chocan = new Set(), antes = [];
  let dudoso = false, restaurando = false, aviso = null;
  const s = {
    dudoso(x) { if (dudoso === x) return; dudoso = x; const d = leer(k); if (d) escribir(k, { ...d, n: x }); },
    listo() { for (const [id, x] of campos(f)) inicial.set(id, valor(x)); escritos.clear(); esperan.clear(); chocan.clear(); dudoso = false; quitar(k); aviso?.remove(); },
  };
  vivos.set(f, s);
  const aplicar = (id, x, v) => { const era = valor(x); if (!poner(x, v)) return false; antes.push([id, era]); return true; };
  // Lo guardado va al campo, si el campo sigue como estaba cuando se escribió.
  const reponer = (id, x) => {
    const [, v, habia] = escritos.get(id); esperan.delete(id);
    const ahora = valor(x); if (ahora === v) return;
    if (habia !== null && resumen(ahora) !== habia || !aplicar(id, x, v)) chocan.add(id); else chocan.delete(id);
  };
  const anotar = () => {
    if (restaurando || !persona || !k.startsWith(PREFIJO + persona + ":") || !f.isConnected) return;
    const l = campos(f);
    if (esperan.size) {                     // campos que han aparecido después: el paso siguiente, otra opción
      restaurando = true; for (const id of [...esperan]) if (l.has(id)) reponer(id, l.get(id)); restaurando = false;
    }
    if (f.querySelector("[data-mas]")) for (const id of escritos.keys()) if (!l.has(id) && !esperan.has(id) && !chocan.has(id)) escritos.delete(id);      // una fila quitada
    for (const [id, x] of campos(f)) {
      const ahora = valor(x), era = inicial.get(id);
      if (era === ahora || (era == null && ahora === "")) { if (!chocan.has(id)) escritos.delete(id); }
      else { chocan.delete(id); escritos.set(id, [id, ahora, era == null ? null : resumen(era), rotulo(x)]); }
    }
    const m = filas().filter(([sel, n]) => n !== alPrincipio.get(sel));
    if (escritos.size || m.length) escribir(k, { t: Date.now(), v: [...escritos.values()], m, b: base(), n: dudoso }); else quitar(k);
  };
  for (const t of ["input", "change"]) f.addEventListener(t, anotar);
  f.addEventListener("click", () => queueMicrotask(anotar));         // filas añadidas o quitadas y botones que rellenan
  f.addEventListener("submit", () => { anotar(); if (f.dataset.pasos !== undefined) return; enviando = s; s.dudoso(true); }, true);

  const d = leer(k); if (!d) return;
  restaurando = true;
  for (const c of d.v) { escritos.set(c[0], c); esperan.add(c[0]); }
  for (const [sel, n] of d.m || []) {
    const b = [...f.querySelectorAll("[data-mas]")].find((x) => x.dataset.mas === sel);
    for (let i = 0; b && i < 100 && f.querySelectorAll(sel).length < n; i++) b.click();
  }
  // En varias vueltas: elegir algo puede hacer aparecer los campos siguientes.
  for (let vuelta = 0; vuelta < 3; vuelta++) for (const id of [...esperan]) { const x = campos(f).get(id); if (x) reponer(id, x); }
  restaurando = false; dudoso = !!d.n;
  const faltan = f.dataset.pasos === undefined ? [...esperan] : [];
  for (const id of faltan) chocan.add(id);
  if (!antes.length && !chocan.size) return;       // ya está todo así

  const cambiado = chocan.size > 0 || Object.entries(d.b || {}).some(([id, h]) => inicial.get(id) != null && resumen(inicial.get(id)) !== h);
  const nuevo = (t, clase, ...hijos) => { const e = document.createElement(t); if (clase) e.className = clase; e.append(...hijos); return e; };
  const boton = (texto, hacer) => { const b = nuevo("button", "suave", texto); b.type = "button"; b.addEventListener("click", (ev) => { ev.stopPropagation(); hacer(); }); return b; };
  const dicho = (v) => v === "0" ? "desmarcado la casilla" : v === "1" ? "marcado la casilla" : `escrito «${v.length > 200 ? v.slice(0, 200) + "…" : v}»`;
  const lista = nuevo("ul", null, ...[...chocan].map((id) => nuevo("li", null, `${escritos.get(id)[3]}: habías ${dicho(escritos.get(id)[1])}`)));
  const mio = chocan.size > 0 && boton("Poner lo mío", () => {
    const l = campos(f); restaurando = true; for (const id of [...chocan]) if (l.has(id) && aplicar(id, l.get(id), escritos.get(id)[1])) chocan.delete(id); restaurando = false;
    mio.remove(); lista.remove(); anotar();
  });
  aviso = nuevo("div", "nota borrador", nuevo("strong", null, "Borrador: lo que habías escrito."),
    cambiado ? nuevo("p", null, chocan.size ? "Ha cambiado desde entonces y se deja lo de ahora:" : "Ha cambiado desde entonces: revísalo antes de enviar.") : "",
    chocan.size ? lista : "", dudoso ? nuevo("p", null, "El envío anterior no se llegó a confirmar. Mira que no esté ya hecho antes de repetirlo.") : "",
    nuevo("div", "fila", mio || "", boton("Descartar", () => {
      restaurando = true;
      const l = campos(f); for (const [id, v] of antes.reverse()) { const x = l.get(id); if (x) { if (x.type === "radio" && v === "1") x.checked = true; poner(x, v); } }
      for (const [sel] of d.m || []) { const n = alPrincipio.get(sel) ?? 0; for (const fila of [...f.querySelectorAll(sel)].slice(n).reverse()) fila.querySelector("[data-quita]")?.click(); }
      antes.length = 0; s.listo(); restaurando = false;
      f.querySelector("input, select, textarea")?.focus();
    })));
  aviso.dataset.propio = ""; aviso.setAttribute("role", "status");
  f.prepend(aviso);
}
