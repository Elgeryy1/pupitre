"""Uso por periodos: reparto entre periodos, cambio de hora, curso, permisos y lo borrado por plazo. Solo Rust."""
import asyncio
import datetime as dt
import os
import time

import aiohttp
from solo_base import portales, rust
from vdi.historial import medianoche

os.environ["TZ"]="Europe/Madrid"
time.tzset()
HOY=dt.date.today()


def a_las(fecha,hora=0):
    return medianoche(dt.date.fromisoformat(fecha) if isinstance(fecha,str) else fecha)+hora*3600


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'G2')")
    # Plazo largo: las fechas fijas de la prueba no caducan.
    a.hacer("INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('conservacion','{\"acciones\":365,\"entradas\":180,\"uso\":3650}')")
    d=lambda n:HOY+dt.timedelta(days=n)
    filas=[(4,"G1","general",a_las("2026-10-31",23),a_las("2026-11-01",1)),   # cruza de mes
           (5,"G2","general",a_las("2026-08-31",23),a_las("2026-09-01",1)),   # cruza de curso
           (5,"G2","general",a_las("2026-06-07",23),a_las("2026-06-08",1)),   # de domingo a lunes
           (4,"G1","general",a_las("2026-03-29"),a_las("2026-03-30")),        # el día de 23 horas
           (6,"G2","otra",a_las("2026-10-25"),a_las("2026-10-26")),           # el de 25
           (4,"G1","general",a_las(d(-7)),a_las(d(-7),1)),                    # antes, ya pasado a esta altura
           (4,"G1","general",a_las(d(-3),12),a_las(d(-3),14))]                # antes, pero aún no «a esta altura»
    for i,(p,g,c,desde,hasta) in enumerate(filas):
        a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,?,?,?,'alumno',?,?,1024,1,?,?,0)",
                f"e{i}",f"Equipo {i}",p,f"u{p}",f"Persona {p}",g,c,desde,hasta)


async def prueba(cliente):
    async with portales(preparar) as (_,_,datos,sesiones):
        async with rust(datos) as base:
            async def ver(q,rol="admin",cod=200):
                h={"Cookie":"vdi_sesion="+sesiones[rol]}
                async with cliente.get(base+"/api/uso/periodos?"+q,headers=h) as r:
                    assert r.status==cod,(q,rol,r.status,await r.text())
                    return await r.json()
            seg=lambda x:(x["actual"]["segundos"],x["anterior"]["segundos"])
            r=await ver("periodo=mes&fecha=2026-11-15")
            assert seg(r)==(3600,25*3600+3600) and r["tramo"]=="dia" and len(r["actual"]["tramos"])==30,r
            assert r["actual"]["tramos"][0]==["2026-11-01",3600] and r["anterior"]["tramos"][30]==["2026-10-31",3600]
            assert not r["en_curso"] and r["falta_antes_de"] is None and r["conservar"]==3650
            r=await ver("periodo=semana&fecha=2026-06-10")
            assert seg(r)==(3600,3600) and r["actual"]["desde"]=="2026-06-08" and r["anterior"]["hasta"]=="2026-06-07",r
            r=await ver("periodo=curso&fecha=2026-10-01")
            assert (r["actual"]["desde"],r["actual"]["hasta"])==("2026-09-01","2027-08-31") and r["tramo"]=="mes"
            assert len(r["actual"]["tramos"])==12 and r["actual"]["tramos"][0]==["2026-09-01",3600],r
            r=await ver("periodo=curso&fecha=2026-08-31")
            assert r["actual"]["desde"]=="2025-09-01" and r["actual"]["tramos"][11][1]==3600,r
            for fecha,horas,dos in (("2026-03-29",23,0),("2026-10-25",25,2)):
                r=await ver("periodo=dia&fecha="+fecha)
                t=r["actual"]["tramos"]
                assert len(t)==horas and [n for n,_ in t].count("02:00")==dos,t
                assert r["actual"]["segundos"]==horas*3600 and all(s==3600 for _,s in t)
                assert len(r["anterior"]["tramos"])==24
            assert (await ver("periodo=fechas&fecha=2026-10-25&hasta=2026-10-25"))["tramo"]=="hora"
            for desde,hasta,tramo in (("2026-01-01","2026-03-03","dia"),("2026-01-01","2026-03-04","semana"),
                                      ("2026-01-01","2026-07-05","semana"),("2026-01-01","2026-07-06","mes")):
                r=await ver(f"periodo=fechas&fecha={desde}&hasta={hasta}")
                assert r["tramo"]==tramo,(r["tramo"],desde,hasta)
                assert sum(s for _,s in r["actual"]["tramos"])==r["actual"]["segundos"]
            # A medias: el anterior solo hasta la misma altura.
            d=lambda n:(HOY+dt.timedelta(days=n)).isoformat()
            r=await ver(f"periodo=fechas&fecha={d(-2)}&hasta={d(2)}")
            assert r["en_curso"] and seg(r)==(0,3600) and r["anterior"]["arranques"]==1,r
            r=await ver("periodo=mes&fecha=2005-03-01")
            assert r["falta_antes_de"] and seg(r)==(0,0),r
            # Cada rol, lo suyo.
            nov="periodo=mes&fecha=2026-11-15"
            assert seg(await ver(nov,"gestor"))==(3600,3600)
            assert seg(await ver(nov,"docente"))==(0,0)
            assert seg(await ver("periodo=curso&fecha=2025-10-01","docente"))==(3*3600,0)
            assert seg(await ver(nov+"&grupo=general%2FG1","docente"))==(0,0)
            assert seg(await ver(nov+"&grupo=general%2FG2"))==(0,0)
            await ver(nov,"alumno",403)
            h={"Origin":base}
            async with cliente.get(base+"/api/uso/periodos",headers=h) as res:
                assert res.status==401
            assert (await ver(""))["periodo"]=="mes"
            for q in ("periodo=clave","periodo=dia&fecha=ayer","periodo=fechas&fecha=2026-01-01","periodo=dia&fecha=1999-01-01",
                      "periodo=fechas&fecha=2026-02-01&hasta=2026-01-01","periodo=fechas&fecha=2025-01-01&hasta=2026-01-06"):
                await ver(q,cod=400)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await prueba(cliente)
    print("Uso por periodos: bien")


asyncio.run(principal())
