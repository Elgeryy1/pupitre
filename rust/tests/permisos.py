"""Matriz de decisiones de permisos con el esquema SQLite de la referencia."""
import json
import sqlite3
import threading
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from vdi import almacen, permisos


class Base:
    cerrojo = threading.Lock()

    def __init__(self):
        self.bd = sqlite3.connect(":memory:")
        self.bd.row_factory = sqlite3.Row

    def uno(self, sql, *args):
        return self.bd.execute(sql,args).fetchone()

    def todos(self, sql, *args):
        return [dict(f) for f in self.bd.execute(sql,args)]

    def hacer(self, sql, *args):
        self.bd.execute(sql,args)


a = Base()
a.bd.executescript(almacen.ESQUEMA)
a.bd.executescript(sys.stdin.read())
personas = a.todos("SELECT id,rol,categoria FROM personas ORDER BY id")
res = []
for p in personas:
    res.append(dict(
        ve=[permisos.alcanza(a,p,q["id"]) for q in personas],
        manda=[permisos.manda_sobre(a,p,q) for q in personas],
        grupos=sorted(permisos.grupos_de(a,p["id"])),
        lleva=permisos.grupos_que_lleva(a,p),
        recursos=[permisos.accesible(a,p,"plantilla",k,2) for k in "abcdefg"]))
casos = [None,{},[None],[{"con":"otro"}],[{"con":"todos"}],[{"con":"rol","valor":"alumno"}],
         [{"con":"categoria","valor":"otra"}],[{"con":"grupo","valor":"general/G1"}],
         [{"con":"persona","valor":4}],[{"con":"persona","valor":6}],[{"con":"persona","valor":"4 OR 1"}],[]]
pruebas = []
for p in personas:
    for lista in casos:
        try:
            permisos.compartir(a,p,"red","r",lista)
            estado = [200,""]
        except almacen.Problema as e:
            estado = [e.codigo,str(e)]
        pruebas.append([p,lista,estado,permisos.compartido_con(a,"red","r")])
print(json.dumps([almacen.ESQUEMA,personas,res,pruebas]))
