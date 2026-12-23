"""Autoridad propia de HTTPS en Rust: creación, reutilización, renovación y paridad con Python."""
import asyncio
import datetime
import ipaddress
import shutil
import ssl
import stat
import tempfile
from pathlib import Path

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from https_externo import HSTS, falla_al_arrancar, no_confia, portal
from solo_base import portales
from vdi.tls import DIA, Propia, Tls


async def descarga(cliente, base, confianza, der, hsts):
    async with cliente.get(base + "/raiz.crt", ssl=confianza) as r:
        assert r.status == 200 and await r.read() == der
        assert b"PRIVATE" not in der
        assert r.content_type == "application/x-x509-ca-cert"
        assert r.headers["Content-Disposition"] == 'attachment; filename="pupitre-raiz.crt"'
        assert r.headers["Cache-Control"] == "no-cache"
        assert r.headers.get(HSTS) == ("max-age=2592000" if hsts else None)
    async with cliente.head(base + "/raiz.crt", ssl=confianza) as r:
        assert r.status == 200 and not await r.read()
        assert r.content_length == len(der)
    async with cliente.get(base + "/api/acceso/entrada", ssl=confianza) as r:
        assert r.status == 200 and (await r.json())["raiz"] is True


def firmar_con_raiz(raiz_pem, *, dias, nombres, cn=None):
    """Firma un certificado de servidor con la raíz dada y los SAN indicados."""
    raiz = x509.load_pem_x509_certificate(raiz_pem)
    firma = serialization.load_pem_private_key(raiz_pem, None)
    clave = ec.generate_private_key(ec.SECP256R1())
    ahora = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
    sans = []
    for n in nombres:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            sans.append(x509.DNSName(n))
    sujeto = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, cn)]) if cn else x509.Name([])
    cert = (
        x509.CertificateBuilder()
        .subject_name(sujeto)
        .issuer_name(raiz.subject)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - DIA)
        .not_valid_after(ahora + dias * DIA)
        .add_extension(x509.BasicConstraints(False, None), True)
        .add_extension(x509.KeyUsage(True, *[False] * 8), True)
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .add_extension(x509.SubjectAlternativeName(sans), cn is None)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(raiz.public_key()), False)
        .sign(firma, hashes.SHA256())
    )
    return clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ) + cert.public_bytes(serialization.Encoding.PEM)


def comprobar_name_constraints(raiz_pem, nombre, esperado):
    """Con la clave de la raíz en mano, comprueba si OpenSSL acepta un cert para `nombre`."""
    raiz = x509.load_pem_x509_certificate(raiz_pem)
    der = raiz.public_bytes(serialization.Encoding.DER)
    falso_pem = firmar_con_raiz(raiz_pem, dias=2, nombres=[nombre])
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "falso.pem"
        f.write_bytes(falso_pem)
        srv = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        srv.load_cert_chain(f)
        a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
        cli = ssl.create_default_context(cadata=der).wrap_bio(a, b, server_hostname=nombre)
        ser = srv.wrap_bio(b, a, server_side=True)
        try:
            for _ in range(6):
                for o in (cli, ser):
                    try:
                        o.do_handshake()
                    except ssl.SSLWantReadError:
                        pass
            bien = True
        except ssl.SSLCertVerificationError:
            bien = False
        assert bien is esperado, (nombre, bien, esperado)


async def probar():
    async with portales() as (_, _, datos, _):
        async with aiohttp.ClientSession() as cliente:
            # Nombres no válidos impiden arrancar.
            for malo in ("no sirve", "*.ejemplo.test", "-malo", "a..b"):
                await falla_al_arrancar(datos, VDI_TLS="propio", VDI_NOMBRES=malo)
            assert not (datos / "tls").exists()

            # 1) Rust genera desde cero autoridad y servidor compatibles con Python.
            async with portal(
                datos, "https", VDI_TLS="propio", VDI_NOMBRES=" LOCALHOST. , 127.0.0.1 , ::1 "
            ) as base:
                carpeta = datos / "tls"
                raiz, servidor = carpeta / "raiz.pem", carpeta / "servidor.pem"
                assert stat.S_IMODE(carpeta.stat().st_mode) == 0o700
                assert stat.S_IMODE(raiz.stat().st_mode) == 0o600
                assert stat.S_IMODE(servidor.stat().st_mode) == 0o600
                assert not list(carpeta.glob("*.nuevo"))
                raiz_bytes, serv_bytes = raiz.read_bytes(), servidor.read_bytes()
                cert = x509.load_pem_x509_certificate(raiz_bytes)
                der = cert.public_bytes(serialization.Encoding.DER)
                confianza = ssl.create_default_context(cadata=der)
                await no_confia(cliente, base)
                await descarga(cliente, base, confianza, der, False)
                # Otro portal con los mismos datos se va sin tocar la autoridad, aunque pida otros nombres.
                for modo, dice in (("solo", "con estos datos"), ("delante", "con esta autoridad")):
                    fallo = await falla_al_arrancar(
                        datos, VDI_TLS="propio", VDI_NOMBRES="ajeno.test", PUPITRE_MODO=modo, PUPITRE_PUERTO_PYTHON="1"
                    )
                    assert "Ya hay otro portal en marcha " + dice in fallo, fallo
                    assert sorted(p.name for p in carpeta.iterdir()) == ["raiz.pem", "servidor.pem"]
                    assert (raiz.read_bytes(), servidor.read_bytes()) == (raiz_bytes, serv_bytes)
                await descarga(cliente, base, confianza, der, False)

            # Python acepta los PEM creados por Rust sin tocarlos.
            propia_py = Propia(datos / "tls", ["localhost", "127.0.0.1", "::1"])
            assert not propia_py.poner_al_dia()
            assert (raiz.read_bytes(), servidor.read_bytes()) == (raiz_bytes, serv_bytes)
            tls_py = Tls(servidor, servidor, propia_py, hsts=False)
            assert tls_py.raiz() == der
            assert tls_py.ficha()["nombres"] == ["localhost", "127.0.0.1", "::1"]

            # La raíz creada por Rust no puede firmar para dominios ajenos.
            comprobar_name_constraints(raiz_bytes, "localhost", True)
            comprobar_name_constraints(raiz_bytes, "127.0.0.1", True)
            comprobar_name_constraints(raiz_bytes, "banco.test", False)

            # 2) Rust reutiliza byte a byte una autoridad creada por Python.
            shutil.rmtree(datos / "tls")
            propia = Propia(datos / "tls", ["localhost", "127.0.0.1"])
            assert propia.poner_al_dia()
            ficheros = (raiz.read_bytes(), servidor.read_bytes())
            cert = x509.load_pem_x509_certificate(ficheros[0])
            der = cert.public_bytes(serialization.Encoding.DER)
            confianza = ssl.create_default_context(cadata=der)

            async with portal(datos) as base:
                async with cliente.get(base + "/raiz.crt") as r:
                    assert r.status == 404
            async with portal(
                datos, "https", VDI_TLS="propio", VDI_NOMBRES=" LOCALHOST. ,127.0.0.1", VDI_HSTS="1"
            ) as base:
                await no_confia(cliente, base)
                await descarga(cliente, base, confianza, der, True)
            assert (raiz.read_bytes(), servidor.read_bytes()) == ficheros

            # 3) Si servidor.pem está cerca de caducar o dañado, Rust renueva solo servidor.pem
            #    conservando la misma raíz creada por Python.
            caducando = firmar_con_raiz(ficheros[0], dias=5, nombres=["localhost", "127.0.0.1"])
            servidor.write_bytes(caducando)
            async with portal(
                datos, "https", VDI_TLS="propio", VDI_NOMBRES="localhost,127.0.0.1"
            ) as base:
                await descarga(cliente, base, confianza, der, False)
            assert raiz.read_bytes() == ficheros[0]
            assert servidor.read_bytes() != caducando
            assert not Propia(datos / "tls", ["localhost", "127.0.0.1"]).poner_al_dia()

            # 4) Si cambian los nombres por fuera de la raíz, Rust crea una autoridad nueva.
            async with portal(
                datos, "https", VDI_TLS="propio", VDI_NOMBRES="pupitre.test,127.0.0.1"
            ) as base:
                nueva_raiz = raiz.read_bytes()
                assert nueva_raiz != ficheros[0]
                await no_confia(cliente, base, confianza)
                nuevo_der = x509.load_pem_x509_certificate(nueva_raiz).public_bytes(
                    serialization.Encoding.DER
                )
                await descarga(cliente, base, ssl.create_default_context(cadata=nuevo_der), nuevo_der, False)

            # 5) Sin IPs en VDI_NOMBRES: NameConstraints excluye todas las IPv4/IPv6.
            shutil.rmtree(datos / "tls")
            async with portal(
                datos, "https", VDI_TLS="propio", VDI_NOMBRES="solo-dns.test"
            ) as _:
                solo_dns_raiz = raiz.read_bytes()
            comprobar_name_constraints(solo_dns_raiz, "solo-dns.test", True)
            comprobar_name_constraints(solo_dns_raiz, "127.0.0.1", False)

            # 6) Con raiz.pem dañado o perdido no arranca ni crea otra (Python sí). Al recuperarlo, sigue la misma.
            serv_dns = servidor.read_bytes()
            for malo in (b"roto", solo_dns_raiz[: solo_dns_raiz.index(b"-----BEGIN CERTIFICATE")], None):
                raiz.unlink()
                if malo is not None:
                    raiz.write_bytes(malo)
                fallo = await falla_al_arrancar(datos, VDI_TLS="propio", VDI_NOMBRES="solo-dns.test")
                assert "Recupera tls/raiz.pem de una copia" in fallo, fallo
                assert (raiz.read_bytes() if raiz.exists() else None) == malo
                assert servidor.read_bytes() == serv_dns
            raiz.write_bytes(solo_dns_raiz)
            async with portal(datos, "https", VDI_TLS="propio", VDI_NOMBRES="solo-dns.test"):
                assert (raiz.read_bytes(), servidor.read_bytes()) == (solo_dns_raiz, serv_dns)

            # 7) Sin VDI_NOMBRES, usa el nombre del equipo y VDI_ESCUCHA (127.0.0.1).
            shutil.rmtree(datos / "tls")
            async with portal(datos, "https", VDI_TLS="propio") as base:
                der_def = x509.load_pem_x509_certificate(raiz.read_bytes()).public_bytes(
                    serialization.Encoding.DER
                )
                await descarga(cliente, base, ssl.create_default_context(cadata=der_def), der_def, False)


if __name__ == "__main__":
    asyncio.run(probar())
