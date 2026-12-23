"""Entrar por SSH, web o escritorio remoto durante un examen frente a Python: qué se deja, qué se cuenta como intento y qué queda apuntado al entrar y al salir."""
import asyncio
from contextlib import asynccontextmanager, closing
import json
import sqlite3

import asyncssh
from aula_solo import examen
from entradas_base import correr, hasta, pareja, preparar
from entradas_rdp import abrir, billete, pide
from solo_base import rust
from vdi.partes.examen import PERMISOS

TABLAS=("SELECT examen,persona,que,veces FROM examen_intentos ORDER BY 1,2,3","SELECT examen,escritorio,tipo,texto FROM examen_marcas ORDER BY 1,2,3,4",
        "SELECT escritorio,abs(entro-unixepoch())<300,salio IS NULL,cortes,aviso FROM examen_puestos ORDER BY 1",
        "SELECT persona,escritorio,fin>=inicio FROM conexiones ORDER BY 1,2","SELECT quien,que FROM registro WHERE que LIKE 'Entra por%' OR que LIKE 'Abre con%' ORDER BY 1,2")
AVISO="Este examen graba tu pantalla"


async def caso(cliente,permite,grabar,visto,hace):
    def inicio(a):
        preparar(a)
        examen(a)
        a.hacer("UPDATE escritorios SET despliegue='',visores='{\"rdp\":true}' WHERE id IN('x','y')")
        a.hacer("UPDATE examenes SET grabar=?,permite=? WHERE id='q'",grabar,json.dumps({**dict.fromkeys(PERMISOS,False),**dict.fromkeys(permite,True),"red":"todo"}))
        a.hacer("UPDATE examen_puestos SET visto=? WHERE examen='q'",visto)
        a.examenes.cargar()
    queda=[]
    @asynccontextmanager
    async def mirado(datos):
        async with rust(datos) as base:
            yield base
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            queda.extend([tuple(f) for f in db.execute(q)] for q in TABLAS)
    async with pareja(cliente,inicio,portal=mirado) as x:
        await hace(x)
        for k in (0,1):             # nadie dentro: ya se ha apuntado la salida
            async def nadie():
                return not any(e["mirando"] for e in (await x.uno(k,"docente","GET","estado"))[1]["escritorios"])
            await hasta(nadie)
        await asyncio.sleep(.3)
        py=[[tuple(f.values()) for f in x.a.todos(q)] for q in TABLAS]
    assert py==queda,"".join(f"\n{q}\n  Python {a}\n  Rust   {b}" for q,a,b in zip(TABLAS,py,queda) if a!=b)
    return dict(zip(("intentos","marcas","puestos","conexiones","registro"),queda))


async def cada(f):
    py,rs=await asyncio.gather(f(0),f(1))
    assert py==rs,(py,rs)
    return rs


async def orden(x,n,k,cual):
    async with x.ssh(n,k,cual) as s:
        r=await s.run("eco hola",encoding=None)
        return r.exit_status,r.stderr.decode()


async def intenta(x,ks,kd):
    """Todo lo que se puede probar, dos veces: lo repetido enseguida cuenta una sola vez."""
    res={}
    for _ in range(2):
        for i in ("x","y"):
            res["ssh",i]=await cada(lambda n: orden(x,n,ks,i))
            res["web",i]=(await x.pide("examinada","POST",f"entradas/{i}/web",dict(puerto=8000)))[1]
            res["puertos",i]=(await x.pide("examinada","GET",f"entradas/{i}/puertos"))[1]
            res["rdp",i]=(await x.pide("examinada","POST",f"entradas/{i}/rdp",{}))[1]
            async def canal(n):
                ws=await abrir(x,n,"examinada",i)
                if isinstance(ws,int):
                    return ws
                await ws.close()
                return 101
            res["canal",i]=await cada(canal)
    assert (await cada(lambda n: orden(x,n,kd,"examinada.x")))[0]==0            # los límites no son para el docente
    return res


async def con(cliente,permite,grabar,visto):
    res={}
    async def hace(x):
        ks,kd=(asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))
        await x.poner_clave("examinada",ks)
        await x.poner_clave("docente",kd)
        res.update(await intenta(x,ks,kd))
    return res,await caso(cliente,permite,grabar,visto,hace)


async def nada(cliente):
    res,bd=await con(cliente,(),0,None)
    assert res["ssh","x"][0]==1 and "no se permite entrar por SSH" in res["ssh","x"][1] and res["canal","x"]==409,res
    assert "solo puedes usar el escritorio del examen" in res["ssh","y"][1],res
    assert {i[2] for i in bd["intentos"]}=={"ssh","web","rdp","otro"} and "cambiar" not in str(bd["intentos"]) and not bd["marcas"] and bd["puestos"][0][1:4]==(None,1,0),bd


async def todo(cliente):
    res,bd=await con(cliente,PERMISOS,0,None)
    assert res["ssh","x"]==(0,"") and res["canal","x"]==101 and "url" in res["web","x"],res
    assert "billete" in res["rdp","x"] and "billete" in res["rdp","y"] and not bd["intentos"],(res,bd["intentos"])
    assert bd["puestos"][0][1:4]==(1,0,2) and "ssh" not in {i[2] for i in bd["intentos"]},bd


async def sin_leer(cliente):
    """Antes de leer el aviso no se entra, pero no es un intento."""
    res,bd=await con(cliente,PERMISOS,1,None)
    assert AVISO in res["ssh","x"][1] and AVISO in res["web","x"]["error"],res
    assert not {"ssh","web"}&{i[2] for i in bd["intentos"]},bd


async def grabado(cliente):
    res,bd=await con(cliente,PERMISOS,1,5.0)
    assert res["ssh","x"][0]==1 and {"ssh","web"}<={i[2] for i in bd["intentos"]},(res,bd)
    assert any(m[2]=="intento" for m in bd["marcas"]),bd


async def cuentan(cliente):
    """Quien entra sin abrir la pantalla cuenta como una más: sale en la clase y ocupa sitio."""
    async def hace(x):
        ks,kd=(asyncssh.generate_private_key("ssh-ed25519") for _ in range(2))
        await x.poner_clave("examinada",ks)
        await x.poner_clave("docente",kd)
        async def uno(n):
            abiertas=[]
            async def entra(k,cual):
                s=await x.ssh(n,k,cual)
                p=await s.create_process("cat",encoding=None)
                p.stdin.write(b"a")
                assert await p.stdout.read(1)==b"a"
                abiertas.append(s)
            await entra(ks,"x")
            await entra(kd,"examinada.x")
            async def ve():
                (e,)=[e for e in (await x.uno(n,"docente","GET","estado"))[1]["escritorios"] if e["id"]=="x"]
                return {q:e.get(q) for q in ("mirando","dentro","en_uso")}
            res=[await ve()]
            for _ in range(4):
                await entra(ks,"x")
            res+=[await ve(),(await orden(x,n,ks,"x"))[0]]
            for s in abiertas:
                s.close()
                await s.wait_closed()
            return res
        r=await cada(uno)
        assert r[0]["mirando"]==2 and r[0]["en_uso"] is True and [d["modo"] for d in r[0]["dentro"]]==["controlar"],r
        assert r[1]["mirando"]==6 and r[2]==1,r
        # Con escritorio remoto, igual
        async def remoto(n):
            ws=await abrir(x,n,"alumno","e")
            await ws.send_bytes(pide(await billete(x,n)))
            await ws.receive(timeout=20)
            (e,)=[e for e in (await x.uno(n,"docente","GET","estado"))[1]["escritorios"] if e["id"]=="e"]
            await ws.close()
            return e["mirando"],e.get("en_uso"),e.get("dentro")
        assert await cada(remoto)==(1,True,[])
    await caso(cliente,PERMISOS,0,None,hace)


if __name__=="__main__":
    correr(nada=nada,todo=todo,sin_leer=sin_leer,grabado=grabado,cuentan=cuentan)
