// Busca en la ayuda como habla la gente: sin tildes, con frases hechas («no va») y perdonando una letra.
const llano = (t) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9ç]+/g, " ").trim();
const VACIAS = new Set("a al algo como con cual cuando de del donde el ella en es esta este esto estan ha haber hacer hago han hay he la las le lo los me mi mis no o para pero por porque puedo que quiero se si sin son su sus te tengo todo tu un una uno va ya y yo".split(" "));
const raiz = (p) => { const r = p.replace(/(isimo|isima|ando|iendo|ados|adas|idos|idas|ado|ada|ido|ida|ar|er|ir|es|as|os|a|o|e|s)$/, ""); return r.length > 2 ? r : p; };
// ¿Son iguales salvo una letra cambiada, de más, de menos o dos bailadas?
export function casi(a, b) {
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0; while (i < a.length && a[i] === b[i]) i++;
  const x = a.slice(i), y = b.slice(i);
  return x.slice(1) === y.slice(1) || x === y.slice(1) || x.slice(1) === y || x.length > 1 && x[0] === y[1] && x[1] === y[0] && x.slice(2) === y.slice(2);
}
const texto = (l) => l.map((x) => typeof x === "string" ? x : x.boton || x.orden || "").join(" ");
const fichas = new WeakMap();
function ficha(p) {
  if (!fichas.has(p)) fichas.set(p, { frases: p.palabras.map(llano), zonas: [[6, p.titulo], [4, p.palabras.join(" ")], [2, texto(p.consigue)], [1, [...p.pasos.map(texto), ...p.falla.map((f) => texto(f.que) + " " + texto(f.haz))].join(" ")]].map(([peso, t]) => [peso, [...new Set(llano(t).split(" "))].filter((x) => !VACIAS.has(x))]) });
  return fichas.get(p);
}
export function puntos(p, consulta) {
  const q = llano(consulta), { frases, zonas } = ficha(p), palabras = q.split(" ").filter((x) => x && !VACIAS.has(x));
  if (!q) return 0;
  const junto = ` ${q} `, frase = Math.max(0, ...frases.map((f) => f === q ? 30 : junto.includes(` ${f} `) ? 12 + f.length : q.length > 3 && (` ${f} `).includes(` ${q}`) ? 12 : 0));
  let suma = 0, dadas = 0;
  for (const x of palabras) {
    const mejor = Math.max(0, ...zonas.map(([peso, l]) => l.some((y) => y === x || raiz(y) === raiz(x) || x.length > 2 && y.startsWith(x)) ? peso : x.length > 4 && l.some((y) => casi(x, y)) ? peso / 2 : 0));
    suma += mejor; dadas += mejor > 0;
  }
  return frase + (palabras.length ? suma * dadas / palabras.length : 0);
}
// «paginas» llega con lo de quien pregunta delante: a igualdad de puntos, se respeta.
export const buscar = (paginas, consulta) => paginas.map((p) => [puntos(p, consulta), p]).filter(([n]) => n >= 1).sort((a, b) => b[0] - a[0]).filter(([n], i, l) => n >= l[0][0] / 4).map(([, p]) => p);
