// Sonido del escritorio en el navegador: trozos de 16 bits estéreo que llegan por su propio WebSocket.
// Sin AudioWorklet a propósito: los navegadores solo lo dan con HTTPS, y el portal también se usa por HTTP en la red local.
// Cada trozo se programa a continuación del anterior, con la muestra exacta, y suena en el hilo de audio aunque la página esté ocupada.
const FREC = 48000, MIN = 0.045, MAX = 0.25;
export class Sonido {
  constructor(url, protocolos = []) {
    this.url = url; this.protocolos = protocolos; this.quiere = false; this.sigue = 0; this.colchon = MIN; this.cortes = 0; this.ultimo = 0; this.bajo = []; this.vol = 1; this.alCambiar = () => {};
  }
  get suena() { return this.quiere && this.ctx?.state === "running" && this.ws?.readyState === 1; }
  volumen(v) { this.vol = v; if (this.gan) this.gan.gain.setTargetAtTime(v * v, this.ctx.currentTime, 0.02); }      // al cuadrado: así lo percibe el oído
  // Hay que llamarla desde un clic o una tecla: es lo que exigen los navegadores para empezar a sonar.
  async encender() {
    this.quiere = true;
    if (!this.ctx) {
      this.ctx = new AudioContext({ sampleRate: FREC, latencyHint: "interactive" });
      this.gan = this.ctx.createGain(); this.gan.gain.value = this.vol ** 2; this.gan.connect(this.ctx.destination);
      this.ctx.onstatechange = () => this.alCambiar();
    }
    this.ctx.resume();
    this.conectar();
  }
  apagar() { this.quiere = false; clearTimeout(this.reloj); this.ws?.close(); this.ws = null; this.ctx?.suspend(); this.alCambiar(); }
  conectar() {
    clearTimeout(this.reloj);
    if (!this.quiere || this.ws?.readyState <= 1) return;
    const ws = this.ws = new WebSocket(this.url, this.protocolos);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => this.alCambiar();
    ws.onmessage = (m) => this.trozo(new Int16Array(m.data));
    ws.onclose = () => { if (this.ws !== ws) return; this.ws = null; this.alCambiar(); if (this.quiere) this.reloj = setTimeout(() => this.conectar(), 3000); };
  }
  trozo(d) {
    if (this.ctx.state !== "running" || d.length < 2) return;       // los hay de una o dos muestras, y también cuentan
    const ahora = this.ctx.currentTime, seguido = performance.now() - this.ultimo < 200;
    this.ultimo = performance.now();
    let margen = this.sigue / FREC - ahora;
    if (margen < 0.004) {                                   // empieza a sonar, o ha llegado tarde
      if (seguido) { this.cortes++; this.colchon = Math.min(MAX, this.colchon + 0.02); }
      this.sigue = Math.ceil((ahora + this.colchon) * FREC); this.bajo = []; margen = this.colchon;
    } else if (margen > this.colchon + 0.2) return;         // demasiado retraso acumulado: se salta
    // Los relojes del servidor y de la tarjeta de sonido no van iguales. Se corrige estirando o encogiendo menos del 1 %, que no se oye.
    this.bajo.push(margen); if (this.bajo.length > 100) this.bajo.shift();
    const peor = this.bajo.length === 100 ? Math.min(...this.bajo) : this.colchon * 0.6, n = d.length >> 1;
    const m = n < 128 ? n : peor > this.colchon + 0.01 ? n - Math.ceil(n / 128) : peor < this.colchon * 0.25 ? n + Math.ceil(n / 128) : n;
    const b = this.ctx.createBuffer(2, m, FREC);
    for (let c = 0; c < 2; c++) {
      const s = b.getChannelData(c);
      if (m === n) for (let i = 0; i < n; i++) s[i] = d[2 * i + c] / 32768;
      else for (let i = 0; i < m; i++) { const x = i * n / m, j = x | 0, k = Math.min(j + 1, n - 1), f = x - j; s[i] = (d[2 * j + c] * (1 - f) + d[2 * k + c] * f) / 32768; }
    }
    const f = this.ctx.createBufferSource(); f.buffer = b; f.connect(this.gan); f.start(this.sigue / FREC); this.sigue += m;
  }
}
