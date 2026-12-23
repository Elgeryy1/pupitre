"""Claves de registro, alta pública, claves de API y claves SSH frente a Python. Las tablas se comparan al parar."""
import asyncio
import base64
from contextlib import closing
import hashlib
import json
import random
import re
import sqlite3
import struct
import time

import aiohttp
import asyncssh
from papelera import preparar
from solo_base import igual, portales, registro, rust
from vdi.acceso_cuentas import LETRAS, huella
from vdi.almacen import cifrar, coincide

CLAVE="Contraseña de prueba 🐝"
AZAR=re.compile(r"…[\w-]{4}\)")


def clave(a,nombre,autor=1,grupo="A",rol="alumno",cat="general",maximo=100,usos=0,caduca=None):
    a.hacer("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,usos,autor,creado) VALUES(?,?,?,?,?,?,?,?,1)",nombre,cat,grupo,rol,caduca or 4102444800,maximo,usos,autor)


def inicio(a):
    preparar(a)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.crear_persona("otro","Otro","A","docente",cifrada="externa$$")
    a.crear_persona("cerrada","Cerrada","","docente",cifrada="externa$$")
    a.hacer("UPDATE personas SET activa=0 WHERE usuario='cerrada'")
    a.hacer("INSERT INTO docencia SELECT id,'A' FROM personas WHERE usuario='cerrada'")
    a.hacer("UPDATE personas SET clave=? WHERE id IN(1,3)",cifrar(CLAVE))
    a.hacer("INSERT INTO plazos(huella,fin,abierta) SELECT huella,caduca,? FROM sesiones WHERE persona=2",time.time())
    clave(a,"ALUMNADO",3)
    clave(a,"DOCENCIA",2,rol="docente",grupo="Nuevo")
    clave(a,"UNICA222",maximo=3)
    clave(a,"GASTADA2",maximo=5,usos=5)
    clave(a,"CADUCADA",caduca=5)
    clave(a,"SINPERMS",7)                       # ese docente no lleva el grupo
    clave(a,"APAGADA2",8)
    clave(a,"MANTENIM",cat="otra",grupo="B")
    clave(a,"GRUPLENO",grupo="Lleno")
    clave(a,"NORMAS22",grupo="N",rol="docente")
    a.hacer("INSERT INTO cuotas VALUES('limite-grupo','general/Lleno','{\"personas\":0}')")
    a.ajustar("mantenimiento",{"global":False,"categorias":["otra"],"texto":""})
    a.ajustar("politica:general:docente",dict(largo=12,minuscula=1,mayuscula=1,numero=2,simbolo=1,sin_usuario=True,dias=90,ultimas=0))
    a.ajustar("correo",{"servidor":"correo.invalid"})
    a.ajustar("direccion","https://pupitre.invalid")
    a.ajustar("correo_obligatorio",["docente"])


# Las sesiones de antes las ajusta Rust al arrancar: solo se miran las que abre el registro
TABLAS=("SELECT id,categoria,grupo,rol,round((caduca-creado)/86400,3),maximo,usos,autor,CASE WHEN creado=1 THEN clave ELSE length(clave) END FROM inscripciones ORDER BY id",
        "SELECT id,usuario,nombre,grupo,rol,cambiar,categoria,activa,correo,correo_pedido IS NULL,substr(clave,1,7),abs(creado-unixepoch())<90 FROM personas ORDER BY id",
        "SELECT * FROM docencia ORDER BY 1,2","SELECT persona,abs(caduca-unixepoch()-7200)<90 FROM sesiones WHERE persona>8 ORDER BY 1,2",
        "SELECT s.persona,p.proveedor,abs(p.fin-unixepoch()-43200)<90,abs(p.abierta-unixepoch())<90 FROM plazos p JOIN sesiones s ON s.huella=p.huella WHERE s.persona>8 ORDER BY 1,3,4","SELECT persona,direccion,hasta IS NULL FROM accesos ORDER BY n",
        "SELECT id,persona,nombre,permiso,length(huella),length(final),round((caduca-creado)/86400,3),usada FROM claves_api ORDER BY id",
        "SELECT id,persona,nombre,clave,huella,usado FROM claves_ssh ORDER BY id","SELECT huella,tipo,datos FROM fichas ORDER BY 1")


def comparar(a,datos):
    with closing(sqlite3.connect(datos/"portal.db")) as db:
        py,rs=([(f[0],AZAR.sub("…)",f[1]),*f[2:]) for f in registro(bd)] for bd in (a.db,db))
        assert py==rs,[x for x in zip(py,rs) if x[0]!=x[1]][:3] or (len(py),len(rs))
        for sql in TABLAS:
            py,rs=([tuple(f) for f in bd.execute(sql)] for bd in (a.db,db))
            assert py==rs,(sql,[x for x in zip(py,rs) if x[0]!=x[1]][:3],len(py),len(rs))
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def par(cliente,original,base,sesiones):
    """Lo mismo a los dos. Devuelve lo que ha dicho cada uno, después de comparar todo menos lo que sale al azar."""
    async def pide(rol,metodo,ruta,d=None,estado=None,galleta=""):
        res=[]
        for url in (original,base):
            h={"Origin":url,"Cookie":(f"vdi_sesion={sesiones[rol]}; " if rol else "")+galleta}
            async with cliente.request(metodo,url+"/api/"+ruta,headers=h,json=d) as r:
                res.append((r.status,await r.json(),[re.sub("^vdi_sesion=[^;]{43};","vdi_sesion=X;",x) for x in r.headers.getall("Set-Cookie",[])]))
        def limpia(r):
            quita={"marca"} if ruta=="acceso/registro" else {"clave"} if metodo=="POST" else set()
            v=r[1]
            return r[0],{k:len(x) if k in quita else x for k,x in v.items()} if isinstance(v,dict) else [{k:x for k,x in f.items() if k not in ("creado","caduca","final") and not (k=="clave" and f["creado"]!=1)} for f in v],r[2]
        assert res[0][0]<500 or res[0][0]==503,(ruta,res)
        assert limpia(res[0])==limpia(res[1]),(rol,metodo,ruta,d,res)
        assert estado is None or res[0][0]==estado,(rol,metodo,ruta,d,res)
        return res[0][1],res[1][1]
    return pide


async def inscripciones(pide):
    vale=dict(grupo="A",rol="alumno",dias=5,maximo=30)
    for rol in ("alumno","docente","gestor","admin",None):
        for d in (vale,{**vale,"rol":"docente"},{**vale,"grupo":"B"},{**vale,"grupo":" a "},{**vale,"categoria":"otra"},{}):
            await pide(rol,"POST","acceso/inscripciones",d)
    azar=random.Random(3)
    malos=dict(grupo=(None,5,"","  ","a"*31,"a\u200bb","  Otro   más "),rol=(None,5,"gestor","admin",[]),categoria=(None,"",0,[],{},5,True,"nada","otra",["general"]),
               dias=(None,0,1,365,366,-1,1.0,True,"5",10**30),maximo=(None,0,1,1000,1001,2.5,False,[]))
    for k,l in malos.items():
        for v in l:
            await pide("admin","POST","acceso/inscripciones",{**vale,k:v})
    for _ in range(150):
        d={**vale,**{k:azar.choice(malos[k]) for k in azar.sample(sorted(malos),azar.randint(2,4))}}
        await pide(azar.choice(("docente","gestor","admin")),"POST","acceso/inscripciones",d)
    py,rs=await pide("admin","POST","acceso/inscripciones",vale,201)
    assert len(rs["clave"])==8 and not set(rs["clave"])-set(LETRAS)
    for i,rol,estado in ((1,"alumno",403),(2,"docente",404),(8,"docente",404),(8,"gestor",404),(999999999999,"admin",404),(5,"docente",200),(5,"docente",404),(6,"gestor",200)):
        await pide(rol,"DELETE",f"acceso/inscripciones/{i}",estado=estado)
    for rol in ("docente","gestor","admin"):
        await pide(rol,"GET","acceso/inscripciones",estado=200)


async def altas(pide,cliente,original,base,datos):
    mira=lambda c,estado=None,**k: pide(None,"POST","acceso/registro/mirar",{"clave":c},estado,**k)
    alta=lambda c="ALUMNADO",estado=None,rol=None,**k: pide(rol,"POST","acceso/registro",{**dict(clave=c,nombre="Ana  Pérez",usuario="ana",nueva=CLAVE),**k},estado)
    for c in ("ALUMNADO"," alum-nado ","DOCENCIA","NORMAS22","MANTENIM","GRUPLENO"):
        await mira(c,200)
    for c in ("GASTADA2","SINPERMS","APAGADA2","","A"*39,"ALUMNADO"+" "*32,None,5,["ALUMNADO"]):
        await mira(c,404)
        await alta(c,404,nueva="x")
    await alta("MANTENIM",503,nueva="x",usuario=None)
    await alta("GRUPLENO",409,nueva="x")
    await alta(estado=409,externo=True,nueva="x")
    for k in (dict(nueva=None),dict(nueva="corta",usuario=None),dict(nueva="ñ"*201),dict(nueva="esta es de ana y no vale"),dict(usuario=""),dict(usuario=None),dict(usuario=5),dict(usuario="a"),dict(usuario="Ñu"),
              dict(usuario="a b"),dict(usuario="docente",nombre=None),dict(nombre=None),dict(nombre=""),dict(nombre="a"*61),dict(nombre="a\u200bb"),dict(usuario="?",nombre=""),dict(usuario="ana",externo="sí",nombre=5)):
        await alta(estado=400,**k)
    await alta(estado=409,usuario=" DOCENTE ")
    for nueva in ("Larga pero sin cifras","Con Cifras 12","ConCifras12x","CON-CIFRAS-12"):
        await alta("NORMAS22",nueva=nueva)
    await alta(estado=200,usuario=" Ana ")
    await alta(estado=409)
    await alta("doce ncia",200,usuario="profe",nueva="Clase de prueba 12-34",rol="alumno")       # y cierra la sesión que traía el navegador
    await pide("alumno","GET","claves-ssh",estado=401)
    for i,estado in enumerate((200,200,200,404)):
        await alta("UNICA222",estado,usuario=f"unica{i}")
    # Quien acaba de registrarse entra con lo que ha elegido
    for url in (original,base):
        async with cliente.post(url+"/api/entrar",headers={"Origin":url},json=dict(usuario="ana",clave=CLAVE)) as r:
            assert r.status==200,await r.text()


def cable(*partes):
    return base64.b64encode(b"".join(struct.pack(">I",len(x))+x for x in partes)).decode()


async def ssh(pide):
    claves=[asyncssh.generate_private_key("ssh-ed25519",comment=f"equipo {i} ¡ñ! <b>_@.+-" if i<0 else f"equipo {i} <b>_@.+-") for i in range(12)]
    otras=[asyncssh.generate_private_key(t) for t in ("ecdsa-sha2-nistp256","ecdsa-sha2-nistp384","ecdsa-sha2-nistp521","ssh-ed448")]
    rsa=[await asyncio.to_thread(asyncssh.generate_private_key,"ssh-rsa",key_size=n) for n in (3072,2048)]
    pub=lambda k,f="openssh": k.export_public_key(f).decode()
    linea=pub(claves[0])
    tipo,dato,nota=linea.split(None,2)
    punto=pub(otras[0]).split()
    crudo=base64.b64decode(punto[1])
    rota=lambda i: tipo+" "+base64.b64encode(base64.b64decode(dato)[:i]).decode()
    sk="sk-ssh-ed25519@openssh.com"
    fido=sk+" "+cable(sk.encode(),bytes(range(32)),b"ssh:")+" llave"
    malas=[None,5,True,[],"","  \n ","hola","hola que tal",linea.strip()+"\n"+linea,linea+"\0",claves[0].export_private_key().decode(),"PuTTY-User-Key-File-3: x",tipo,tipo+" ",tipo+" ???",rota(50),rota(20),rota(3),
           "ssh-rsa "+dato,"ssh-otra "+dato,"ssh-otra "+cable(b"ssh-otra",b"x"),pub(claves[0]).strip()+" José",pub(rsa[1]),pub(otras[3]),"-----BEGIN PUBLIC KEY-----",
           punto[0]+" "+base64.b64encode(crudo[:-1]+bytes([crudo[-1]^1])).decode(),"ssh-rsa "+cable(b"ssh-rsa",b"\x04",b"\x7f"*400),"ssh-rsa "+cable(b"ssh-rsa",b"\x01",b"\x7f"*400),"a"*20001,
           "---- BEGIN SSH2 PUBLIC KEY ----\n"+dato,"---- BEGIN SSH2 OTRA ----\n"+dato+"\n---- END SSH2 OTRA ----"]
    for x in malas:
        await pide("gestor","POST","claves-ssh",{"clave":x,"nombre":"Mala"},400)
    await pide(None,"POST","claves-ssh",{"clave":linea},401)
    for i,(k,nombre) in enumerate((("\n "+linea+" ",None),(pub(claves[1],"rfc4716"),""),(pub(claves[2]),"  Portátil \t de\u00a0clase  "),(tipo+"\t"+pub(claves[3]).split()[1],0),(pub(claves[4]),"ñ"*50),(pub(claves[5]),5),
                                   (pub(otras[0]),True),(pub(otras[1]),"dos"),(pub(otras[2]),"tres"),(pub(rsa[0]),"cuatro"))):
        await pide("docente","POST","claves-ssh",{"clave":k,"nombre":nombre},201)
    await pide("docente","POST","claves-ssh",{"clave":linea},409)           # ya tiene diez
    await pide("gestor","POST","claves-ssh",{"clave":linea},409)            # es de otra persona
    await pide("gestor","POST","claves-ssh",{"clave":fido},201)
    await pide("gestor","DELETE","claves-ssh/1",estado=404)
    await pide("docente","DELETE","claves-ssh/1",estado=200)
    await pide("docente","DELETE","claves-ssh/1",estado=404)
    await pide("gestor","POST","claves-ssh",{"clave":linea},201)
    for rol in ("docente","gestor"):
        await pide(rol,"GET","claves-ssh",estado=200)


async def api(pide,datos):
    crea=lambda rol,estado=None,**k: pide(rol,"POST","acceso/claves",{**dict(nombre="Guion",dias=30,clave=CLAVE),**k},estado)
    for rol,estado in (("alumno",403),(None,401)):
        await crea(rol,estado)
        await pide(rol,"DELETE","acceso/claves/1",estado=estado)
    azar=random.Random(5)
    malos=dict(nombre=(None,"","a"*41,5),dias=(None,0,366,1.0,True),permiso=(None,"","otro",5,[]))
    for k,l in malos.items():
        for v in l:
            await crea("docente",400,**{k:v})
    for _ in range(40):
        await crea("docente",400,**{k:azar.choice(malos[k]) for k in azar.sample(sorted(malos),2)})
    _,(rs)=await crea("docente",201)
    fichas=[rs["clave"]]
    for p in ("lectura","asistente","todo"):
        fichas.append((await crea("docente",201,permiso=p,nombre="  Con   espacios "))[1]["clave"])
    fichas.append((await crea("gestor",201,clave=None))[1]["clave"])        # cuenta externa que acaba de entrar
    assert all(re.fullmatch(r"pup_[\w-]{43}",f) for f in fichas) and len(set(fichas))==5
    await pide("gestor","DELETE","acceso/claves/1",estado=404)
    await pide("docente","DELETE","acceso/claves/1",estado=200)
    await pide("docente","DELETE","acceso/claves/1",estado=404)
    for _ in range(9):
        await crea("gestor",201)
    await crea("gestor",409)
    await pide("docente","GET","acceso/claves",estado=200)
    for v in ("mal",None,5,"x"*2000,CLAVE+" "):
        await crea("docente",403,clave=v)
    await crea("docente",429)
    await crea("docente",400,nombre="")
    return fichas


async def paridad(cliente):
    async with portales(inicio) as (a,original,datos,sesiones):
        # Una sesión de administración viendo como el docente
        sesiones["suplente"]=a.abrir_sesion(3)
        h=hashlib.sha256(sesiones["suplente"].encode()).hexdigest()
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            for bd in (a.db,db):
                f=tuple(a.db.execute("SELECT * FROM sesiones WHERE huella=?",(h,)).fetchone())
                if bd is db:
                    db.execute("INSERT INTO sesiones VALUES(?,?,?)",f)
                bd.execute("INSERT INTO suplencias(huella,admin,volver) VALUES(?,1,(SELECT huella FROM sesiones WHERE persona=1))",(h,))
            db.commit()
        async with rust(datos) as base:
            pide=par(cliente,original,base,sesiones)
            for r,d in (("acceso/claves",{}),("claves-ssh",{})):
                await pide("suplente","POST",r,d,403)
                await pide("suplente","DELETE",r+"/1",estado=403)
            await pide("suplente","POST","acceso/inscripciones",dict(grupo="A",rol="alumno",dias=1,maximo=1),201)
            await inscripciones(pide)
            await ssh(pide)
            fichas=await api(pide,datos)
            await altas(pide,cliente,original,base,datos)
        comparar(a,datos)
        async with rust(datos) as base:
            # La clave de lectura se reconoce, pero no puede listar las claves SSH.
            async with cliente.get(base+"/api/claves-ssh",headers={"Authorization":"Bearer "+fichas[1]}) as r:
                assert r.status==403 and "Esta clave de API no permite" in (await r.json())["error"]
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            volcado="\n".join(db.iterdump())
            assert not [f for f in fichas if f in volcado or f[4:] in volcado] and CLAVE not in volcado
            guardadas={x for x, in db.execute("SELECT huella FROM claves_api")}
            assert huella("api",fichas[1]) in guardadas and huella("api",fichas[0]) not in guardadas
            assert coincide(CLAVE,db.execute("SELECT clave FROM personas WHERE usuario='ana'").fetchone()[0])
        await reversion(cliente,datos,sesiones)


async def reversion(cliente,datos,sesiones):
    """Si no se puede anotar, no queda nada: ni la cuenta ni el uso gastado."""
    ruta=datos/"portal.db"
    with closing(sqlite3.connect(ruta)) as db:
        db.execute("DELETE FROM claves_api WHERE persona=2")
        db.commit()
        tablas=("inscripciones","personas","docencia","sesiones","plazos","accesos","claves_api","claves_ssh","fichas","registro")
        foto=lambda: {t:db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tablas}
        antes=foto()
        db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo de prueba'); END")
    una=asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode()
    async with rust(datos) as base:
        for rol,metodo,r,d in ((None,"POST","acceso/registro",dict(clave="ALUMNADO",nombre="Eva",usuario="eva",nueva=CLAVE)),("admin","POST","acceso/inscripciones",dict(grupo="A",rol="alumno",dias=1,maximo=1)),
                               ("admin","DELETE","acceso/inscripciones/1",None),("admin","POST","acceso/claves",dict(nombre="x",dias=1,clave=CLAVE)),("docente","DELETE","acceso/claves/2",None),
                               ("docente","DELETE","claves-ssh/2",None),("admin","POST","claves-ssh",dict(clave=una))):
            h={"Origin":base,**({"Cookie":"vdi_sesion="+sesiones[rol]} if rol else {})}
            async with cliente.request(metodo,base+"/api/"+r,headers=h,json=d) as x:
                t=await x.text()
                assert x.status==500 and "fallo de prueba" not in t and "Set-Cookie" not in x.headers,(r,x.status,t)
    with closing(sqlite3.connect(ruta)) as db:
        despues={t:db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tablas}
        assert antes==despues,[t for t in tablas if antes[t]!=despues[t]]


async def freno_y_carreras(cliente):
    async with portales(inicio) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            async def alta(usuario,c="UNICA222"):
                async with cliente.post(base+"/api/acceso/registro",headers={"Origin":base},json=dict(clave=c,nombre="Uno",usuario=usuario,nueva=CLAVE)) as r:
                    return r.status,await r.json()
            res=await asyncio.gather(*(alta(f"carrera{i}") for i in range(12)))
            assert [x[0] for x in res].count(200)==3 and {x[0] for x in res}<={200,404,409},res
            res=await asyncio.gather(*(alta("misma","ALUMNADO") for _ in range(3)))
            assert sorted(x[0] for x in res)==[200,409,409],res
            for ruta in ("acceso/registro","acceso/registro/mirar"):
                async with cliente.post(base+"/api/"+ruta,json={},headers={"Origin":"http://otro"}) as r:
                    assert r.status==403
                async with cliente.post(base+"/api/"+ruta,data="{}",headers={"Origin":base}) as r:
                    assert r.status==415
                async with cliente.post(base+"/api/"+ruta,json=[],headers={"Origin":base}) as r:
                    assert r.status==400
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert db.execute("SELECT usos FROM inscripciones WHERE clave='UNICA222'").fetchone()==(3,)
            assert db.execute("SELECT COUNT(*) FROM personas WHERE usuario LIKE 'carrera%'").fetchone()==(3,)
        async with rust(datos) as base:
            # Treinta fallos desde la misma dirección, se mire o se intente crear la cuenta
            for i in range(30):
                await igual(cliente,original,base,sesiones,None,"POST","acceso/registro"+("/mirar" if i%2 else ""),{"clave":f"NOVALE{i}"},404)
            for r in ("acceso/registro","acceso/registro/mirar"):
                await igual(cliente,original,base,sesiones,None,"POST",r,{"clave":"ALUMNADO"},429)


async def externos(cliente):
    def solo_externos(a):
        inicio(a)
        a.ajustar("solo_externos",True)
        for p,activo in (("viva",1),("parada",0)):
            a.hacer("INSERT INTO proveedores(id,tipo,nombre,activo,ajustes,creado) VALUES(?,'oidc',?,?,'{}',0)",p,p,activo)
            a.hacer("INSERT INTO fichas VALUES(?,'alta',NULL,?,?)",huella("alta",p),json.dumps(dict(prov=p,ident=dict(nombre="Eva",correo="eva@centro.example",usuario="eva",externo="1",correo_fiable=True))),time.time()+900)
        a.hacer("INSERT INTO fichas VALUES(?,'alta',NULL,'{}',5)",huella("alta","vieja"))
    async with portales(solo_externos) as (a,original,datos,sesiones):
        async with rust(datos) as base:
            pide=par(cliente,original,base,sesiones)
            for ficha in ("","viva","parada","vieja","x"*300):
                await pide(None,"POST","acceso/registro/mirar",{"clave":"ALUMNADO"},200,galleta="vdi_alta="+ficha)
            d=dict(clave="ALUMNADO",nombre="Eva",usuario="eva",nueva=CLAVE)
            await pide(None,"POST","acceso/registro",d,409)
            for ficha in ("parada","vieja",""):
                await pide(None,"POST","acceso/registro",{**d,"externo":True},409,galleta="vdi_alta="+ficha)
            for estado in (200,409):         # la ficha solo vale una vez
                for url in (original,base):
                    async with cliente.post(url+"/api/acceso/registro",json={**d,"externo":True},headers={"Origin":url,"Cookie":"vdi_alta=viva"}) as r:
                        assert r.status==estado,(url,await r.text())
                        assert estado!=200 or r.cookies["vdi_sesion"].value and not r.cookies["vdi_alta"].value
        comparar(a,datos)


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await paridad(cliente)
        await freno_y_carreras(cliente)
        await externos(cliente)


asyncio.run(principal())
