// Traer un disco ya hecho, por ejemplo de VirtualBox: subir, ver qué se ha reconocido y crear un escritorio propio con él.
import { icono } from "../dibujos.js";
import { api, avisar, boton, campo, cinta, confirmar, datos, dialogo, ganchos, gb, h, numeros, pintar, refrescar, vacio } from "../nucleo.js";
import { trozo } from "./equipos.js";

const GB = 2 ** 30;
const peso = (b) => b >= GB ? (b / GB).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.max(1, Math.round(b / 2 ** 20)).toLocaleString("es-ES") + " MB";
const SISTEMAS = [["linux", "Linux"], ["win10", "Windows 10"], ["win11", "Windows 11"], ["winserver", "Windows Server"]];
const FIRMWARES = [["bios", "BIOS clásica"], ["uefi", "UEFI"], ["segura", "UEFI con arranque seguro"]];
const BUSES = [["sata", "SATA: arranca casi siempre"], ["virtio", "Virtio: más rápido, pide controladores"]];
const TARJETAS = [["e1000e", "Intel: funciona casi siempre"], ["virtio", "Virtio: más rápida, pide controladores"]];
const VIDEOS = [["vga", "Estándar: funciona siempre"], ["virtio", "Virtio: la mejor en Linux"], ["qxl", "QXL"]];

let lista = null, anterior = "", reloj = 0;
const subidas = new Map();                  // id → { archivo, hecho, parada, xhr }. Vive mientras no se recargue la página
addEventListener("beforeunload", (ev) => { if ([...subidas.values()].some((s) => !s.parada)) ev.preventDefault(); });
const aqui = () => location.hash.slice(1) === "traer";

async function cargar() {
  clearTimeout(reloj);
  let r;
  try { r = await api("traidos"); } catch (e) { if (!lista) { avisar(e.message, true); if (aqui()) reloj = setTimeout(cargar, 15000); return; } r = lista; }
  const nueva = JSON.stringify(r);
  if (nueva !== anterior) { anterior = nueva; lista = r; if (aqui()) pintar(true); }
  const activo = lista?.traidos.some((t) => ["preparando", "copiando", "subiendo"].includes(t.estado));
  clearTimeout(reloj);
  if (aqui()) reloj = setTimeout(cargar, activo ? 1200 : 6000);
}

function avance(id, s) {
  const e = document.querySelector(`[data-traido="${id}"]`); if (!e) return;
  e.querySelector("progress").value = s.hecho; e.querySelector("span").textContent = `Subiendo: ${Math.floor(100 * s.hecho / s.archivo.size)} % de ${peso(s.archivo.size)}`;
}
async function subir(id, archivo, desde, tam) {
  const s = { archivo, hecho: desde, parada: false }; let fallos = 0;
  subidas.set(id, s); cargar();
  while (!s.parada) {
    try {
      const [estado, d] = await trozo(`/api/traidos/${id}/datos`, archivo.slice(desde, desde + tam), desde, s, () => avance(id, s));
      if (estado === 200 || (estado === 409 && Number.isInteger(d.recibido))) { if (d.recibido > desde) fallos = 0; desde = s.hecho = d.recibido; }
      else if (estado === 507 || (estado < 500 && estado !== 409)) { avisar(d.error || "No se ha podido subir.", true); break; }
      else throw new Error("corte");
      if (d.listo) { avisar(`«${archivo.name}» ha llegado. Ahora se convierte.`); break; }
    } catch {
      if (s.parada) break;
      if (++fallos > 12) { s.parada = true; avisar("La subida se ha detenido por falta de conexión. Pulsa «Continuar» cuando vuelva.", true); break; }
      await new Promise((r) => setTimeout(r, Math.min(20000, 1000 * 2 ** fallos)));
      try { desde = (await api("traidos")).traidos.find((t) => t.id === id)?.recibido ?? desde; } catch { /* se vuelve a probar */ }
    }
  }
  if (!s.parada) subidas.delete(id);
  cargar();
}
const TROZO = 64 * 2 ** 20;
function parar(t) { const s = subidas.get(t.id); if (s) { s.parada = true; s.xhr?.abort(); } pintar(); }
function continuar(t) {
  const sigue = (archivo) => {
    if (archivo.size !== t.tam || archivo.name !== t.archivo) return avisar(`Elige el mismo archivo: «${t.archivo}».`, true);
    const ahora = lista.traidos.find((x) => x.id === t.id);
    subir(t.id, archivo, ahora?.recibido ?? t.recibido, TROZO);
  };
  const s = subidas.get(t.id);
  if (s) return sigue(s.archivo);
  const i = h("input", { type: "file", hidden: true, onchange: () => { if (i.files[0]) sigue(i.files[0]); i.remove(); } });
  document.body.append(i); i.click();
}

function anadir() {
  let elegido = null;
  const rotulo = h("span", {}, h("strong", {}, "Elige el disco o suéltalo aquí"), h("small", {}, "VDI, VMDK, VHD, VHDX, QCOW2, RAW u OVA"));
  const pon = (x) => { if (!x) return; elegido = x; rotulo.replaceChildren(h("strong", {}, x.name), h("small", {}, peso(x.size))); };
  const suelta = h("label", { class: "zona-suelta", ondragover: (ev) => { ev.preventDefault(); suelta.classList.add("encima"); }, ondragleave: () => suelta.classList.remove("encima"), ondrop: (ev) => { ev.preventDefault(); suelta.classList.remove("encima"); pon(ev.dataTransfer.files[0]); } },
    icono("subir"), rotulo, h("input", { type: "file", "aria-label": "Disco", accept: ".vdi,.vmdk,.vhd,.vhdx,.qcow2,.qcow,.raw,.img,.ova", onchange: (ev) => pon(ev.target.files[0]) }));
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, "Subir");
  const d = dialogo("Traer un disco", h("p", { class: "tenue" }, "Apaga del todo la máquina antes de sacar su disco. Si tiene instantáneas, exporta la máquina como OVA o haz una clonación completa."),
    h("form", { onsubmit: async (ev) => {
      ev.preventDefault(); error.hidden = true; enviar.disabled = true;
      try {
        if (!elegido) throw new Error("Elige un archivo.");
        const r = await api("traidos", "POST", { archivo: elegido.name, tam: elegido.size });
        d.close(); subir(r.id, elegido, 0, r.trozo);
      } catch (e) { error.textContent = e.message; error.hidden = false; enviar.disabled = false; }
    } }, suelta, error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar)));
}

const cerca = (n, l) => l.reduce((a, b) => Math.abs(b - n) < Math.abs(a - n) ? b : a);
const nombreDe = (archivo) => archivo.replace(/\.[a-z0-9]{2,5}$/i, "").slice(0, 40);
function reconocido(i) {
  const dato = (k, v) => v && h("div", { class: "dato" }, h("dt", {}, k), h("dd", {}, v));
  return h("dl", { class: "mas-datos" }, dato("Formato", i.formato), dato("Disco", `${Math.ceil(i.virtual_bytes / GB)} GB (ocupa ${peso(i.ocupa)})`),
    dato("Memoria", i.ram && gb(i.ram)), dato("Procesadores", i.cpu && String(i.cpu)), dato("Arranque", i.uefi === null ? null : i.uefi ? "UEFI" : "BIOS"), dato("Sistema", i.windows === null ? null : i.windows ? "Windows" : "Linux"));
}
function crear(t) {
  const i = t.info, windows = i.windows === true;
  const ram = cerca(i.ram || (windows ? 4096 : 2048), datos.rams), cpu = cerca(i.cpu || 2, datos.cpus);
  const avisoWindows = h("p", { class: "nota guia" }, "Un Windows que viene de VirtualBox no trae los controladores virtio: deja el disco en SATA y la red en Intel, o no arrancará o se quedará sin red. Cuando esté dentro puedes instalar los controladores y cambiarlos. Puede que pida activarse de nuevo. Para hacerlo plantilla hay que prepararlo antes, como cualquier Windows."),
    avisoOnce = h("p", { class: "nota guia" }, "Windows 11 arranca siempre con UEFI, arranque seguro y TPM. Si se instaló con BIOS, no arrancará así: elige Windows 10."),
    avisoLinux = h("p", { class: "nota guia" }, "Si no arranca, deja el disco en SATA. La tarjeta de red cambia de nombre (ya no se llamará enp0s3): si se queda sin red, revisa su configuración.");
  const firmware = h("div", {}, campo(["firmware", "Arranque", { opciones: FIRMWARES, value: i.uefi ? "uefi" : "bios" }]));
  const segun = (so) => { avisoWindows.hidden = !so.startsWith("win"); avisoLinux.hidden = so !== "linux"; avisoOnce.hidden = so !== "win11"; firmware.hidden = so === "win11"; };
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), enviar = h("button", { type: "submit" }, "Crear escritorio");
  const f = h("form", { onchange: (ev) => { if (ev.target.name === "so") segun(ev.target.value); }, onsubmit: async (ev) => {
    ev.preventDefault(); error.hidden = true; enviar.disabled = true;
    try {
      await api(`traidos/${t.id}/crear`, "POST", numeros(Object.fromEntries(new FormData(f))));
      d.close(); await refrescar(); location.hash = ""; avisar("Se está creando el escritorio. Enciéndelo para probarlo y, cuando esté bien, elige «Guardar como plantilla» en su menú.");
    } catch (e) { error.textContent = e.message; error.hidden = false; enviar.disabled = false; }
  } }, campo(["nombre", "Nombre", { value: nombreDe(t.archivo), maxlength: 40 }]),
    h("div", { class: "dos" }, campo(["so", "Sistema", { opciones: SISTEMAS, value: windows ? "win10" : "linux" }]), firmware),
    h("div", { class: "dos" }, campo(["ram", "Memoria", { opciones: datos.rams.map((r) => [String(r), gb(r)]), value: String(ram) }]), campo(["cpu", "Procesadores", { opciones: datos.cpus.map((c) => [String(c), String(c)]), value: String(cpu) }])),
    campo(["red", "Red", { opciones: [["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]], value: "internet" }]),
    h("div", { class: "dos" }, campo(["disco_bus", "Conexión del disco", { opciones: BUSES, value: "sata" }]), campo(["tarjeta_red", "Tarjeta de red", { opciones: TARJETAS, value: "e1000e" }])),
    campo(["video", "Tarjeta gráfica", { opciones: VIDEOS, value: "vga" }]),
    avisoWindows, avisoOnce, avisoLinux, h("p", { class: "nota guia" }, "Desinstala las Guest Additions de VirtualBox desde dentro: aquí sobran y pueden estropear la pantalla."),
    error, h("div", { class: "fila pie" }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"), enviar));
  segun(windows ? "win10" : "linux");
  const d = dialogo("Crear escritorio con el disco", reconocido(i), f);
}

function quitar(t) {
  confirmar(`Quitar «${t.archivo}»`, "Se borra lo que se ha subido al portal. El archivo de tu ordenador no se toca.", "Quitar", async () => {
    parar(t); subidas.delete(t.id);
    try { await api("traidos/" + t.id, "DELETE"); avisar("Disco quitado."); } catch (e) { avisar(e.message, true); }
    cargar();
  });
}
function fila(t) {
  const s = subidas.get(t.id), sube = t.estado === "subiendo", activa = sube && s && !s.parada, hecho = s ? Math.max(s.hecho, t.recibido) : t.recibido;
  const barra = (valor, max, texto, k) => h("div", { class: "avance-medio", "data-traido": k }, h("progress", { max, value: valor, "aria-label": "Progreso de " + t.archivo }), h("span", {}, texto));
  return h("article", { class: "medio" }, h("span", { class: "dibujo" + (t.estado === "error" ? " mal" : "") }, icono("disquete")),
    h("div", { class: "que" }, h("h3", {}, t.archivo), h("p", { class: "tenue" }, [peso(t.tam), !t.mio && t.dueno_nombre, t.info && t.info.formato].filter(Boolean).join(" · ")),
      sube && barra(hecho, t.tam || 1, `${activa ? "Subiendo: " : ""}${Math.floor(100 * hecho / t.tam)} % de ${peso(t.tam)}`, activa ? t.id : null),
      t.estado === "preparando" && barra(t.pct, 100, t.pct ? `Convirtiendo: ${t.pct} %` : "Comprobando el disco…", null),
      t.estado === "copiando" && barra(t.pct, 100, `Creando el escritorio: ${t.pct} %`, null),
      t.estado === "listo" && h("p", {}, "Listo para crear un escritorio."),
      t.aviso && h("p", { class: "nota mal", role: t.estado === "error" ? "alert" : null }, t.aviso),
      sube && !activa && t.mio && h("p", { class: "nota" }, "Sin terminar. Continúa con el mismo archivo antes de dos días o se descartará.")),
    h("div", { class: "fila acciones" }, t.estado === "listo" && t.mio && boton("mas", "Crear escritorio", "suave", () => crear(t), { "data-k": "tc" + t.id }),
      activa && h("button", { class: "suave", "data-k": "td" + t.id, onclick: () => parar(t) }, "Detener"),
      sube && !activa && t.mio && h("button", { "data-k": "tt" + t.id, onclick: () => continuar(t) }, "Continuar"),
      h("button", { class: "suave", "data-k": "tq" + t.id, "aria-label": "Quitar " + t.archivo, onclick: () => quitar(t) }, "Quitar")));
}
function ver() {
  if (!lista) { cargar(); return [cinta("Traer un disco", "Usa aquí una máquina que ya tienes hecha"), h("p", { class: "tenue" }, "Cargando…")]; }
  const alta = () => boton("subir", "Traer un disco", null, anadir, { "data-k": "tn" });
  if (!lista.traidos.length) return [cinta("Traer un disco", "Usa aquí una máquina que ya tienes hecha"), vacio("Sin volver a instalar", `Sube el disco de una máquina de VirtualBox, VMware o Hyper-V (o un OVA), de hasta ${lista.max_gb} GB por dentro. Sale un escritorio tuyo para probarlo y luego hacerlo plantilla.`, h("div", { class: "fila centro" }, alta()))];
  return [cinta("Traer un disco", "Usa aquí una máquina que ya tienes hecha"), h("div", { class: "util" }, h("p", { class: "tenue" }, "Lo que no uses en dos días se borra."), h("span", { class: "hueco" }), alta()), h("div", { class: "medios" }, lista.traidos.map(fila))];
}
ganchos.vistas.push({ id: "traer", titulo: "Traer un disco", icono: "subir", rol: "docente", seccion: "Docencia", orden: 31, ver, al_entrar: () => { anterior = ""; cargar(); } });
ganchos.salir?.push(() => { clearTimeout(reloj); lista = null; anterior = ""; subidas.clear(); });
