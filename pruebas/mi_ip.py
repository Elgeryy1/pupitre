"""Dirección de este servidor en su red local, para comprobar que las máquinas no llegan a ella."""
import socket

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
    s.connect(("192.0.2.1", 9))         # no envía nada: solo elige la tarjeta de salida
    MIA = s.getsockname()[0]
