"""Desde rust/: python3 medir.py python | target/release/conmutador."""
import json
import socket
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

raiz = Path(__file__).resolve().parents[1]
local = "127.0.0.1"
orden = [sys.executable, "-B", "-m", "vdi.conmutador"] if sys.argv[1] == "python" else [str(Path(sys.argv[1]).resolve())]


def medir(n):
    with ExitStack() as pila:
        tarjetas, clientes = [], []
        for i in range(n):
            s = pila.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            s.bind((local, 0))
            s.settimeout(2)
            clientes.append(s)
            tarjetas.append(dict(puerto=s.getsockname()[1], red=1, mac=f"5254010000{i:02x}",
                                 ip=f"10.100.1.{100+i}", mbps=200))
        with subprocess.Popen(orden + ["0"], cwd=raiz, text=True, stdin=-1, stdout=-1) as p:
            destino = (local, json.loads(p.stdout.readline())["puerto"])
            red = dict(id=1, servidor="10.100.1.254", prefijo=24, falsear=False,
                       dadas=[t["ip"] for t in tarjetas] + ["10.100.1.254"])
            print(json.dumps(dict(redes=[red], tarjetas=tarjetas, cuenta=1)), file=p.stdin, flush=True)
            assert len(json.loads(p.stdout.readline())["cuenta"]) == n
            proc = Path("/proc") / str(p.pid)
            def cpu():
                return sum(int(f.read_text().split()[0]) for f in proc.glob("task/*/schedstat")) / 1e6
            def rss():
                return int((proc / "status").read_text().split("VmRSS:")[1].split()[0])
            peticiones = []
            for t in tarjetas:
                mac = bytes.fromhex(t["mac"])
                peticiones.append(b"\xff"*6 + mac + bytes.fromhex("08060001080006040001") + mac
                                  + socket.inet_aton(t["ip"]) + bytes(6) + socket.inet_aton(red["servidor"]))
            tiempos = []
            for vuelta in range(310):
                if vuelta == 10:
                    inicial = cpu()
                    inicio = time.perf_counter_ns()
                antes = time.perf_counter_ns()
                for s, trama in zip(clientes, peticiones):
                    s.sendto(trama, destino)
                for s, trama in zip(clientes, peticiones):
                    datos, de = s.recvfrom(1024)
                    assert de == destino and datos[:6] == trama[6:12] and datos[20:22] == b"\0\2"
                if vuelta >= 10:
                    tiempos.append((time.perf_counter_ns() - antes) / 1000)
            total = (time.perf_counter_ns() - inicio) / 1e6
            gasto = cpu() - inicial
            memoria = rss()
            print('{"cuenta":1}', file=p.stdin, flush=True)
            assert all(x == [310, 310*42, 0] for x in json.loads(p.stdout.readline())["cuenta"].values())
            p.stdin.close()
            assert p.wait(3) == 0
            return memoria, gasto, total, statistics.median(tiempos), sorted(tiempos)[284]


for cantidad in (1, 8, 16):
    series = [medir(cantidad) for _ in range(5)]
    print(cantidad, *(round(statistics.median(col), 2) for col in zip(*series)), flush=True)
