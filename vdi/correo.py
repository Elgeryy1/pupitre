"""Correo saliente por SMTP. Bloquea: llamar en otro hilo."""
import logging, re, smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from .almacen import Problema
from .externos import contexto

log = logging.getLogger("vdi")


def direccion(v, vacio=False):
    v = v.strip() if isinstance(v, str) else ""
    if vacio and not v:
        return ""
    if len(v) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", v):
        raise Problema("Revisa la dirección de correo.")
    return v


def enviar(cfg, clave, para, asunto, texto):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = f"Pupitre <{cfg['remitente']}>", direccion(para), asunto, formatdate(localtime=True)
    m["Message-ID"], m["Auto-Submitted"] = make_msgid(domain=cfg["remitente"].rpartition("@")[2]), "auto-generated"
    m.set_content(texto)
    ctx = contexto(cfg.get("ca")) if cfg["cifrado"] != "no" else None
    try:
        with (smtplib.SMTP_SSL(cfg["servidor"], cfg["puerto"], timeout=15, context=ctx) if cfg["cifrado"] == "tls" else smtplib.SMTP(cfg["servidor"], cfg["puerto"], timeout=15)) as s:
            if cfg["cifrado"] == "starttls":
                s.starttls(context=ctx)
            if cfg["usuario"]:
                s.login(cfg["usuario"], clave or "")
            s.send_message(m)
    except (smtplib.SMTPException, OSError) as err:
        log.warning("correo por %s: %s", cfg["servidor"], type(err).__name__)
        que = "no acepta el usuario o la contraseña" if isinstance(err, smtplib.SMTPAuthenticationError) else "no ha aceptado el mensaje" if isinstance(err, smtplib.SMTPResponseException) else "no responde, o su certificado no es válido"
        raise Problema(f"El servidor de correo {que}.", 502) from err
