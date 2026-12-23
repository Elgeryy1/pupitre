"""Comparación HTTP de la misma base, con una cuenta de cada rol y sin sesión."""
import aiohttp
from vdi import web

async def comprobar(base, srv, p):
    a=p.a
    def crear(usuario,rol,categoria="general"):
        return a.crear_persona(usuario,usuario.title(),"A",rol,cifrada="externa$$",categoria=categoria)[0]

    admin=1
    gestor=crear("gestion","gestor")
    docente=crear("docencia","docente")
    alumno=crear("alumnado","alumno")
    fuera=crear("fuera","alumno","otra")
    a.hacer("INSERT INTO docencia VALUES(?,'A')",docente)
    a.hacer("INSERT INTO grupos VALUES('general','Á','Con tilde')")
    a.hacer("INSERT INTO secundarios VALUES(?,'otro')",alumno)
    a.hacer("INSERT INTO categorias VALUES('baja','De baja','')")
    a.hacer("INSERT INTO bajas(tipo,clave) VALUES('categoria','baja')")
    a.ajustar("politica:general",dict(minuscula=True,mayuscula=2,numero=1,simbolo=3,dias=10,ultimas=2))
    a.ajustar("politica:general:docente",dict(largo=16,sin_usuario=False))
    a.ajustar("papelera",dict(horas=48,categorias=dict(otra=4,general=12)))
    a.ajustar("limites",dict(general=dict(iops=44),categorias=dict(otra=dict(bajada=100))))
    a.hacer("INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES('Regla',9,1,2,3)")
    a.hacer("INSERT INTO proveedores VALUES('demo','ldap','Directorio',0,'{}',1)")
    a.hacer("INSERT INTO identidades VALUES('demo','otra identidad',?,0,NULL)",alumno)
    sesiones={i:a.abrir_sesion(i) for i in [admin,gestor,docente,alumno,fuera]}
    for i in sesiones:
        a.hacer("INSERT INTO claves_ssh(persona,nombre,clave,huella,creado) VALUES(?,'Prueba','oculto',?,1)",i,str(i))
        a.hacer("INSERT INTO claves_api(persona,nombre,huella,final,creado,caduca) VALUES(?,'Prueba',?,'abcd',1,5)",i,f"oculto{i}")
        a.hacer("INSERT INTO avisos(donde,titulo,autor,creado) VALUES('portal','Aviso',?,0)",i)
        a.hacer("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,autor,creado) VALUES(?,'general','A','alumno',4000000000,1,?,1)",f"ABC{i}",i)
    a.hacer("INSERT INTO compartido VALUES('aviso','1','todos','')")
    a.hacer("INSERT INTO compartido VALUES('regla','1','categoria','general')")

    a.ajustar("conservacion",dict(acciones=8,entradas=9,uso=10))
    a.hacer("INSERT INTO cuotas VALUES('grupo','general/A',?)",'{"ram":4096,"temporales":null}')
    a.hacer("INSERT INTO cuotas VALUES('persona',?,?)",str(alumno),'{"marcha":1,"cpu":null}')
    a.hacer("INSERT INTO cuotas VALUES('limite-categoria','general',?)",'{"personas":30}')
    a.anotar("gestion","Abre el salón","Prueba")
    a.anotar("fuera","Cambia la clase")
    a.anotar("docencia","Abre el aula")
    rutas=["docentes","acceso/condiciones","claves-ssh","acceso/claves","acceso/inscripciones",
           "acceso/avisos","personas","categorias","grupos","almacenaje/ajustes","reglas","limites",
           "categorias/general/arrastre","categorias/general/politica","categorias/general/politica/docente",
           "categorias/general/politica/otro","categorias/otra/politica","categorias/baja/politica","categorias/falta/politica"]
    rutas.extend(["cuota","cuotas","cuotas?ambito=categoria&clave=general","cuotas?ambito=grupo&clave=general%2FA",
        "cuotas?ambito=grupo&clave=general%2Ffalta","cuotas?ambito=rol&clave=alumno","cuotas?ambito=rol&clave=admin",
        "registro","registro?texto=SALON&quien=gesti%C3%B3n","registro?accion=Abre&antes=20000000",
        "registro?desde=2020-01-01&hasta=2024-01-01","registro?desde=roto","registro?csv=1",
        "entradas","entradas?quien=DOCENCIA&grupo=A","entradas?antes=3","entradas?csv=1"])
    for i in [admin,gestor,docente,alumno,fuera,999999]:
        rutas.append(f"cuotas?ambito=persona&clave={i}")
        rutas.extend([f"acceso/personas/{i}",f"personas/{i}/borrar"])

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        async def igual(i,ruta,esperado=None):
            h={"Cookie":"vdi_sesion="+sesiones[i]} if i else {}
            camino="/api/"+ruta
            async with cliente.get(srv.make_url(camino),headers=h) as original, cliente.get(base+camino,headers=h) as rust:
                assert "X-Prueba-Python" not in rust.headers, ("Delegada",i,ruta)
                assert rust.status==original.status and original.status<500, (i,ruta,rust.status,original.status)
                if esperado:
                    assert rust.status==esperado,(i,ruta,rust.status)
                for k in (*web.CABECERAS,"Cache-Control","Content-Type","Set-Cookie","Location","Content-Disposition"):
                    assert original.headers.getall(k,[])==rust.headers.getall(k,[]),(i,ruta,k)
                for r in (original,rust):
                    assert len(await r.read())==r.content_length
                if rust.content_type=="text/csv":
                    assert await original.read()==await rust.read(),(i,ruta)
                else:
                    assert await original.json()==await rust.json(),(i,ruta,await original.json(),await rust.json())
                if ruta in ("claves-ssh","acceso/claves"):
                    assert b"oculto" not in await rust.read()

        for ruta in rutas:
            for i in [admin,gestor,docente,alumno,fuera,None]:
                await igual(i,ruta,401 if i is None else None)
        await igual(gestor,f"acceso/personas/{fuera}",404)
        await igual(docente,f"acceso/personas/{alumno}",200)
        await igual(alumno,"personas",403)
        a.ajustar("condiciones",dict(activas=True,texto="Confirmar",version=9))
        await igual(alumno,"acceso/condiciones",200)
        await igual(alumno,"claves-ssh",403)
        a.ajustar("condiciones",dict(activas=False,texto="",version=9))
        a.hacer("UPDATE personas SET activa=0 WHERE id=?",docente)
        await igual(docente,"acceso/claves",401)
        await igual(admin,"acceso/inscripciones",200)
