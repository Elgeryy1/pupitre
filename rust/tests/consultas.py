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
    a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,creado) VALUES('Aula',?,'grupo','general/A','02','08:50',1)",docente)
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Clase',?,'otra',1)",admin)
    a.hacer("INSERT INTO codocentes VALUES('d',?)",docente)
    a.hacer("INSERT INTO tareas(id,titulo,carpeta,autor,despliegue,creado,limite,recoge) VALUES('t','Título','Carpeta',?,'d',4000000000,100,1)",admin)
    a.hacer("INSERT INTO tarea_archivos VALUES('t','oculto','A',12)")
    for n,(quien,pedida,cuando,encendido) in enumerate([('alumno',99,130,0),('limite',98,500,0),('alumno',99,130,110),('limite',100,150,0)]):
        a.hacer("""INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,entrega_por,entrega_pedida,entrega_cuando,entrega_encendido,lote)
                   VALUES('t',?,?,'A','a','A',?,?,?,?,'oculto')""",str(n),alumno,quien,pedida,cuando,encendido)
    for i,tipo,valor in [('q','grupo','general/A'),('r','despliegue','d'),('s','grupo','otra/A')]:
        a.hacer("""INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
                   VALUES(?,'Primera',?,?,?,'grupo','general',1,20)""",i,docente,tipo,valor)
    for n,persona in enumerate([alumno,fuera]):
        a.hacer("""INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,equipo,por,
                   solicitada,congelada,viva,huella,huellas,bytes,avisada,borrada) VALUES(?,'q',?,'Nombre','u','A','e','PC','oculto',
                   '{"plantilla":"P","cpu":2,"ram":4096,"tpm":1}','limite',20,?,1,'huella','{"nvram":"1","disco":"2"}',500,4000000000,?)""",
                   f"{n:012}",persona,30+n*700,5000 if n else None)
    # Un despliegue puede quedarse sin dueño: su horario se sigue listando.
    a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('huerfano','Sin dueño',NULL,'general',1)")
    a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,creado) VALUES('Huérfano',?,'despliegue','huerfano','0','08:00',1)",docente)
    rutas=["docentes","acceso/condiciones","claves-ssh","acceso/claves","acceso/inscripciones",
           "acceso/avisos","personas","categorias","grupos","almacenaje/ajustes","reglas","limites",
           "categorias/general/arrastre","categorias/general/politica","categorias/general/politica/docente",
           "categorias/general/politica/otro","categorias/otra/politica","categorias/baja/politica","categorias/falta/politica"]
    rutas.extend(["horarios","tareas/t","tareas/ausente","entregas",*(f"entregas/maquinas/{n:012}" for n in range(3))])
    rutas.extend(["cuota","cuotas","cuotas?ambito=categoria&clave=general","cuotas?ambito=grupo&clave=general%2FA",
        "cuotas?ambito=grupo&clave=general%2Ffalta","cuotas?ambito=rol&clave=alumno","cuotas?ambito=rol&clave=admin",
        "registro","registro?texto=SALON&quien=gesti%C3%B3n","registro?accion=Abre&antes=20000000",
        "registro?desde=2020-01-01&hasta=2024-01-01","registro?desde=roto","registro?csv=1",
        "registro?desde=2020-W01&hasta=2024W01","registro?desde=2020-1-1&hasta=2024-01-01","registro?desde=%202020-01-01",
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
        await igual(alumno,"entregas/maquinas/000000000000",200)
        await igual(fuera,"entregas/maquinas/000000000000",404)
        await igual(gestor,"tareas/t",404)
        await igual(docente,"tareas/t",200)
        a.ajustar("condiciones",dict(activas=True,texto="Confirmar",version=9))
        await igual(alumno,"acceso/condiciones",200)
        await igual(alumno,"claves-ssh",403)
        a.ajustar("condiciones",dict(activas=False,texto="",version=9))
        a.hacer("UPDATE personas SET activa=0 WHERE id=?",docente)
        await igual(docente,"acceso/claves",401)
        await igual(admin,"acceso/inscripciones",200)
