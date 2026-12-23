"""Recarga en caliente de certificados HTTPS (externos y propios) sin reiniciar ni cortar conexiones."""
import asyncio
import datetime
import ipaddress
import os
import ssl
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from https_externo import CLAVE, arrancar, no_confia, portal
from https_paso import paso_rust
from https_propio import firmar_con_raiz
from solo_base import portales
from vdi.acceso_cuentas import huella
from vdi.almacen import cifrar
from vdi.tls import DIA


CLAVE_API = "pup_prueba_recarga_tls_admin"


def par_externo(carpeta, *, dias, nombres):
    carpeta.mkdir(parents=True, exist_ok=True)
    ahora = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
    priv_ca = ec.generate_private_key(ec.SECP256R1())
    sujeto_ca = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, f"CA {dias}d")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(sujeto_ca)
        .issuer_name(sujeto_ca)
        .public_key(priv_ca.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - DIA)
        .not_valid_after(ahora + 365 * DIA)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(priv_ca.public_key()), critical=False)
        .sign(priv_ca, hashes.SHA256())
    )
    priv = ec.generate_private_key(ec.SECP256R1())
    sans = []
    for n in nombres:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            sans.append(x509.DNSName(n))
    serv = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, nombres[0])]))
        .issuer_name(sujeto_ca)
        .public_key(priv.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - DIA)
        .not_valid_after(ahora + dias * DIA)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(True, *[False] * 8), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(priv.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(priv_ca.public_key()), critical=False)
        .sign(priv_ca, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    cert_bytes = serv.public_bytes(pem)
    clave_bytes = priv.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    cert_path, clave_path = carpeta / "cert.pem", carpeta / "clave.pem"
    cert_path.write_bytes(cert_bytes)
    clave_path.touch(mode=0o600)
    clave_path.write_bytes(clave_bytes)
    confianza = ssl.create_default_context(cadata=ca.public_bytes(serialization.Encoding.DER))
    confianza.set_alpn_protocols(["http/1.1"])
    return cert_path, clave_path, cert_bytes, clave_bytes, confianza, serv.not_valid_after_utc.timestamp()


def raiz_caducando(nombres, *, dias):
    ahora = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
    clave = ec.generate_private_key(ec.SECP256R1())
    nombre = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Pupitre caducando")])
    perm = []
    for n in nombres:
        try:
            perm.append(x509.IPAddress(ipaddress.ip_network(ipaddress.ip_address(n))))
        except ValueError:
            perm.append(x509.DNSName(n))
    cert = (
        x509.CertificateBuilder()
        .subject_name(nombre)
        .issuer_name(nombre)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - DIA)
        .not_valid_after(ahora + dias * DIA)
        .add_extension(x509.BasicConstraints(True, 0), True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
        .add_extension(x509.NameConstraints(perm, None), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
        .sign(clave, hashes.SHA256())
    )
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ) + cert.public_bytes(serialization.Encoding.PEM)


def escribir_atomico(destino, contenido):
    tmp = destino.with_name(destino.name + ".tmp")
    tmp.write_bytes(contenido)
    os.chmod(tmp, 0o600)
    os.replace(tmp, destino)


async def esperar(f, plazo=5.0):
    fin = time.monotonic() + plazo
    while True:
        res = await f()
        if res:
            return res
        assert time.monotonic() < fin, "No llegó la recarga del certificado a tiempo."
        await asyncio.sleep(0.05)


async def no_confia_nueva(base, confianza):
    """Abre una conexión TLS nueva (sin reutilizar keep-alive) y comprueba que rechaza `confianza`."""
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(force_close=True),
        timeout=aiohttp.ClientTimeout(total=10),
    ) as nuevo:
        await no_confia(nuevo, base, confianza)


async def ficha(cliente, base, confianza, cabeceras):
    async with cliente.get(base + "/api/acceso/ajustes", ssl=confianza, headers=cabeceras) as r:
        assert r.status == 200, (r.status, await r.text())
        return (await r.json())["https"]


async def recarga_externa(cliente, datos, sesiones):
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        cert_a, clave_a, _, _, conf_a, cad_a = par_externo(
            t / "a", dias=5, nombres=["localhost", "127.0.0.1"]
        )
        _, _, bytes_cert_b, bytes_clave_b, conf_b, cad_b = par_externo(
            t / "b", dias=30, nombres=["localhost", "127.0.0.1", "nuevo.test"]
        )
        h_cookie = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
        h_bearer = {"Authorization": "Bearer " + CLAVE_API}

        async with paso_rust(
            datos,
            VDI_CERT=str(cert_a),
            VDI_CLAVE_CERT=str(clave_a),
            VDI_PRUEBA_TLS_RECARGA="40",
        ) as (base, paso_http):
            puerto = urlsplit(base).port
            assert (await ficha(cliente, base, conf_a, h_cookie))["caduca"] == cad_a
            assert (await ficha(cliente, base, conf_a, h_bearer))["caduca"] == cad_a

            # Abrimos un WebSocket antes de renovar: no debe cortarse al recargar.
            ws_url = base + "/api/escritorios/e/aula"
            async with cliente.ws_connect(ws_url, ssl=conf_a, headers={"Origin": base, **h_cookie}) as ws:
                assert not ws.closed

                # Renovación a medias (cert B con clave A): debe conservar cert A y seguir respondiendo.
                escribir_atomico(cert_a, bytes_cert_b)
                await asyncio.sleep(0.2)
                assert not ws.closed
                assert (await ficha(cliente, base, conf_a, h_cookie))["caduca"] == cad_a

                # Renovación completa (llega clave B): las conexiones nuevas ven cert B sin reiniciar.
                escribir_atomico(clave_a, bytes_clave_b)

                async def cambio():
                    try:
                        return await ficha(cliente, base, conf_b, h_cookie)
                    except aiohttp.ClientConnectorCertificateError:
                        return None

                nueva = await esperar(cambio)
                assert nueva["caduca"] == cad_b
                assert nueva["nombres"] == ["localhost", "127.0.0.1", "nuevo.test"]
                assert (await ficha(cliente, base, conf_b, h_bearer)) == nueva
                await no_confia_nueva(base, conf_a)

                # El puerto HTTP de paso también refleja los nombres nuevos.
                async with cliente.get(
                    paso_http + "/hola", headers={"Host": "nuevo.test"}, allow_redirects=False
                ) as r:
                    assert r.status == 307
                    assert r.headers["Location"] == f"https://nuevo.test:{puerto}/hola"

                # El WebSocket abierto antes del cambio sigue vivo.
                await ws.ping()
                assert not ws.closed


async def recarga_propia(cliente, datos, sesiones):
    h_cookie = {"Cookie": "vdi_sesion=" + sesiones["admin"]}
    async with portal(
        datos,
        "https",
        VDI_TLS="propio",
        VDI_NOMBRES="localhost,127.0.0.1",
        VDI_PRUEBA_TLS_RECARGA="40",
    ) as base:
        carpeta = datos / "tls"
        raiz_path, serv_path = carpeta / "raiz.pem", carpeta / "servidor.pem"
        raiz_uno = raiz_path.read_bytes()
        der_uno = x509.load_pem_x509_certificate(raiz_uno).public_bytes(serialization.Encoding.DER)
        conf_uno = ssl.create_default_context(cadata=der_uno)
        ficha_uno = await ficha(cliente, base, conf_uno, h_cookie)
        assert ficha_uno["propia"] is True

        # 1) Sustituimos servidor.pem por uno a punto de caducar (5 días < 30 días).
        #    Debe renovarse en caliente manteniendo la misma raíz.
        serv_uno = serv_path.read_bytes()
        corto = firmar_con_raiz(raiz_uno, dias=5, nombres=["localhost", "127.0.0.1"])
        escribir_atomico(serv_path, corto)

        async def servidor_renovado():
            actual = serv_path.read_bytes()
            if actual in (corto, serv_uno):
                return None
            f = await ficha(cliente, base, conf_uno, h_cookie)
            return f if f["caduca"] > time.time() + 300 * 86400 else None

        ficha_dos = await esperar(servidor_renovado)
        assert raiz_path.read_bytes() == raiz_uno
        assert ficha_dos["raiz"] == ficha_uno["raiz"]
        assert serv_path.read_bytes() not in (corto, serv_uno)

        # 2) Sustituimos raiz.pem por una CA a punto de caducar (10 días < 60 días).
        #    Debe rotar raíz + servidor en caliente y actualizar /raiz.crt y la ficha.
        escribir_atomico(raiz_path, raiz_caducando(["localhost", "127.0.0.1"], dias=10))

        async def raiz_rotada():
            actual = raiz_path.read_bytes()
            if actual == raiz_uno:
                return None
            try:
                der_nueva = x509.load_pem_x509_certificate(actual).public_bytes(serialization.Encoding.DER)
                conf_nueva = ssl.create_default_context(cadata=der_nueva)
                f = await ficha(cliente, base, conf_nueva, h_cookie)
                if f["raiz"] != ficha_uno["raiz"]:
                    return der_nueva, conf_nueva, f
            except (ValueError, aiohttp.ClientConnectorCertificateError):
                return None
            return None

        der_nueva, conf_nueva, ficha_tres = await esperar(raiz_rotada)
        assert ficha_tres["raiz"] != ficha_uno["raiz"]
        await no_confia_nueva(base, conf_uno)
        async with cliente.get(base + "/raiz.crt", ssl=conf_nueva) as r:
            assert r.status == 200 and await r.read() == der_nueva


async def probar():
    def preparar(a):
        ahora = time.time()
        a.hacer("UPDATE personas SET clave=? WHERE usuario='admin'", cifrar(CLAVE))
        a.hacer(
            """INSERT INTO claves_api(huella,nombre,final,persona,creado,caduca,permiso)
               SELECT ?,?,?,id,?,?,'todo' FROM personas WHERE rol='admin'""",
            huella("api", CLAVE_API),
            "admin-tls",
            CLAVE_API[-4:],
            ahora,
            ahora + 3600,
        )
        a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','vdi-base','lista',0)")
        a.hacer(
            "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) "
            "VALUES('e','E',4,'base','e','vdi-e',1024,1,'aislada','apagado',0)"
        )

    async with portales(preparar) as (_, _, datos, sesiones):
        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=10),
        ) as cliente:
            await recarga_externa(cliente, datos, sesiones)
            await recarga_propia(cliente, datos, sesiones)


if __name__ == "__main__":
    asyncio.run(probar())
