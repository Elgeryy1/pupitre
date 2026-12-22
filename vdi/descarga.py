"""Descarga de una dirección que escribe una persona. El servidor está dentro de la red del centro: solo se sale a internet, por https y sin rodeos."""
import asyncio, contextlib, ipaddress, re, socket
import aiohttp
from aiohttp.abc import AbstractResolver
from yarl import URL
from .almacen import Problema

PUERTO, SALTOS = 443, 5
TLS = True                                  # las pruebas ponen aquí su propio certificado
FUERA = "Esa dirección no es de internet. Usa una pública o sube el archivo desde tu equipo."


def publica(ip):
    """Solo direcciones de internet. Las IPv6 que esconden una IPv4 dentro (6to4, Teredo, NAT64…) se descartan sin más."""
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6:
        if a.ipv4_mapped:
            a = a.ipv4_mapped
        elif a.sixtofour or a.teredo or a not in ipaddress.ip_network("2000::/3"):
            return False
    return a.is_global and not a.is_multicast and not a.is_reserved


class Publicas(AbstractResolver):
    """Se conecta exactamente a la dirección que se ha comprobado: cambiar el DNS entre medias no sirve de nada."""
    async def resolve(self, host, port=0, family=socket.AF_INET):
        l = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM, family=family)
        ips = [x[4][0] for x in l]
        if not ips or not all(publica(ip) for ip in ips):
            raise Problema(FUERA)
        return [{"hostname": host, "host": ip, "port": port, "family": x[0], "proto": x[2], "flags": socket.AI_NUMERICHOST} for ip, x in zip(ips, l)]

    async def close(self): pass


def revisar(url):
    try:
        u = URL(url) if isinstance(url, str) and len(url) <= 2000 else None
        if u is None or u.scheme != "https" or not u.host or u.port != PUERTO or u.user or u.password:
            raise ValueError
    except (ValueError, TypeError):
        raise Problema("Escribe una dirección que empiece por https:// y sin usuario ni puerto.")
    try:
        ipaddress.ip_address(u.host)        # con la IP escrita a mano no se llega a consultar el DNS
    except ValueError:
        if re.fullmatch(r"\d+|0x[0-9a-f]*", u.host.rstrip(".").rsplit(".", 1)[-1], re.I):
            raise Problema(FUERA)           # 127.1, 0x7f000001… son direcciones disfrazadas de nombre
        return u
    if not publica(u.host):
        raise Problema(FUERA)
    return u


@contextlib.asynccontextmanager
async def abrir(url, desde=0):
    """Entrega (respuesta, posición desde la que empieza, tamaño total). Cada redirección se revisa como si fuera la primera."""
    u = revisar(url)
    con = aiohttp.TCPConnector(resolver=Publicas(), use_dns_cache=False, ssl=TLS, limit=1)
    espera = aiohttp.ClientTimeout(total=None, connect=20, sock_read=60)
    async with aiohttp.ClientSession(connector=con, timeout=espera, trust_env=False, auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
                                     headers={"User-Agent": "Pupitre", "Accept-Encoding": "identity"}) as s:
        for _ in range(SALTOS + 1):
            async with s.get(u, allow_redirects=False, headers={"Range": f"bytes={desde}-"} if desde else {}) as r:
                if r.status in (301, 302, 303, 307, 308):
                    try:
                        otra = str(u.join(URL(r.headers.get("Location", ""))))
                    except ValueError:
                        raise Problema("Esa dirección lleva a un sitio que no se puede abrir.")
                    u = revisar(otra)
                    continue
                if r.status not in (200, 206) or r.headers.get("Content-Encoding", "identity") != "identity":
                    raise Problema(f"Esa dirección no ofrece el archivo (respuesta {r.status}).")
                rango = re.fullmatch(r"bytes (\d{1,15})-\d{1,15}/(\d{1,15})", r.headers.get("Content-Range", "")) if r.status == 206 else None
                if r.status == 206 and (not rango or int(rango[1]) != desde):
                    raise Problema("Ese servidor no deja continuar la descarga. Elimina el medio y empieza de nuevo.")
                largo = int(rango[2]) if rango else r.content_length
                if not largo:
                    raise Problema("Ese servidor no dice cuánto ocupa el archivo. Descárgalo y súbelo desde tu equipo.")
                yield r, desde if rango else 0, largo
                return
    raise Problema("Esa dirección da demasiadas vueltas. Usa el enlace directo al archivo.")
