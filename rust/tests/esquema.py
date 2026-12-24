"""Crea exclusivamente la base temporal que solicita la prueba de escritura."""
import os
from pathlib import Path
import sys
import re
for k in list(os.environ):
    if k.startswith("VDI_"):
        del os.environ[k]
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pruebas.test_portal import Falso
from vdi import web

datos = Path(sys.argv[1])
assert not (datos/"portal.db").exists()
p = web.montar(datos,Falso())[web.PORTAL]
a = p.a
try:
    tablas = {x["name"] for x in a.todos("SELECT name FROM sqlite_master WHERE type='table'")}
    reparto = Path("ESTADO.md").read_text().split("<!-- tablas -->")[1]
    propuestas = re.findall(r"`([a-z_]+)`", reparto)
    assert tablas == set(propuestas) and len(tablas)==len(propuestas), (tablas ^ set(propuestas),len(tablas),len(propuestas))
    a.db.executescript(Path("src/bin/pupitre/escritura/propias.sql").read_text("utf-8"))
    persona,_ = a.crear_persona("ana","Ana","A","docente",cifrada="externa$$")
    a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('base','Base','base','lista',0)")
    a.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) VALUES('e','E',?,'base','u','antes',1024,1,'aislada','apagado',0)",persona)
    a.hacer("INSERT INTO sobrantes VALUES('nuevo')")
    a.ajustar("prueba", {"a":1})
finally:
    a.db.close()
