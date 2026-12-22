"""Conmutador de las redes de prácticas. Proceso aparte, sin privilegios y sin tocar el equipo.

Cada tarjeta de prácticas es un <interface type='udp'> de QEMU: sus tramas viajan como datos entre dos puertos UDP de 127.0.0.1.
Aquí llegan todas por un solo puerto; el de origen dice de qué tarjeta son, y solo salen hacia tarjetas de la misma red.
El núcleo del servidor nunca ve esas tramas como red: no hay puente, dirección ni ruta por la que llegar a él o a la red local.
Órdenes por la entrada estándar, una línea JSON con todo cada vez. Si se cierra (el portal ha terminado), acaba."""
import ipaddress, json, socket, struct, sys, threading, time

TODOS = b"\xff" * 6
MAC_SERVICIO = bytes.fromhex("525401000001")        # contesta al DHCP; no hay ninguna máquina detrás
MAXIMO = 9018
TRAMAS = 40000               # por segundo y tarjeta
APRENDE, CADUCA = 256, 300   # direcciones ajenas que se recuerdan de cada tarjeta, y segundos sin oírlas hasta olvidarlas


def suma(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    return ~s & 0xffff


def ipv4(origen, destino, proto, carga, ttl=64):
    c = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(carga), 0, 0, ttl, proto, 0, origen, destino)
    return c[:10] + struct.pack("!H", suma(c)) + c[12:] + carga


def dhcp(trama, ip, servidor, prefijo, rutas=()):
    """Respuesta a una petición DHCP, o None. La trama viene de una máquina: no se da nada por bueno."""
    if len(trama) < 14 + 20 + 8 + 240 or trama[12:14] != b"\x08\0" or trama[23] != 17:
        return None
    u = 14 + (trama[14] & 15) * 4
    if u < 34 or trama[u + 2:u + 4] != b"\0\x43":
        return None
    b = trama[u + 8:]
    if len(b) < 240 or b[0] != 1 or b[1:3] != b"\1\6" or b[236:240] != b"\x63\x82\x53\x63":
        return None
    op, i = {}, 240
    while i + 1 < len(b) and b[i] != 255:
        if b[i] == 0:
            i += 1
            continue
        op[b[i]] = b[i + 2:i + 2 + b[i + 1]]
        i += 2 + b[i + 1]
    tipo, mia, yo = op.get(53, b""), ipaddress.ip_address(ip).packed, ipaddress.ip_address(servidor).packed
    if op.get(54) not in (None, yo):
        return None
    if tipo == b"\1":
        respuesta = 2
    elif tipo == b"\3":
        pedida = op.get(50) or (b[12:16] if any(b[12:16]) else mia)
        respuesta = 5 if pedida == mia else 6
    else:
        return None
    ops = bytes((53, 1, respuesta, 54, 4)) + yo
    if respuesta != 6:
        plazo = 12 * 3600
        ops += struct.pack("!BBIBBIBBI", 51, 4, plazo, 58, 4, plazo // 2, 59, 4, plazo * 7 // 8)
        ops += b"\1\4" + ipaddress.ip_network(f"0.0.0.0/{prefijo}").netmask.packed
        if rutas:       # opción 121: rutas sin puerta por defecto
            r = b"".join(bytes((n.prefixlen,)) + n.network_address.packed[:(n.prefixlen + 7) // 8] + yo for n in map(ipaddress.ip_network, rutas))
            ops += bytes((121, len(r))) + r
    cuerpo = (b"\2\1\6\0" + b[4:8] + b"\0\0" + b[10:12] + b[12:16] + (b"\0" * 4 if respuesta == 6 else mia) + yo + b[24:28] + b[28:44]
              + b"\0" * 192 + b"\x63\x82\x53\x63" + ops + b"\xff")
    cuerpo += b"\0" * max(0, 300 - len(cuerpo))
    udp = struct.pack("!HHHH", 67, 68, 8 + len(cuerpo), 0) + cuerpo
    destino = b"\xff" * 4 if respuesta == 6 or b[10] & 0x80 or not any(b[12:16]) else b[12:16]
    return (TODOS if destino == b"\xff" * 4 else trama[6:12]) + MAC_SERVICIO + b"\x08\0" + ipv4(yo, destino, 17, udp)


def arp(trama, servidor):
    """Contesta a quien pregunta por la dirección del servicio (hace falta para renovar)."""
    yo = ipaddress.ip_address(servidor).packed
    if trama[12:14] == b"\x08\x06" and trama[14:22] == b"\0\1\x08\0\6\4\0\1" and trama[38:42] == yo:
        return trama[6:12] + MAC_SERVICIO + b"\x08\x06\0\1\x08\0\6\4\0\2" + MAC_SERVICIO + yo + trama[22:32]


def carga(trama):
    """(tipo, dónde empieza) de lo que lleva dentro, sin la etiqueta de VLAN 0 ni la envoltura SNAP: hay sistemas que las quitan y la atienden igual."""
    i = 12
    while True:
        tipo, v = trama[i:i + 2], trama[i + 2:i + 4]
        if tipo in (b"\x81\0", b"\x88\xa8") and len(v) == 2 and v[0] & 15 == v[1] == 0:
            i += 4
        elif tipo < b"\6\0" and trama[i + 2:i + 8] == b"\xaa\xaa\3\0\0\0":
            i += 8
        else:
            return tipo, i + 2


def suplanta(trama, mia, dadas):
    """¿Dice venir de una dirección que hemos dado a otra tarjeta (o de la nuestra), o reparte direcciones? Las puestas a mano no se miran,
    ni las de fuera del rango: por ahí pasan los enrutadores."""
    tipo, i = carga(trama)
    if tipo == b"\x08\x06":
        ip = trama[i + 14:i + 18]
        return ip != mia and ip in dadas
    if tipo != b"\x08\0" or len(trama) < i + 20:
        return False
    ip = trama[i + 12:i + 16]
    if ip != mia and ip in dadas:
        return True
    u = i + (trama[i] & 15) * 4
    return trama[i + 9] == 17 and trama[u + 2:u + 4] == b"\0\x44" and not trama[i + 6] & 31 and not trama[i + 7]       # UDP al 68: solo contesta quien reparte


class Tarjeta:
    __slots__ = ("puerto", "red", "mac", "falsear", "ip", "ritmo", "saldo", "hora", "difusion", "tramas", "octetos", "tiradas", "cupo", "cuando", "aprendidas", "mia")

    def __init__(self, puerto):
        self.puerto, self.saldo, self.hora, self.difusion = puerto, 0.0, time.monotonic(), 0.0
        self.tramas = self.octetos = self.tiradas = 0
        self.cupo, self.cuando = TRAMAS / 4, self.hora
        self.aprendidas = {}            # MAC que no es la suya → última vez; la más reciente, al final


class Conmutador:
    def __init__(self, puerto):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
        self.s.bind(("127.0.0.1", puerto))
        self.tarjetas, self.redes, self.sitio = {}, {}, {}    # puerto → Tarjeta; red → opciones; (red, mac) → puerto
        self.aprendidas = {}                                  # (red, mac) → Tarjeta que la usa sin ser la suya

    def poner(self, d):
        """Cambia todo de una vez. Las tarjetas que siguen conservan su cuenta."""
        nuevas, sitio, redes, aprendidas = {}, {}, {}, {}
        for r in d["redes"]:
            redes[r["id"]] = {**r, "tarjetas": [], "dadas": frozenset(ipaddress.ip_address(x).packed for x in r.get("dadas") or ())}
        for x in d["tarjetas"]:
            t = self.tarjetas.get(x["puerto"]) or Tarjeta(x["puerto"])
            if t.aprendidas and (t.red != x["red"] or not redes[x["red"]]["falsear"]):      # lo aprendido vale mientras siga en su red
                t.aprendidas = {}
            t.red, t.mac, t.falsear, t.ip, t.ritmo = x["red"], bytes.fromhex(x["mac"].replace(":", "")), redes[x["red"]]["falsear"], x.get("ip"), x["mbps"] * 125000.0
            t.mia = t.ip and ipaddress.ip_address(t.ip).packed
            if t.puerto not in self.tarjetas:
                t.saldo, t.difusion = t.ritmo * 0.25, 400.0
            nuevas[t.puerto] = t
            sitio[t.red, t.mac] = t.puerto
            redes[t.red]["tarjetas"].append(t)
            aprendidas |= {(t.red, mac): t for mac in list(t.aprendidas)}
        self.tarjetas, self.redes, self.sitio, self.aprendidas = nuevas, redes, sitio, aprendidas

    def enviar(self, trama, puerto):
        try:
            self.s.sendto(trama, ("127.0.0.1", puerto))
        except OSError:
            pass            # esa máquina ya no está

    def pasa(self, t, n, difusion):
        """Un cubo por tarjeta: nadie ocupa el proceso que comparten todas."""
        ahora = time.monotonic()
        lapso, t.hora = ahora - t.hora, ahora
        t.saldo = min(t.ritmo * 0.25, t.saldo + lapso * t.ritmo)
        t.difusion = min(400.0, t.difusion + lapso * 400)
        if t.saldo < n or difusion and t.difusion < 1:
            t.tiradas += 1
            return False
        t.saldo -= n
        if difusion:
            t.difusion -= 1
        t.tramas += 1
        t.octetos += n
        return True

    def aprender(self, t, mac, ahora):
        """Si se llena, olvida la más antigua de la misma tarjeta: quien inventa direcciones solo se estorba a sí mismo."""
        antes = self.aprendidas.get((t.red, mac))
        if antes:
            antes.aprendidas.pop(mac, None)
        t.aprendidas[mac], self.aprendidas[t.red, mac] = ahora, t
        if len(t.aprendidas) > APRENDE:
            self.olvidar(t, next(iter(t.aprendidas)))

    def olvidar(self, t, mac):
        t.aprendidas.pop(mac, None)
        self.aprendidas.pop((t.red, mac), None)

    def donde(self, red, mac, ahora):
        t = self.aprendidas.get((red, mac))
        if t:
            if ahora - t.aprendidas.get(mac, 0) < CADUCA:
                return t.puerto
            self.olvidar(t, mac)
        return self.sitio.get((red, mac))

    def tratar(self, trama, puerto):
        t = self.tarjetas.get(puerto)
        if t is None or not 14 <= len(trama) <= MAXIMO:
            return
        ahora = time.monotonic()        # antes de mirar nada: miles de tramas mínimas o falsas cuestan lo mismo que las buenas
        t.cupo, t.cuando = min(TRAMAS / 4, t.cupo + (ahora - t.cuando) * TRAMAS), ahora
        if t.cupo < 1:
            t.tiradas += 1
            return
        t.cupo -= 1
        destino, origen, difusion = trama[:6], trama[6:12], trama[0] & 1
        if origen != t.mac:
            if not t.falsear or origen[0] & 1:
                t.tiradas += 1
                return
            self.aprender(t, origen, ahora)
        elif t.falsear and (otra := self.aprendidas.get((t.red, origen))):
            self.olvidar(otra, origen)          # vuelve a hablar su dueña
        if not self.pasa(t, len(trama), difusion):
            return
        red = self.redes[t.red]
        if red["dadas"] and suplanta(trama, t.mia, red["dadas"]):
            t.tiradas += 1
            return
        if red.get("servidor") and t.ip:
            r = arp(trama, red["servidor"]) or dhcp(trama, t.ip, red["servidor"], red["prefijo"])
            if r:
                return self.enviar(r, puerto)
        if not difusion:
            p = self.donde(t.red, destino, ahora)
            if p is not None:
                if p != puerto:
                    self.enviar(trama, p)
                return
            if not t.falsear:
                return      # sin direcciones falseadas se sabe dónde está cada una: no se reparte a ciegas
        for x in red["tarjetas"]:
            if x.puerto != puerto:
                self.enviar(trama, x.puerto)

    def servir(self):
        recibir, tratar = self.s.recvfrom, self.tratar
        while True:
            try:
                trama, de = recibir(65535)
                tratar(trama, de[1])
            except OSError:
                continue    # «conexión rechazada» de una máquina apagada
            except Exception as err:
                print(json.dumps({"error": repr(err)[:300]}), flush=True)


def main():
    try:
        c = Conmutador(int(sys.argv[1]))
    except OSError:
        c = Conmutador(0)
    print(json.dumps({"puerto": c.s.getsockname()[1]}), flush=True)
    threading.Thread(target=c.servir, daemon=True).start()
    for linea in sys.stdin:
        d = json.loads(linea)
        if "redes" in d:
            c.poner(d)
        if d.get("cuenta"):
            print(json.dumps({"cuenta": {t.puerto: [t.tramas, t.octetos, t.tiradas] for t in c.tarjetas.values()}}), flush=True)


if __name__ == "__main__":
    main()
