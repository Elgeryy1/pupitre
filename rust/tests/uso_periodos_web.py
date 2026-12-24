"""Uso por periodos en un navegador de verdad, contra el portal en Rust con el motor simulado. No entra en «cargo test»: necesita Playwright.

    NAV=/ruta/de/chromium [FOTOS=carpeta] python3 tests/uso_periodos_web.py target/debug/pupitre"""
import asyncio
import datetime as dt
import os
from pathlib import Path
import time

from solo_base import portales, rust
from playwright.async_api import async_playwright

os.environ["TZ"]="Europe/Madrid"
time.tzset()
FOTOS=Path(os.environ.get("FOTOS") or "target/fotos-uso")
ERRORES=[]
HOY=dt.date.today()
MES_PASADO=HOY.replace(day=1)-dt.timedelta(1)


def preparar(a):
    a.hacer("INSERT INTO docencia VALUES(3,'G2')")
    a.hacer("UPDATE personas SET grupo='G1' WHERE id=4")
    for n in (5,6):
        a.crear_persona(f"alumno{n}",f"Persona {n}","G2","alumno",cifrada="externa$$")
    ahora=time.time()
    # Tres meses de clases por las mañanas, sin nada en el futuro.
    for n in range(95):
        d=HOY-dt.timedelta(n)
        if d.weekday()>4:
            continue
        for p,g,hora,largo in ((4,"G1",9,2+n%3),(5,"G2",10,1+n%4),(6,"G2",10,n%2)):
            desde=time.mktime(dt.datetime(d.year,d.month,d.day,hora).timetuple())
            if largo and desde+largo*3600<ahora:
                a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES(?,?,?,?,?,'alumno',?,'general',1024,1,?,?,0)",
                        f"e{p}",f"Equipo {p}",p,f"alumno{p}",f"Persona {p}",g,desde,desde+largo*3600)


async def vuelta(navegador,url,sesiones,ancho,rol,oscuro=False):
    c=await navegador.new_context(viewport={"width":ancho,"height":900},reduced_motion="reduce",timezone_id="Europe/Madrid",locale="es-ES",color_scheme="dark" if oscuro else "light")
    await c.add_cookies([{"name":"vdi_sesion","value":sesiones[rol],"url":url}])
    p=await c.new_page()
    p.on("pageerror",lambda x:ERRORES.append(str(x)))
    p.on("console",lambda m:m.type=="error" and "status of 400" not in m.text and ERRORES.append(m.text))
    await p.goto(url+"/#actividad/uso" if rol!="docente" else url+"/#actividad")

    async def foto(nombre,entera=True):
        await p.screenshot(path=str(FOTOS/f"{nombre}-{rol}-{ancho}{'-oscuro' if oscuro else ''}.png"),full_page=entera)
        assert await p.evaluate("document.documentElement.scrollWidth <= innerWidth"),("se sale",nombre,ancho)

    periodo=p.get_by_label("Periodo",exact=True)
    cabeza=p.locator(".periodo-uso")
    await p.locator(".grafica").wait_for()
    assert await periodo.input_value()=="mes"
    texto=await cabeza.inner_text()
    assert "se compara con" in texto and str(HOY.year) in texto,texto
    assert await p.get_by_role("button",name="Siguiente",exact=True).is_disabled()
    assert await p.locator(".barra-antes").count()>5 and await p.locator(".grafica .barra-uso").count()>0
    await foto("mes")
    await p.get_by_text("Ver los datos").click()
    assert await p.locator(".grafica-caja th").all_inner_texts()==["Día","Este periodo","Anterior"] or await p.locator(".grafica-caja tbody tr").count()>=28
    await foto("tabla")
    # Atrás, adelante y hoy, sin ratón.
    await p.get_by_role("button",name="Anterior",exact=True).focus()
    await p.keyboard.press("Enter")
    nombre_mes=("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre").split()
    await p.locator(".periodo-uso strong",has_text=f"{nombre_mes[MES_PASADO.month-1].title()} de {MES_PASADO.year}").wait_for()
    await p.get_by_role("button",name="Hoy",exact=True).click()
    await p.locator(".periodo-uso strong",has_text=f"{nombre_mes[HOY.month-1].title()} de {HOY.year}").wait_for()
    for clase,empieza,cabecera in (("dia","",None),("semana","Semana del",None),("curso","Curso ",None),("fechas","Del ",None),("mes","",None)):
        await periodo.select_option(clase)
        if empieza:
            await p.locator(".periodo-uso strong",has_text=empieza).wait_for()
        await p.locator(".periodo-uso").wait_for()
        await p.wait_for_timeout(300)
        await foto(clase,False)
    await periodo.select_option("fechas")
    await p.get_by_label("Desde").fill((HOY-dt.timedelta(400)).isoformat())
    await p.get_by_text("Revisa las fechas.").wait_for()
    await foto("mal",False)
    await p.get_by_label("Desde").fill((HOY-dt.timedelta(9)).isoformat())
    await p.locator(".periodo-uso").wait_for()
    await p.get_by_label("Grupo").select_option("general/G2")
    await p.get_by_label("Reparto").select_option("escritorio")
    await p.get_by_role("cell",name="Equipo 5").first.wait_for()
    assert await p.get_by_role("cell",name="Equipo 4").count()==0
    async with p.expect_download() as d:
        await p.get_by_role("button",name="Exportar").click()
    assert (await d.value).suggested_filename.endswith(".csv")
    await foto("grupo")
    await periodo.select_option("mes")
    await p.locator(".grafica").wait_for()
    await p.locator(".grafica rect[fill=transparent]").nth(2).hover()
    await p.locator(".globo").wait_for()
    assert "Antes:" in await p.locator(".globo").inner_text()
    await periodo.select_option("curso")
    await p.locator(".periodo-uso strong",has_text="Curso").wait_for()
    for _ in range(2):
        await p.get_by_role("button",name="Anterior",exact=True).click()
        await p.wait_for_timeout(500)
    await p.locator(".aviso-uso").wait_for()
    await foto("borrado",False)
    await c.close()


async def principal():
    FOTOS.mkdir(parents=True,exist_ok=True)
    async with portales(preparar) as (_,original,datos,sesiones):
        async with rust(datos) as base:
            async with async_playwright() as pw:
                navegador=await pw.chromium.launch(executable_path=os.environ.get("NAV") or None)
                for ancho in (1280,390):
                    await vuelta(navegador,base,sesiones,ancho,"admin")
                await vuelta(navegador,base,sesiones,1280,"docente")
                await vuelta(navegador,base,sesiones,1280,"admin",True)
                # El portal de Python no tiene la ruta: la vista de siempre.
                c=await navegador.new_context(viewport={"width":1280,"height":900},timezone_id="Europe/Madrid",locale="es-ES")
                await c.add_cookies([{"name":"vdi_sesion","value":sesiones["admin"],"url":original}])
                p=await c.new_page()
                p.on("pageerror",lambda x:ERRORES.append(str(x)))
                await p.goto(original+"/#actividad/uso")
                await p.locator(".grafica").wait_for()
                assert await p.locator(".periodo-uso").count()==0 and await p.get_by_label("Fechas").count()==1
                await navegador.close()
    assert not ERRORES,ERRORES
    print("Uso por periodos en el navegador: bien, fotos en",FOTOS)


asyncio.run(principal())
