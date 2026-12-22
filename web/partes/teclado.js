// Escribir texto en el escritorio como si se pulsara un teclado español: la máquina recibe teclas, no letras.
// Sirve para teclados táctiles, que dan el texto ya hecho («á», «@»). Lo que no está en el teclado va por el portapapeles.
const T = new Map();
const pon = (code, ...nivel) => nivel.forEach((c, i) => { if (c) T.set(c, [[code, ["", "s", "g"][i]]]); });
"abcdefghijklmnopqrstuvwxyz".split("").forEach((c) => pon("Key" + c.toUpperCase(), c, c.toUpperCase()));
[["1", "!", "|"], ["2", '"', "@"], ["3", "·", "#"], ["4", "$", "~"], ["5", "%"], ["6", "&", "¬"], ["7", "/"], ["8", "("], ["9", ")"], ["0", "="]].forEach((l) => pon("Digit" + l[0], ...l));
pon("Backquote", "º", "ª", "\\"); pon("Minus", "'", "?"); pon("Equal", "¡", "¿"); pon("BracketLeft", "", "", "["); pon("BracketRight", "+", "*", "]"); pon("Semicolon", "ñ", "Ñ");
pon("Quote", "", "", "{"); pon("Backslash", "ç", "Ç", "}"); pon("IntlBackslash", "<", ">"); pon("Comma", ",", ";"); pon("Period", ".", ":"); pon("Slash", "-", "_"); pon("Space", " "); T.set("€", [["KeyE", "g"]]);
T.set("\n", [["Enter", ""]]); T.set("\t", [["Tab", ""]]); T.set("\b", [["Backspace", ""]]);
for (const [muerta, suelta, letras] of [[["Quote", ""], "´", "áéíóúýÁÉÍÓÚÝ"], [["Quote", "s"], "¨", "äëïöüÄËÏÖÜ"], [["BracketLeft", ""], "`", "àèìòùÀÈÌÒÙ"], [["BracketLeft", "s"], "^", "âêîôûÂÊÎÔÛ"]]) {
  T.set(suelta, [muerta, ["Space", ""]]);
  for (const l of letras) T.set(l, [muerta, ...T.get(l.normalize("NFD")[0])]);
}
const SIMBOLO = { Enter: 0xff0d, Tab: 0xff09, Backspace: 0xff08, Escape: 0xff1b, Delete: 0xffff, Insert: 0xff63, Home: 0xff50, ArrowLeft: 0xff51, ArrowUp: 0xff52, ArrowRight: 0xff53, ArrowDown: 0xff54, PageUp: 0xff55, PageDown: 0xff56, End: 0xff57, PrintScreen: 0xff61,
  ControlLeft: 0xffe3, AltLeft: 0xffe9, ShiftLeft: 0xffe1, AltRight: 0xfe03, MetaLeft: 0xffeb, Space: 0x20, ...Object.fromEntries([...Array(12)].map((_, i) => ["F" + (i + 1), 0xffbe + i])) };
const simbolo = (code, mayus) => SIMBOLO[code] || (code.startsWith("Key") ? code.charCodeAt(3) + (mayus ? 0 : 32) : code.startsWith("Digit") ? code.charCodeAt(5) : 0x20);
const MOD = { s: "ShiftLeft", g: "AltRight" };
export const abajo = (rfb, code, si, mayus) => rfb.sendKey(simbolo(code, mayus), code, si);
// Combinación completa, por ejemplo pulsar(rfb, ["ControlLeft", "AltLeft", "Delete"]).
export function pulsar(rfb, codes) {
  const mayus = codes.includes("ShiftLeft");
  codes.forEach((c) => abajo(rfb, c, true, mayus)); [...codes].reverse().forEach((c) => abajo(rfb, c, false, mayus));
}
let turno = Promise.resolve();
export function escribir(rfb, texto, sujetas = []) {
  for (const c of texto.normalize("NFC").replace(/\r\n?/g, "\n").replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/\u00a0/g, " ")) {
    const pasos = T.get(c);
    if (pasos) turno = turno.then(() => pasos.forEach(([code, m]) => pulsar(rfb, [...sujetas, ...(m ? [MOD[m]] : []), code])));
    else turno = turno.then(async () => { rfb.clipboardPasteFrom(c); await new Promise((r) => setTimeout(r, 120)); pulsar(rfb, ["ControlLeft", "KeyV"]); await new Promise((r) => setTimeout(r, 120)); });
  }
  return turno;
}
// Un campo oculto recoge lo que escribe el teclado táctil. Se compara con lo anterior: así valen el corrector, las tildes y el borrado.
export function tactil(campo, alEscribir) {
  const RELLENO = "_".repeat(60); let antes;
  const limpiar = () => { campo.value = antes = RELLENO; campo.setSelectionRange?.(RELLENO.length, RELLENO.length); };
  campo.addEventListener("focus", limpiar);
  campo.addEventListener("input", (ev) => {
    const ahora = campo.value; let i = 0;
    while (i < antes.length && antes[i] === ahora[i]) i++;
    alEscribir("\b".repeat([...antes.slice(i)].length) + ahora.slice(i)); antes = ahora;
    if (!ev.isComposing && (ahora.length > 200 || ahora.length < 20 || ahora.endsWith("\n"))) limpiar();
  });
  limpiar();
}
