"""Retirar un permiso corta lo que está abierto: SSH con un túnel, una descarga, un WebSocket y el escritorio remoto, en los dos portales."""
import asyncio
import json
import time

import aiohttp
import asyncssh
from entradas_base import LARGO, correr, pareja, preparar
from entradas_rdp import CERRADA, abrir, billete, pide
from vdi.partes.examen import PERMISOS

PLAZO=7                                 # Python mira cada tres o cuatro segundos
SUYAS={}
POCAS=asyncio.Semaphore(4)
CASOS=("queda","baja","rol","salir","clave","apagar","borrar","dueno","examen","compartir","parar","sesiones")
TODO={"ssh","tunel","web","ws","rdp"}
# Qué se corta con cada cosa
CORTA=dict(baja=TODO,rol={"ssh","tunel","web","ws"},salir={"web","ws","rdp"},clave={"ssh","tunel"},apagar=TODO,borrar=TODO,dueno=TODO,examen=TODO,compartir={"web","ws"},parar=TODO,sesiones={"web","ws","rdp"},queda=set())
# Lo que en Python no hace esta parte: al apagar, el escritorio remoto se corta porque ya no hay máquina, y la entrada por SSH la corta el
# módulo de exámenes al empezar uno. Aquí la máquina sigue y el examen se pone a mano; Rust lo corta igual.
APARTE={("apagar","rdp"),("examen","ssh"),("examen","tunel")}


def cada_uno(a):
    """Una persona y un escritorio por caso. En «rol» y «compartir», quien mira no es quien lo tiene."""
    preparar(a)
    SUYAS.clear()
    for n in (*CASOS,"mira"):
        g={"parar":"P","compartir":"C","mira":"C"}.get(n,"A")
        i=a.crear_persona("c-"+n,"C "+n,g,"alumno",cifrada="externa$$")[0]
        SUYAS[n]=a.abrir_sesion(i)
        if n!="mira":
            a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,encendido,visores) VALUES(?1,?1,?2,?2,'base',?1,'vdi-'||?1,1024,1,'aislada','listo',0,5,'{\"rdp\":true}')","c"+n,i)
    i=a.crear_persona("profe","Profe","","docente",cifrada="externa$$")[0]
    SUYAS["profe"]=a.abrir_sesion(i)
    a.hacer("INSERT INTO docencia VALUES(?,'A')",i)
    a.hacer("INSERT INTO web_compartida VALUES('ccompartir',8000,1,1)")
    # La base de un portal en marcha no se puede tocar desde fuera: el examen empieza cuando se cambia esa cuenta
    permite=json.dumps({**dict.fromkeys(PERMISOS,False),"red":"nada"})
    a.db.executescript(f"""CREATE TRIGGER empieza AFTER INSERT ON registro WHEN NEW.que LIKE 'Edita la cuenta c-examen%' BEGIN
      INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('z','Final',3,'D','grupo','general/A','A',1,60,'{permite}','{{}}','curso',1);
      INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) SELECT 'z','cexamen',id,'E',{time.time()+9*86400},'dentro' FROM personas WHERE usuario='c-examen'; END""")


async def abierta(l):
    """Espera a que se acabe y dice cuándo."""
    try:
        while await l():
            pass
    except (aiohttp.ClientError,asyncssh.Error,OSError):
        pass
    return time.monotonic()


async def abrirlo(x,k,n,claves):
    """Todo lo que puede tener abierto esa persona: nombre y la espera de su final."""
    quien,i={"rol":"profe","compartir":"mira"}.get(n,n),"c"+n
    res={}
    base,g=await x.visita(k,quien,i)
    r=await x.c.get(base+"/gota",headers={"Cookie":g},timeout=aiohttp.ClientTimeout(total=None))
    assert await r.content.readany()
    x.cierra.append(r.close)
    res["web"]=lambda: r.content.readany()
    ws=await x.c.ws_connect(base+"/ws",headers={"Cookie":g},origin=base)
    x.cierra.append(ws._response.close)
    await ws.send_str("a")
    assert (await ws.receive()).data=="eco:a"
    async def oye(ws):
        return (await ws.receive()).type not in CERRADA
    res["ws"]=lambda: oye(ws)
    if n!="compartir":
        async with POCAS:               # asyncssh rechaza al azar a partir de diez a medio identificar
            s=await x.ssh(k,claves[quien],i if quien==n else f"c-{n}.{i}")
        p=await s.create_process("cat",encoding=None)
        p.stdin.write(b"hola")
        assert await p.stdout.read(4)==b"hola"
        res["ssh"]=lambda: p.stdout.read(100)
        x.cierra.append(s.abort)
        l,e=await s.open_connection("localhost",8000)
        e.write(b"GET /gota HTTP/1.1\r\nHost: x\r\n\r\n")
        assert await l.read(10)
        res["tunel"]=lambda: l.read(10000)
    if quien==n:
        rdp=await abrir(x,k,quien,i)
        x.cierra.append(rdp._response.close)
        await rdp.send_bytes(pide(await billete(x,k,quien,i)))
        await rdp.receive()
        await rdp.send_bytes(b"hola")
        assert (await rdp.receive()).data==b"eco:hola"
        res["rdp"]=lambda: oye(rdp)
    return {q: asyncio.create_task(abierta(f)) for q,f in res.items()}


async def cortes(cliente):
    async with pareja(cliente,cada_uno,webs=14) as x:
        x.sesiones.update(SUYAS)
        claves={n: asyncssh.generate_private_key("ssh-ed25519") for n in SUYAS}
        for n in (*(n for n in CASOS if n!="compartir"),"profe"):
            await x.poner_clave(n,claves[n])
        gente={p["usuario"]:p["id"] for p in x.a.todos("SELECT id,usuario FROM personas")}
        async def tarda(n,k):
            try:
                return await abrirlo(x,k,n,claves)
            except (aiohttp.ClientError,asyncssh.Error,OSError,AssertionError) as err:
                raise AssertionError((n,k,repr(err))) from err
        abiertas=dict(zip([(n,k) for n in CASOS for k in (0,1)],await asyncio.gather(*(tarda(n,k) for n in CASOS for k in (0,1)))))
        n_clave=(await x.uno(0,"clave","GET","claves-ssh"))[1]
        orden=dict(baja=("admin","POST",f"personas/{gente['c-baja']}",dict(activa=False)),rol=("admin","POST",f"personas/{gente['profe']}",dict(rol="alumno")),salir=("salir","POST","salir",{}),
                   clave=("clave","DELETE",f"claves-ssh/{n_clave[0]['id']}",None),apagar=("apagar","POST","escritorios/capagar/apagar",{}),borrar=("admin","DELETE","escritorios/cborrar",None),
                   dueno=("admin","POST","equipos/cdueno/dueno",dict(dueno=gente["alumno"])),examen=("admin","POST",f"personas/{gente['c-examen']}",dict(nombre="Otro")),
                   compartir=("admin","POST","entradas/compartir",dict(escritorios=["ccompartir"],puerto=None)),parar=("admin","POST","aula/bloquear",dict(ambito=dict(tipo="grupo",valor="general/P"))),
                   sesiones=("admin","POST",f"personas/{gente['c-sesiones']}/sesiones",{}))
        assert not any(t.done() for l in abiertas.values() for t in l.values())
        tabla={}
        # Uno detrás de otro, sin esperar a que se corte: cada cual tiene su propio reloj
        for n,(rol,metodo,ruta,d) in orden.items():
            antes=time.monotonic()
            for k in (0,1):
                s,r=await x.uno(k,rol,metodo,ruta,d)
                assert s==200,(n,k,s,r)
            if n=="examen":
                x.a.examenes.cargar()
            tabla[n]=antes
        await asyncio.sleep(0)
        fin=max(tabla.values())+PLAZO
        esperan=[abiertas[n,k][q] for n in orden for k in (0,1) for q in CORTA[n] if q in abiertas[n,k] and (k or (n,q) not in APARTE)]
        await asyncio.wait(esperan,timeout=fin-time.monotonic())
        mal,peor=[],[0,0]
        for n in CASOS:
            for k in (0,1):
                for q,t in abiertas[n,k].items():
                    if not k and (n,q) in APARTE:
                        continue
                    debe=q in CORTA[n]
                    if t.done()!=debe:
                        mal.append((n,("Python","Rust")[k],q,"no se corta" if debe else "se corta"))
                    elif debe:
                        peor[k]=max(peor[k],t.result()-tabla[n])
        assert not mal,mal
        print("lo que más ha tardado: Python %.2f s, Rust %.2f s"%tuple(peor))
        assert peor[1]<=max(peor[0],1)+.5,peor
        # Y ya no se vuelve a entrar
        for n in ("baja","apagar","borrar","parar","examen"):
            for k in (0,1):
                assert (await x.uno(k,n,"POST",f"entradas/c{n}/web",dict(puerto=8000)))[0] in (401,404,409),(n,k)
        # Quitar el permiso a todo el mundo corta lo que queda, menos el escritorio remoto, que va aparte
        antes=time.monotonic()
        await x.pide("admin","POST","ajustes/entradas",dict(quien=dict(ssh=[],web=[])),200)
        for k in (0,1):
            l=abiertas["queda",k]
            await asyncio.wait([l[q] for q in ("ssh","tunel","web","ws")],timeout=PLAZO)
            assert [q for q,t in l.items() if not t.done()]==["rdp"],(k,l)
        for l in abiertas.values():
            for t in l.values():
                t.cancel()


async def apagarlo(cliente):
    """Desactivar un servicio cierra su puerto y lo que hay abierto; volver a activarlo lo abre otra vez."""
    async with pareja(cliente) as x:
        k=asyncssh.generate_private_key("ssh-ed25519")
        await x.poner_clave("docente",k)
        async def abre(n):
            base,g=await x.visita(n,"docente","e")
            r=await x.c.get(base+"/gota",headers={"Cookie":g})
            await r.content.readany()
            s=await x.ssh(n,k)
            x.cierra+=[r.close,s.abort]
            p=await s.create_process("cat",encoding=None)
            p.stdin.write(b"a")
            await p.stdout.read(1)
            return base,asyncio.create_task(abierta(lambda: r.content.readany())),asyncio.create_task(abierta(lambda: p.stdout.read(9)))
        async def oye(n,puerto):
            try:
                (await asyncio.open_connection("127.0.0.1",puerto))[1].close()
                return True
            except OSError:
                return False
        for _ in range(2):
            l=await asyncio.gather(abre(0),abre(1))
            await x.pide("admin","POST","ajustes/entradas",dict(web=False),200)
            await asyncio.wait([v[1] for v in l],timeout=PLAZO)
            assert [(v[1].done(),v[2].done()) for v in l]==[(True,False)]*2
            assert not any([await oye(n,int(v[0].rsplit(":",1)[1])) for n,v in enumerate(l)])
            await x.pide("admin","POST","ajustes/entradas",dict(ssh=False),200)
            await asyncio.wait([v[2] for v in l],timeout=PLAZO)
            assert all(v[2].done() for v in l) and not any([await oye(n,x.b+LARGO*n) for n in (0,1)])
            await x.pide("docente","POST","entradas/e/web",dict(puerto=8000),403)
            await x.pide("admin","POST","ajustes/entradas",dict(ssh=True,web=True),200)
            assert all([await oye(n,x.b+LARGO*n) for n in (0,1)])


if __name__=="__main__":
    correr(cortes=cortes,apagarlo=apagarlo)
