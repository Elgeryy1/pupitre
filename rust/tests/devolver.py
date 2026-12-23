"""Devolución y reapertura de entregas en copias marcadas."""
from contextlib import closing
import sqlite3

from entregas import preparar
from solo_base import igual, portales, registro, rust


async def devolver(cliente):
    async with portales(preparar) as (a,original,datos,sesiones):
        ruta="entregas/maquinas/000000000001/devolver"
        async with rust(datos) as base:
            async def post(d,cod=200,n=1,rol="docente"):
                await igual(cliente,original,base,sesiones,rol,"POST",ruta.replace("1/",str(n)+"/"),d,cod)
            await post({},403,rol="alumno")
            await post({},404,2)
            await post({},404,4)
            for d in ({},dict(reabrir=1),dict(comentario=True),dict(comentario="x"*1001),dict(comentario="  ")):
                await post(d,400)
            await post(dict(comentario=" Revisa   el DNS "))
            await post(dict(comentario="Falta el DNS",reabrir=True))
            await post(dict(reabrir=True),n=3,rol="gestor")
        archivo=datos/"portal.db"
        with closing(sqlite3.connect(archivo)) as db:
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            h={"Origin":base,"Cookie":"vdi_sesion="+sesiones["docente"]}
            async with cliente.post(base+"/api/"+ruta,headers=h,json=dict(comentario="No se guarda")) as r:
                assert r.status==500,r.status
        with closing(sqlite3.connect(archivo)) as db:
            assert registro(db)==registro(a.db),(registro(db),registro(a.db))
            for sql in ("SELECT persona,de,texto FROM mensajes ORDER BY rowid",
                        "SELECT id,comentario,devuelta IS NOT NULL,reabierta FROM maquinas_entregadas ORDER BY id"):
                assert db.execute(sql).fetchall()==[tuple(r) for r in a.db.execute(sql)],sql
            assert db.execute("SELECT COUNT(*) FROM mensajes").fetchone()==(3,)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
