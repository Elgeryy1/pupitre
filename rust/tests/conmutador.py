"""Mismas tramas y órdenes por los canales que usa el portal."""
import json
import random
import socket
import struct
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

raiz = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(raiz))
from vdi import conmutador as ref

local = "127.0.0.1"
a, b, d = (bytes.fromhex("5254010000") + bytes([i]) for i in (97,98,100))
yo = socket.inet_aton("10.100.1.197")
otro = socket.inet_aton("10.100.1.198")
servidor = socket.inet_aton("10.100.1.254")


def tramas():
    cabeza = b + a
    for tam in (0, 1, 13, 14, 9018, 9019, 65507):
        yield (cabeza + bytes(tam))[:tam]
    yield b + b"\x03" * 6 + b"hola"
    yield b + b"\x02" * 6 + b"hola"
    yield ref.TODOS + a + b"\x08\x06\0\1\x08\0\6\4\0\1" + a + yo + bytes(6) + servidor
    for origen in (yo, otro, servidor, bytes(4)):
        for tipo in (1, 2):
            yield cabeza + b"\x08\x06\0\1\x08\0\6\4\0" + bytes([tipo]) + a + origen + b + yo
        for proto in (6,17):
            for puerto in (68,5000):
                ip = ref.ipv4(origen, yo, proto, struct.pack("!HHHH", 6767, puerto, 8, 0))
                for trozo in (b"\0\0", b"\x20\0", b"\0\5"):
                    for opciones in (b"", b"\1"*8):
                        carga = bytes([69+len(opciones)//4]) + ip[1:6] + trozo + ip[8:20] + opciones + ip[20:]
                        for etiqueta in (b"", b"\x81\0\xe0\0", b"\x88\xa8\0\0\x81\0\0\0", b"\x81\0\0\7", b"\0\x24\xaa\xaa\3\0\0\0"):
                            yield cabeza + etiqueta + b"\x08\0" + carga
    for actual in (bytes(4),yo,otro):
        for op in (b"\x35\1\1", b"\0\x35\1\3", b"\x35\1\3\x32\4"+otro, b"\x35\1\3\x36\4"+otro,
                   b"\x35\1\3\x36\4"+servidor, b"\x35\1\1\x35\1\3", b"\x35\xff", b""):
            cuerpo = b"\1\1\6\0ABCD" + bytes(4) + actual + bytes(12) + a + bytes(202) + b"\x63\x82\x53\x63" + op + b"\xff"
            udp = struct.pack("!HHHH",68,67,8+len(cuerpo),0) + cuerpo
            yield cabeza + b"\x08\0" + ref.ipv4(actual,yo,17,udp)
    azar = random.Random(723)
    for n in range(320):
        yield cabeza + azar.choice([b"\x08\0", b"\x08\x06", b"\x81\0\0\0"]) + azar.randbytes(n)


def prueba(orden, clientes):
    puertos = [s.getsockname()[1] for s in clientes]
    tarjetas = [dict(puerto=p, red=1, mac=m.hex(":"), ip=f"10.100.1.{197+i}", mbps=1000)
                for i,(p,m) in enumerate(zip(puertos,(a,b,d)))]
    red = dict(id=1, servidor="10.100.1.254", prefijo=24, falsear=False,
               dadas=["10.100.1.197","10.100.1.198","10.100.1.254"])
    with subprocess.Popen(orden + [str(puertos[0])], cwd=raiz, text=True, stdin=-1, stdout=-1) as p:
        destino = (local, json.loads(p.stdout.readline())["puerto"])
        assert destino[1] not in puertos
        def mandar(**datos):
            print(json.dumps(dict(**datos,cuenta=1)),file=p.stdin,flush=True)
            return json.loads(p.stdout.readline())["cuenta"]
        salida = []
        for falsear in (False,True):
            red["falsear"] = falsear
            salida.append(mandar(redes=[red],tarjetas=tarjetas))
            for i,t in enumerate(tramas()):
                clientes[0].sendto(t,destino)
                # Esta trama llega a la tercera tarjeta después de tratar la anterior.
                marca = d + a + b"\x88\xb5" + i.to_bytes(4)
                clientes[0].sendto(marca,destino)
                recibido = clientes[2].recvfrom(65535)
                if recibido != (marca,destino):
                    salida.append((i,2,recibido[0]))
                    assert recibido[1] == destino and clientes[2].recvfrom(65535) == (marca,destino)
                for j,s in enumerate(clientes[:2]):
                    try:
                        datos,de = s.recvfrom(65535,socket.MSG_DONTWAIT)
                        assert de == destino
                        salida.append((i,j,datos))
                    except BlockingIOError:
                        pass
        salida.append(mandar())
        assert mandar(redes=[],tarjetas=[]) == {}
        p.stdin.close()
        assert p.wait(3)==0
        return salida


with ExitStack() as pila:
    clientes = []
    for i in range(3):
        s = pila.enter_context(socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
        s.bind((local,0))
        if i==2:
            s.settimeout(3)
        clientes.append(s)
    referencia = prueba([sys.executable,"-B","-m","vdi.conmutador"],clientes)
    resultado = prueba([sys.argv[1]],clientes)
    for x,y in zip(referencia,resultado,strict=True):
        assert x == y, (x,y)
    print(2*len(list(tramas())), "tramas comparadas")
