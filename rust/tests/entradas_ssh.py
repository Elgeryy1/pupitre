"""El servidor SSH del portal frente a Python: quién entra, qué se puede hacer dentro y qué no se puede reenviar."""
import asyncio
import hashlib
import time

import asyncssh
from entradas_base import LARGO, correr, hasta, pareja, preparar


def clave(tipo="ssh-ed25519",**x):
    return asyncssh.generate_private_key(tipo,"ana@casa",**x)


async def cada(f):
    """Lo mismo en los dos, y lo que ha pasado."""
    py,rs=await asyncio.gather(f(0),f(1))
    assert py==rs,(py,rs)
    return rs


async def fallo(espera):
    """Con qué error acaba."""
    try:
        r=await espera
    except asyncssh.PermissionDenied:
        return "denegado"
    except asyncssh.ChannelOpenError as err:
        return err.code,err.reason
    except (asyncssh.Error,OSError) as err:
        return type(err).__name__
    r.close()
    return "entra"


async def quien(cliente):
    async with pareja(cliente) as x:
        k=clave()
        for c in (None,k):
            assert await cada(lambda n: fallo(x.ssh(n,c)))=="denegado"
        assert await cada(lambda n: fallo(x.ssh(n,None,password="x")))=="denegado"
        await x.poner_clave("alumno",k)
        for tipo,o in (("ssh-rsa",dict(key_size=3072)),("ecdsa-sha2-nistp256",{}),("ecdsa-sha2-nistp384",{}),("ecdsa-sha2-nistp521",{})):
            otra=clave(tipo,**o)
            await x.poner_clave("alumno",otra)
            assert await cada(lambda n: fallo(x.ssh(n,otra)))=="entra",tipo
        async def dice(n,c,usuario):
            async with x.ssh(n,c,usuario) as s:
                r=await s.run("eco hola",encoding=None)
                return r.exit_status,r.stdout,r.stderr
        kl,kd,kg=clave(),clave(),clave()
        await x.poner_clave("libre",kl)
        await x.poner_clave("docente",kd)
        await x.poner_clave("gestor",kg)
        ok=(0,b"hola\xff\0\n",b"")
        for c,u,sale in ((k,"e",ok),(k,"E",ok),(k,"alumno.f",ok),(k,"ALUMNO.E",ok),(k,"l",None),(k,"libre.l",None),(k,"nada",None),(k,"p",None),(k,"w",None),(k,"../e",None),(k,"e' OR 1=1",None),(k,"ñ",None),
                         (kl,"l",ok),(kl,"e",None),(kd,"e",ok),(kd,"alumno.e",ok),(kd,"g",ok),(kg,"g",None),(kg,"e",ok),(kg,"b",None)):
            r=await cada(lambda n: dice(n,c,u))
            assert (r==ok)==(sale==ok),(u,r)
            assert sale or r[0]==1 and r[1]==b"" and r[2].startswith(b"Pupitre: ") and r[2].endswith(b"\r\n"),(u,r)
        assert "No tienes ningún escritorio con ese nombre. Pon delante de la @ uno de estos:\r\n  e\r\n  f\r\n" in (await cada(lambda n: dice(n,k,"nada")))[2].decode()
        # Se apunta el uso y quién entra, una vez por conexión
        assert (await x.uno(1,"alumno","GET","estado"))[1]["entradas"]==(await x.uno(0,"alumno","GET","estado"))[1]["entradas"]==dict(ssh=True,web=True,companeros=0)
        for n in (0,1):
            usadas=[c["usado"] for c in (await x.uno(n,"alumno","GET","claves-ssh"))[1]]
            assert usadas[0] and all(u is None for u in usadas[1:]),usadas          # las otras no llegaron a abrir nada
        def apuntes(l):
            return sorted((r["quien"],r["que"]) for r in l["filas"] if "SSH en" in r["que"])
        r=[(await x.uno(n,"admin","GET","registro"))[1] for n in (0,1)]
        assert apuntes(r[0])==apuntes(r[1]) and ("libre","Entra por SSH en «L» de libre") in apuntes(r[1]),(apuntes(r[0]),apuntes(r[1]))
        # Fuera: cuenta obligada a cambiar la contraseña o desactivada, clave quitada, y nadie tiene permiso
        await x.pide("admin","POST","ajustes/entradas",dict(quien=dict(ssh=[])),200)
        assert await cada(lambda n: fallo(x.ssh(n,k)))=="denegado"
        assert await cada(lambda n: dice(n,kd,"e"))==ok
        await x.pide("admin","POST","ajustes/entradas",dict(quien=dict(ssh=[dict(con="persona",valor="6")])),200)
        assert await cada(lambda n: fallo(x.ssh(n,k)))=="denegado"
        assert await cada(lambda n: dice(n,kl,"l"))==ok
        await x.pide("admin","POST","personas/6",dict(activa=False),200)
        assert await cada(lambda n: fallo(x.ssh(n,kl)))=="denegado"
        await x.pide("admin","POST","ajustes/entradas",dict(ssh=False),200)
        assert await cada(lambda n: fallo(x.ssh(n,kd)))=="ConnectionRefusedError"


async def dentro(cliente):
    """Órdenes, terminal, señales, archivos y túneles."""
    async with pareja(cliente) as x:
        k=clave()
        await x.poner_clave("alumno",k)
        def con(f):
            async def g(n):
                async with x.ssh(n,k) as s:
                    return await f(s)
            return cada(g)
        async def orden(s,que,**o):
            r=await s.run(que,encoding=None,**o)
            return r.exit_status,r.exit_signal and r.exit_signal[:2],r.stdout,r.stderr
        assert await con(lambda s: orden(s,"mal"))==(3,None,b"sale",b"falla")
        assert (await con(lambda s: orden(s,"muere")))[1]==("KILL",True)
        grande=bytes(range(256))*8000
        r=await con(lambda s: orden(s,"cat",input=grande))
        assert r[0]==0 and hashlib.sha256(r[2]).digest()==hashlib.sha256(grande).digest()
        assert len((await con(lambda s: orden(s,"grande")))[2])==64*65536
        async def senal(s):
            p=await s.create_process("espera",encoding=None)
            await p.stdout.readline()
            p.send_signal("TERM")
            r=await p.wait()
            return r.exit_signal and r.exit_signal[0]
        assert await con(senal)=="TERM"
        async def terminal(s):
            p=await s.create_process(term_type="xterm-raro",term_size=(91,31),env={"LC_ALL":"es_ES","PATH":"mala"},encoding=None)
            res=[await p.stdout.readline()]
            p.change_terminal_size(100,40)
            res.append(await p.stdout.readline())
            p.stdin.write(b"hola\n")
            res.append(await p.stdout.readline())
            p.stdin.write(b"fin")
            return *res,(await p.wait()).exit_status
        assert await con(terminal)==(b"consola xterm-raro (91, 31, 0, 0) [('LC_ALL', 'es_ES')]\n",b"100x40\n",b"eco:hola\n",7)
        async def archivos(s):
            async with s.start_sftp_client() as f:
                async with f.open("/nota.txt","rb") as a:
                    d=await a.read()
                return d,sorted(await f.listdir("/"))
        assert await con(archivos)==(b"hola",[".","..","nota.txt"])
        async def varias(s):
            return await asyncio.gather(*(orden(s,f"eco {n}") for n in range(20)))
        assert [r[2] for r in await con(varias)]==[b"%d\xff\0\n"%n for n in range(20)]
        # Túneles: solo a esa máquina
        async def tunel(s,sitio,puerto):
            try:
                l,e=await s.open_connection(sitio,puerto)
            except asyncssh.ChannelOpenError as err:
                return err.code,err.reason if err.code==1 else ""      # lo que diga la máquina no se repite
            e.write(b"GET /estilo.css HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            r=await l.read()
            e.close()
            return r.split(b"\r\n\r\n")[1]
        x.m.pedidos.clear()
        for sitio in ("localhost","127.0.0.1","::1","","e","LOCALHOST"):
            assert await con(lambda s: tunel(s,sitio,8000))==b"h1{color:rgb(1,2,3)}",sitio
        assert set(x.m.pedidos)=={8000}
        x.m.pedidos.clear()
        for sitio in ("10.77.0.1","192.168.1.1","0.0.0.0","127.0.0.2","portal","localhost.evil.example","f","[::1]"," localhost"):
            assert (await con(lambda s: tunel(s,sitio,8000)))==(1,"Los tuneles solo llegan al propio escritorio: usa localhost"),sitio
        for puerto in (0,65536,70000):
            assert (await con(lambda s: tunel(s,"localhost",puerto)))[0]==1,puerto
        assert not x.m.pedidos
        assert (await con(lambda s: tunel(s,"localhost",81)))[0]==2                  # allí no escucha nadie
        # Ni puertos en el portal, ni sus archivos, ni otras vías
        async def nada(s):
            res=[]
            for f in (lambda: s.forward_remote_port("",0,"localhost",22),lambda: s.forward_remote_port("127.0.0.1",0,"localhost",22),lambda: s.forward_remote_path("/tmp/pupitre-no","/tmp/x"),
                      lambda: s.open_unix_connection("/run/libvirt/libvirt-sock"),lambda: s.create_tun(lambda: asyncssh.SSHTunTapSession()),lambda: s.create_tap(lambda: asyncssh.SSHTunTapSession()),
                      lambda: s.create_session(asyncssh.SSHClientSession,subsystem="otro")):
                try:
                    r=await f()
                    r=r[0] if isinstance(r,tuple) else r
                    r.close()
                    res.append("abre")
                except (asyncssh.Error,asyncssh.ChannelListenError,OSError):
                    res.append("no")
            return res
        assert await con(nada)==["no"]*7


def dos(a):
    preparar(a)
    a.hacer("UPDATE escritorios SET nombre='Mi web (1)' WHERE id='e'")
    a.hacer("UPDATE escritorios SET nombre='mi web 1' WHERE id='f'")


async def nombres(cliente):
    """Nombres repetidos, máquinas que no contestan bien y la clave de la máquina cambiada."""
    async with pareja(cliente,dos) as x:
        k=clave()
        await x.poner_clave("alumno",k)
        async def dice(n,u):
            async with x.ssh(n,k,u) as s:
                r=await s.run("eco 1",encoding=None)
                return r.exit_status,(r.stdout+r.stderr).decode("latin1").encode("latin1").decode("utf8","replace")
        for u in ("mi-web-1","alumno.mi-web-1"):
            r=await cada(lambda n: dice(n,u))
            assert r[0]==1 and "varios escritorios" in r[1] and "\r\n  e\r\n" in r[1],r
        for r in await x.pide("alumno","GET","entradas/e",estado=200):
            assert r["ssh"]["nombre"]=="e" and r["ssh"]["huella"].startswith("SHA256:")
        for sale in (b"falta",b"nadie",b"tarjeta",b"direccion",b"arranque",b"",b"ok root; ssh-ed25519 AAAA",b"ok ana ssh-ed25519 "+b"A"*60,b"\xff"*9000,b"ok ana "+b" ".join(asyncssh.generate_private_key("ssh-ed25519").export_public_key().split()[:2])):
            x.m.agente["e"]=sale
            r=await cada(lambda n: dice(n,"e"))
            assert r[0]==1 and r[1].startswith("Pupitre: "),(sale,r)
        x.m.agente.clear()
        assert (await cada(lambda n: dice(n,"e")))[0]==0
        for n in (0,1):         # la huella que se enseña es la de verdad
            async with x.ssh(n,k) as s:
                h=(await x.uno(n,"alumno","GET","entradas/e"))[1]["ssh"]["huella"]
                assert s.get_server_host_key().get_fingerprint()==h
        # Con la clase parada, no
        await x.pide("docente","POST","aula/bloquear",dict(ambito=dict(tipo="grupo",valor="general/A")),200)
        assert "ha parado la clase" in (await cada(lambda n: dice(n,"e")))[1]


async def topes(cliente):
    """Conexiones por persona, canales por conexión y freno a quien prueba claves."""
    async with pareja(cliente) as x:
        k=clave()
        await x.poner_clave("alumno",k)
        async def muchas(n):
            abiertas=[]
            try:
                for _ in range(20):
                    abiertas.append(await x.ssh(n,k))
                try:                        # una más: entra y se le despide
                    async with x.ssh(n,k) as s, asyncio.timeout(5):
                        await s.wait_closed()
                except asyncssh.Error:
                    pass
                s=abiertas[0]
                ps,sin=[],0
                async def una():
                    nonlocal sin
                    try:
                        ps.append(await s.create_process("espera",encoding=None))
                    except asyncssh.ChannelOpenError:
                        sin+=1
                await asyncio.gather(*(una() for _ in range(30)))
                return len(ps),sin
            finally:
                for s in abiertas:
                    s.close()
        assert await cada(muchas)==(20,10)
        async def sigue(n):
            async def f():
                return await fallo(x.ssh(n,k))=="entra"
            return await hasta(f)
        assert await cada(sigue) is True
        # Sesenta que fallan en un minuto: después no se atiende ni a quien tiene clave
        async def frena(n):
            mala=clave()
            malos=[]
            for _ in range(6):
                malos+=await asyncio.gather(*(fallo(x.ssh(n,mala)) for _ in range(10)))
            async def f():
                return await fallo(x.ssh(n,k))
            async def ya():
                return await f() not in ("entra","denegado")
            await hasta(ya)
            return set(malos)
        assert await cada(frena)=={"denegado"}


async def calla(cliente):
    """Quien se conecta y no se identifica no ocupa sitio para siempre. Tarda veinte segundos: no va con las demás."""
    async with pareja(cliente) as x:
        async def espera(n):
            l,e=await asyncio.open_connection("127.0.0.1",x.b+LARGO*n)
            antes=time.monotonic()
            await asyncio.wait_for(l.read(),30)
            e.close()
            return 18<time.monotonic()-antes<23
        assert await cada(espera) is True


if __name__=="__main__":
    correr(quien=quien,dentro=dentro,nombres=nombres,topes=topes,calla=calla)
