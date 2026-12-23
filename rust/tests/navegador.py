"""La web de verdad, con Chromium, contra el portal en Rust y contra el de Python a la vez: mismos pasos y lo que se ve, comparado.

    python3 -B tests/navegador.py target/debug/pupitre [ordenador|movil] [admin …]

Cuenta como fallo de Rust lo que en Python va bien. Con FOTOS=carpeta deja una captura de cada fallo y con NAVEGADOR=ruta se elige el Chromium."""
import asyncio
from contextlib import asynccontextmanager
import difflib
import io
import json
import os
from pathlib import Path
import re
import sys
import time

from playwright.async_api import async_playwright, expect
FOTOS,NAVEGADOR=os.environ.get("FOTOS"),os.environ.get("NAVEGADOR")
from solo_base import ROLES, portales, rust
from PIL import Image
from pruebas import test_equipos as doble
from vdi.almacen import cifrar
from vdi.partes import equipos

CLAVE="una clave larga de prueba"
MEDIDAS={"ordenador":dict(width=1360,height=850),"movil":dict(width=390,height=800)}
# De Thiago: se recorren y se anota lo que falle, sin contarlo.
AJENAS=("practicas","examenes","entregas","moodle")
RARO=re.compile(r"\bundefined\b|\bNaN\b|\[object \w+\]|Invalid Date")
VIGIA="""addEventListener("securitypolicyviolation",(e)=>console.error("CSP "+e.effectiveDirective+" "+e.blockedURI));
addEventListener("unhandledrejection",(e)=>console.error("promesa sin tratar: "+(e.reason?.message||e.reason)));"""
# Lo que se ve en la página o en el diálogo de encima, con los rótulos que no son texto.
TEXTO="""()=>{const q=[...document.querySelectorAll("dialog[open]")].at(-1)||document.querySelector("main")||document.body;
return [q.innerText,...[...q.querySelectorAll("[title],[aria-label],[placeholder]")].map((x)=>[x.title,x.getAttribute("aria-label"),x.placeholder].filter(Boolean).join(" | ")),
...[...q.querySelectorAll("input:not([type=password]):not([type=file]),select,textarea")].map((x)=>(x.name||x.id)+"="+(x.type==="checkbox"||x.type==="radio"?x.checked:x.value))].join("\\n")}"""
CAMBIA=[(r"https?://127\.0\.0\.1:\d+|127\.0\.0\.1:\d+","PORTAL"),(r"\d{4}-\d\d-\d\dT\d\d:\d\d","MOMENTO"),(r"\d{1,2}/\d{1,2}/\d{2,4}(, \d{1,2}:\d\d(:\d\d)?)?","MOMENTO"),(r"\b\d{1,2}:\d\d(:\d\d)?\b","HORA"),
    (r"\b[A-Z2-9]{4}-[A-Z2-9]{4}\b","CLAVE"),(r"\b[a-z]{6}-[a-z]{6}-[a-z]{6}\d\d\b","TEMPORAL"),(r"…[\w-]{4}\b","…FIN"),(r"\b[\w-]{20,}\b","FICHA"),(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}","MAC"),
    # Los discos de mentira de Python ocupan mil bytes, y los de Rust, ninguno.
    (r"\b[\d.]+(,\d+)? [GMK]B\b|–","#")]

def limpio(t):
    for de,a in CAMBIA:
        t=re.sub(de,a,t)
    return [x for x in (re.sub(r"\s+"," ",x).strip() for x in t.split("\n")) if x]

class Motor(doble.Motor):
    def __init__(self):
        super().__init__()
        for i in ("base","e","f","d","j"):
            self.nuevo("vdi-"+i)

def con_medios(iniciar):
    def nuevo(self,portal):
        iniciar(self,portal)
        self.t=doble.Almacen(self.m)
    return nuevo

def sembrar(a):
    clave=cifrar(CLAVE)
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','Otro centro')")
    for u,n,g,r,c in (("ana.gil","Ana Gil","A","alumno","general"),("jose.nunez","José Núñez","B","alumno","general"),("ajena","Ajena","Z","alumno","otra"),("profe","Profe Dos","","docente","general")):
        a.crear_persona(u,n,g,r,categoria=c,cifrada=clave)
    a.hacer("UPDATE personas SET clave=?",clave)
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES('base','Linux de clase','Con lo de siempre','vdi-base','lista',5,2)")
    a.hacer("INSERT INTO compartido VALUES('plantilla','base','todos','')")
    for i,nombre,dueno in (("e","Escritorio de Alumno",4),("f","Escritorio de Ana",5),("d","Escritorio de Docente",3),("j","Escritorio de Ajena",7)):
        a.hacer("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so) VALUES(?,?,?,?,'base',?,?,1024,1,'aislada','apagado',?,'linux')",i,nombre,dueno,dueno,i,"vdi-"+i,time.time()-3600)
    a.ajustar("papelera",{"horas":168,"categorias":{}})

class Sitio:
    """Un portal y sus navegadores, uno por persona."""
    def __init__(self,nombre,url,nav,medida):
        self.nombre,self.url,self.nav,self.medida=nombre,url,nav,medida
        self.faltas,self.vistas,self.donde,self.paseo,self.paginas,self.codigos=[],{},"",False,{},set()
        self.pendientes,self.guardado=0,{}

    def falta(self,tipo,que):
        x=(self.donde,tipo,re.sub(r"\b[\w-]{12,}\b(?=/|$|\?|\")","ID"," ".join(limpio(que)))[:600])
        if x not in self.faltas:
            self.faltas.append(x)

    async def persona(self,quien):
        c=await self.nav.new_context(viewport=MEDIDAS[self.medida],locale="es-ES",timezone_id="Europe/Madrid",is_mobile=self.medida=="movil",has_touch=self.medida=="movil",accept_downloads=True)
        await c.add_init_script(VIGIA)
        p=await c.new_page()
        p.set_default_timeout(8000)
        p.on("pageerror",lambda e:self.falta("excepción",str(e)))
        p.on("console",lambda m:self.falta("consola",m.text) if m.type=="error" and "Failed to load resource" not in m.text else None)
        p.on("request",lambda r:self.cuenta(r,1))
        p.on("requestfinished",lambda r:self.cuenta(r,-1))
        def fallida(r):
            self.cuenta(r,-1)
            if r.failure and "ERR_ABORTED" not in r.failure:
                self.falta("sin respuesta",f"{r.method} {r.url} {r.failure}")
        p.on("requestfailed",fallida)
        def respuesta(r):
            if r.status>=400 and r.status not in self.codigos and not (self.paseo and r.request.method!="GET"):
                self.falta("petición",f"{r.status} {r.request.method} {r.url.removeprefix(self.url).split('?')[0]}")
        p.on("response",respuesta)
        # Al pasear solo se mira: lo que cambiaría algo no llega al portal.
        async def corta(ruta):
            if self.paseo and ruta.request.method!="GET":
                await ruta.fulfill(status=409,json={"error":"Paseo."})
            else:
                await ruta.continue_()
        await p.route("**/api/**",corta)
        self.paginas[quien]=self.p=p
        return p

    def cuenta(self,r,n):
        if "/api/" in r.url:
            self.pendientes=max(0,self.pendientes+n)

    async def calma(self,ms=120):
        quieto=0
        for _ in range(250):
            quieto=0 if self.pendientes else quieto+20
            if quieto>=ms:
                return
            await asyncio.sleep(.02)

    @asynccontextmanager
    async def paso(self,nombre,*codigos,ver=True):
        """Un fallo se apunta y se sigue por el siguiente. `codigos`: respuestas de error que aquí se esperan."""
        self.donde,self.codigos=nombre,set(codigos)
        try:
            yield
            await self.calma()
            if ver:
                await self.mira()
        except Exception as e:
            self.falta("paso",str(e).split("Call log")[0] or type(e).__name__)
            if FOTOS:
                Path(FOTOS).mkdir(parents=True,exist_ok=True)
                await self.p.screenshot(path=Path(FOTOS)/f"{self.nombre}-{self.medida}-{re.sub(r'[^a-z0-9]+','-',nombre.lower())}.png")
            await self.cierra()
        await self.calma()
        self.codigos=set()

    async def mira(self,clave=None):
        t=await self.p.evaluate(TEXTO)
        for m in RARO.finditer(t):
            self.falta("texto",t[max(0,m.start()-60):m.end()+40].replace("\n"," "))
        if await self.p.evaluate("document.documentElement.scrollWidth>innerWidth+1"):
            self.falta("desborde",await self.p.evaluate("location.hash"))
        self.vistas[clave or self.donde]=limpio(t)

    async def cierra(self):
        await self.p.evaluate("()=>{for(const d of [...document.querySelectorAll('dialog[open]')].reverse()){delete d.dataset.fijo;d.close()}document.querySelectorAll('details.menu[open]').forEach((d)=>{d.open=false});document.querySelectorAll('#avisos .mal button').forEach((b)=>b.click())}")

    # Manejar la página
    @property
    def d(self):
        return self.p.locator("dialog[open]").last

    async def ve(self,vista):
        await self.cierra()
        await self.p.evaluate("(v)=>{location.hash=v}","#"+vista)
        await self.calma()

    async def pulsa(self,nombre,en=None,n=0,exacto=True):
        en=en or (self.d if await self.p.locator("dialog[open]").count() else self.p.locator("main"))
        await en.get_by_role("button",name=nombre,exact=exacto).nth(n).click()

    async def menu(self,en,opcion):
        m=en.locator("details.menu:not(.otras):not(.filtros)").first
        for _ in range(4):       # el refresco puede repintarlo justo al abrirlo
            await m.evaluate("(x)=>{x.open=true}")
            try:
                return await m.get_by_role("button",name=opcion,exact=True).click(timeout=2500)
            except Exception as e:
                fallo=e
        raise fallo

    async def rellena(self,**campos):
        f=self.d if await self.p.locator("dialog[open]").count() else self.p.locator("#app")
        for k,v in campos.items():
            c=f.locator(f"[name='{k}']").first
            tipo=await c.evaluate("(x)=>x.tagName==='SELECT'?'select':x.type")
            if tipo=="select":
                await c.select_option(v)
            elif tipo=="checkbox":
                await c.set_checked(v)
            else:
                await c.fill(str(v))

    async def envia(self,boton,aviso=None,**campos):
        await self.rellena(**campos)
        antes=await self.d.element_handle()
        await self.pulsa(boton,self.d)
        try:
            await self.p.wait_for_function("(d)=>!d.open||d.querySelector('[role=alert]:not([hidden])')",arg=antes)
        except Exception as e:
            raise AssertionError(f"«{boton}» no cierra el diálogo") from e
        if await antes.evaluate("(d)=>d.open"):
            raise AssertionError(f"«{boton}»: "+await antes.evaluate("(d)=>d.querySelector('[role=alert]:not([hidden])').textContent"))
        if aviso:
            await self.dice(aviso)

    async def dice(self,texto):
        await expect(self.p.locator("#avisos")).to_contain_text(texto)

    def ficha(self,nombre):
        return self.p.locator("article.tarjeta",has=self.p.get_by_role("heading",name=nombre,exact=True)).first

    def fila(self,texto):
        return self.p.locator("main tbody tr",has_text=texto).first

    async def estado(self,nombre,texto):
        await expect(self.ficha(nombre).locator(".esquina > .chapa").first).to_have_text(texto,timeout=15000)

    async def hay(self,texto,en=None):
        await expect((en or self.p.locator("main")).get_by_text(texto).first).to_be_visible()

async def entra(s,usuario,mal=False):
    p=await s.persona(usuario)
    async with s.paso(f"entrar como {usuario}",401,403):
        await p.goto(s.url)
        await s.mira("página de entrada")
        await expect(p.get_by_role("heading",name="Entrar")).to_be_visible()
        if mal:
            await s.rellena(usuario=usuario,clave="no es esta clave")
            await p.get_by_role("button",name="Entrar",exact=True).click()
            await expect(p.get_by_role("alert")).to_be_visible()
        await s.rellena(usuario=usuario,clave=CLAVE)
        await p.get_by_role("button",name="Entrar",exact=True).click()
        await expect(p.get_by_role("heading",name="Escritorios",exact=True)).to_be_visible(timeout=15000)

async def escritorios(s):
    p=s.p
    async with s.paso("crear un escritorio"):
        await s.ve("")
        await s.pulsa("Nuevo escritorio")
        await s.mira("diálogo de nuevo escritorio")
        await s.rellena(encender=False)
        await s.envia("Crear escritorio",nombre="Nuevo")
        await s.estado("Nuevo","Parado")
    async with s.paso("iniciar y parar"):
        await s.pulsa("Iniciar",s.ficha("Nuevo"))
        await s.estado("Nuevo","En marcha")
        await s.pulsa("Parar",s.ficha("Nuevo"))
        await s.estado("Nuevo","Parado")
    async with s.paso("reiniciar y forzar"):
        await s.pulsa("Iniciar",s.ficha("Nuevo"))
        await s.estado("Nuevo","En marcha")
        await s.menu(s.ficha("Nuevo"),"Reiniciar")
        await s.calma()
        await s.estado("Nuevo","En marcha")
        await s.menu(s.ficha("Nuevo"),"Forzar reinicio")
        await s.pulsa("Forzar")
        await s.calma()
        await s.estado("Nuevo","En marcha")
        await s.menu(s.ficha("Nuevo"),"Forzar parada")
        await s.pulsa("Forzar")
        await s.estado("Nuevo","Parado")
    async with s.paso("editar un escritorio"):
        await s.menu(s.ficha("Nuevo"),"Editar")
        await s.mira("diálogo de editar")
        await s.envia("Guardar",nombre="Cambiado",detalle="Con otra descripción",ram="1024",cpu="1",disco2="5",apagar_inactivo="60")
        await s.estado("Cambiado","Parado")
    async with s.paso("información de un escritorio"):
        await s.pulsa("Información",s.ficha("Cambiado"))
        await expect(s.d.locator(".disco-info")).to_contain_text("GB")
        await s.mira("diálogo de información")
        await s.cierra()
    async with s.paso("definición XML"):
        await s.menu(s.ficha("Cambiado"),"Ver el XML")
        await expect(s.d.locator("pre")).to_contain_text("domain")
        await s.cierra()
    async with s.paso("imagen del escritorio"):
        await s.menu(s.ficha("Cambiado"),"Editar")
        await s.d.locator("input[type=file]").set_input_files(dict(name="a.png",mimeType="image/png",buffer=s.guardado["png"]))
        await expect(s.d.locator(".muestra img")).to_be_visible()
        await expect(s.d.get_by_role("button",name="Quitar",exact=True).last).to_be_visible()
        await s.d.locator(".imagen").get_by_role("button",name="Quitar",exact=True).click()
        await expect(s.d.locator(".muestra img")).to_have_count(0)
        await s.cierra()
    async with s.paso("puntos de recuperación"):
        await s.menu(s.ficha("Cambiado"),"Puntos de recuperación")
        await s.d.get_by_label("Nombre del punto").fill("Antes de nada")
        await s.pulsa("Guardar punto")
        await expect(s.d.locator(".puntos li")).to_have_count(1,timeout=15000)
        await expect(s.d.get_by_role("button",name="Volver",exact=True)).to_be_enabled(timeout=15000)
        await s.mira("un punto guardado")
        await s.pulsa("Volver")
        await s.pulsa("Volver a este punto")
        await expect(s.d.locator(".puntos li")).to_have_count(2,timeout=15000)
        await s.d.locator("#cada").select_option("semana")
        await s.calma()
        await expect(s.d.get_by_role("button",name="Ampliar",exact=True)).to_be_enabled(timeout=15000)
        await s.pulsa("Ampliar")
        await s.envia("Ampliar","Disco ampliado",gib="40")
        await s.pulsa("Borrar «Antes de nada»")
        await s.pulsa("Borrar")
        await expect(s.d.locator(".puntos li")).to_have_count(1,timeout=15000)
    async with s.paso("restaurar"):
        await s.cierra()
        await s.menu(s.ficha("Cambiado"),"Restaurar")
        await s.pulsa("Restaurar")
        await s.calma()
        await s.estado("Cambiado","Parado")
    async with s.paso("formas de abrirlo y enlace directo"):
        await s.menu(s.ficha("Cambiado"),"Formas de abrirlo")
        await s.envia("Guardar","Guardado")
        await s.menu(s.ficha("Cambiado"),"Enlace directo")
        await s.pulsa("Crear enlace")
        await expect(s.d.get_by_label("Enlace directo")).to_have_value(re.compile("/enlace#"))
        await s.pulsa("Ya lo he copiado")
        await s.menu(s.ficha("Cambiado"),"Enlace directo")
        await s.pulsa("Quitar el enlace")
        await s.pulsa("Quitar")
        await s.dice("Enlace quitado")
    async with s.paso("límites de velocidad de un escritorio"):
        await s.menu(s.ficha("Cambiado"),"Límites de velocidad")
        await s.mira("diálogo de límites")
        await s.envia("Guardar","Límites guardados",bajada="20")
    async with s.paso("cambiar de dueño"):
        await s.menu(s.ficha("Cambiado"),"Cambiar de dueño")
        await s.envia("Cambiar",dueno="3")
        await expect(s.ficha("Cambiado")).to_have_count(0)
    async with s.paso("tabla, filtros y búsqueda"):
        await s.pulsa("Ver como tabla")
        await expect(p.locator("main tbody tr").first).to_be_visible()
        await s.mira("escritorios en tabla")
        await p.get_by_label("Buscar escritorios").fill("nunez")
        await s.calma()
        await s.pulsa("Quitar filtros") if await p.get_by_role("button",name="Quitar filtros").count() else await p.get_by_label("Buscar escritorios").fill("")
        await s.pulsa("Ver como tarjetas")

async def papelera(s):
    async with s.paso("eliminar a la papelera"):
        await s.ve("")
        await s.pulsa("Nuevo escritorio")
        await s.rellena(encender=False)
        await s.envia("Crear escritorio",nombre="Para tirar")
        await s.estado("Para tirar","Parado")
        await s.menu(s.ficha("Para tirar"),"Eliminar")
        await s.pulsa("Eliminar")
        await expect(s.ficha("Para tirar")).to_have_count(0,timeout=15000)
    async with s.paso("recuperar de la papelera"):
        await s.ve("papelera")
        await s.hay("Para tirar")
        await s.mira("papelera con algo")
        await s.pulsa("Recuperar",s.fila("Para tirar"))
        await s.dice("vuelve a estar disponible")
        await s.ve("")
        await s.estado("Para tirar","Parado")
    async with s.paso("borrar del todo"):
        await s.menu(s.ficha("Para tirar"),"Eliminar")
        await s.pulsa("Eliminar")
        await expect(s.ficha("Para tirar")).to_have_count(0,timeout=15000)
        await s.ve("papelera")
        await s.pulsa("Borrar del todo",s.fila("Para tirar"))
        await s.pulsa("Borrar del todo")
        await expect(s.fila("Para tirar")).to_have_count(0,timeout=15000)
    async with s.paso("ajustes de la papelera"):
        await s.pulsa("Ajustes")
        await s.mira("diálogo de ajustes de almacenamiento")
        await s.envia("Guardar","Ajustes guardados",horas="72",auto="semana",maximo="4")

async def plantillas(s):
    async with s.paso("guardar como plantilla"):
        await s.ve("")
        await s.pulsa("Nuevo escritorio")
        await s.envia("Crear escritorio",nombre="Molde")
        await s.estado("Molde","En marcha")
        await s.menu(s.ficha("Molde"),"Guardar como plantilla")
        await s.envia("Guardar plantilla",nombre="Del molde",detalle="Sacada de un escritorio")
        await s.calma()
        await s.estado("Molde","Parado")
        await s.ve("plantillas")
        await expect(s.ficha("Del molde").locator(".chapa.paso")).to_have_count(0,timeout=15000)
    async with s.paso("nombre, portada y visibilidad de una plantilla"):
        await s.menu(s.ficha("Del molde"),"Nombre y descripción")
        await s.envia("Guardar",nombre="Molde nuevo",detalle="Otra")
        await s.menu(s.ficha("Molde nuevo"),"Poner una portada")
        await s.d.locator("[name=imagen]").set_input_files(dict(name="a.png",mimeType="image/png",buffer=s.guardado["png"]))
        await s.envia("Usar esta imagen")
        await expect(s.ficha("Molde nuevo").locator(".visor img")).to_be_visible()
        assert await s.ficha("Molde nuevo").locator(".visor img").evaluate("async(i)=>{await i.decode();return i.naturalWidth>0}")
        await s.menu(s.ficha("Molde nuevo"),"Quitar la portada")
        await expect(s.ficha("Molde nuevo").locator(".visor img")).to_have_count(0)
        await s.menu(s.ficha("Molde nuevo"),"Ocultar")
        await expect(s.ficha("Molde nuevo").locator(".chapa",has_text="Oculta")).to_be_visible()
        await s.menu(s.ficha("Molde nuevo"),"Mostrar")
        await expect(s.ficha("Molde nuevo").locator(".chapa",has_text="Oculta")).to_have_count(0)
    async with s.paso("compartir y ver quién usa una plantilla"):
        await s.pulsa("Compartir",s.ficha("Molde nuevo"))
        await s.d.get_by_label("Docente",exact=True).check()
        await s.mira("diálogo de compartir")
        await s.envia("Guardar")
        await s.menu(s.ficha("Linux de clase"),"Ver quién la usa")
        await s.hay("Escritorio de Ana",s.d)
        await s.mira("quién usa la plantilla")
        await s.cierra()
    async with s.paso("cambiar el contenido y publicar"):
        await s.menu(s.ficha("Molde nuevo"),"Cambiar el contenido")
        await s.envia("Abrir en un escritorio","Lo tienes en «Escritorios»",ram="1024",cpu="1")
        await s.hay("cambios sin publicar",s.ficha("Molde nuevo"))
        await s.pulsa("Publicar",s.ficha("Molde nuevo"))
        await s.pulsa("Publicar")
        await expect(s.ficha("Molde nuevo").locator(".chapa",has_text="Versión 2")).to_be_visible(timeout=15000)
    async with s.paso("duplicar, convertir y eliminar una plantilla"):
        await s.menu(s.ficha("Molde nuevo"),"Duplicar")
        await s.envia("Duplicar",nombre="Copia uno")
        await expect(s.ficha("Copia uno").locator("details.menu")).to_have_count(1,timeout=15000)
        await s.menu(s.ficha("Copia uno"),"Duplicar")
        await s.envia("Duplicar",nombre="Copia dos")
        await expect(s.ficha("Copia dos").locator("details.menu")).to_have_count(1,timeout=15000)
        await s.menu(s.ficha("Copia uno"),"Convertir en escritorio")
        await s.envia("Convertir","Lo tienes en «Escritorios»",ram="1024",cpu="1")
        await expect(s.ficha("Copia uno")).to_have_count(0,timeout=15000)
        await s.menu(s.ficha("Copia dos"),"Eliminar")
        await s.pulsa("Eliminar",exacto=False)
        await expect(s.ficha("Copia dos")).to_have_count(0,timeout=15000)

async def medios(s):
    async with s.paso("subir un medio"):
        await s.ve("medios")
        await s.pulsa("Añadir un medio",n=0)
        await s.d.get_by_label("Archivo",exact=True).set_input_files(dict(name="debian.iso",mimeType="application/octet-stream",buffer=doble.ISO))
        await s.envia("Añadir",detalle="Para instalar")
        await expect(s.p.locator("article.medio").get_by_role("button",name="Crear escritorio")).to_be_visible(timeout=15000)
    async with s.paso("editar y compartir un medio"):
        m=s.p.locator("article.medio").first
        await s.menu(m,"Editar")
        await s.envia("Guardar",nombre="Debian de clase")
        await s.menu(m,"Compartir")
        await s.d.get_by_label("Todo el mundo").check()
        await s.envia("Guardar")
        await s.hay("Debian de clase")
    async with s.paso("crear desde un CD"):
        await s.pulsa("Crear escritorio",s.p.locator("article.medio").first)
        await s.mira("diálogo de crear desde un CD")
        await s.rellena(encender=False)
        await s.envia("Crear escritorio",nombre="Desde CD")
        await s.ve("")
        await s.estado("Desde CD","Parado")

async def personas(s):
    p=s.p
    async with s.paso("nueva cuenta"):
        await s.ve("personas")
        await s.pulsa("Nueva cuenta")
        await s.mira("diálogo de nueva cuenta")
        await s.envia("Crear cuenta",nombre="Eva Paz",usuario="eva.paz",grupo="A",rol="alumno")
        await s.hay("eva.paz",s.d)
        s.guardado["temporal"]=await s.d.locator("code").nth(1).inner_text()
        await s.mira("contraseña temporal")
        await s.pulsa("Ya las he guardado")
        await s.hay("Eva Paz")
    async with s.paso("editar una cuenta"):
        await s.menu(s.fila("Eva Paz"),"Editar")
        await s.mira("diálogo de editar cuenta")
        await s.d.locator("fieldset .casilla",has_text="B").first.click()
        await s.envia("Guardar","Cambios guardados",nombre="Eva Paz Ruiz")
        await s.hay("Eva Paz Ruiz")
    async with s.paso("desactivar y activar"):
        await s.menu(s.fila("Eva Paz Ruiz"),"Desactivar")
        await s.pulsa("Desactivar")
        await s.dice("Cuenta desactivada")
        await expect(s.fila("Eva Paz Ruiz")).to_contain_text("Desactivada")
        await s.menu(s.fila("Eva Paz Ruiz"),"Activar")
        await s.dice("Cuenta activada")
    async with s.paso("contraseña nueva y pedir que la cambie"):
        await s.menu(s.fila("Eva Paz Ruiz"),"Contraseña nueva")
        await s.pulsa("Generar otra")
        await s.hay("eva.paz",s.d)
        s.guardado["temporal"]=await s.d.locator("code").nth(1).inner_text()
        await s.pulsa("Ya las he guardado")
        await s.menu(s.fila("José Núñez"),"Pedir que la cambie")
        await s.envia("Pedirla","Pedida a 1 cuenta")
        await s.calma()
        await s.menu(s.fila("José Núñez"),"No pedirle otra contraseña")
        await s.dice("Hecho.")
    async with s.paso("correo y cuentas externas"):
        await s.menu(s.fila("José Núñez"),"Correo y cuentas externas")
        await s.envia("Guardar","Correo guardado",correo="jose@ejemplo.test")
    async with s.paso("filtros de personas"):
        await p.get_by_label("Buscar personas").fill("nunez")
        await expect(p.locator("main tbody tr")).to_have_count(1)
        await p.get_by_label("Buscar personas").fill("")
        await p.get_by_label("Tipo de cuenta",exact=True).select_option("docente")
        await expect(p.locator("main tbody tr")).to_have_count(2)
        await p.get_by_label("Tipo de cuenta",exact=True).select_option("")
    async with s.paso("cuota de una persona"):
        await s.menu(s.fila("José Núñez"),"Cuota")
        await s.mira("diálogo de cuota")
        await s.d.locator("input[type=number]").first.fill("3")
        await s.envia("Guardar","Cuota guardada")
    async with s.paso("acciones en bloque"):
        for n in ("Eva Paz Ruiz","José Núñez"):
            await p.get_by_label("Elegir a "+n,exact=True).check()
        await s.pulsa("Cambiar de grupo")
        await s.envia("Aplicar",grupo="C")
        await s.dice("Grupo cambiado: 2 cuentas")
        await s.pulsa("Quitar selección")
    async with s.paso("altas con un CSV"):
        await p.locator("main summary",has_text="CSV").click()
        await s.pulsa("Crear cuentas desde un CSV")
        await s.d.get_by_label("Contenido del CSV").fill("nombre;usuario;grupo;rol;sobra\nMar Soler;;SMX 1A;alumno;x\nPep Mas;pep.mas;;docente;\nMala;;;rey;\nAna Gil;ana.gil;A;alumno;")
        await s.pulsa("Revisar")
        await s.hay("cuentas nuevas",s.d)
        await s.mira("revisión del CSV de altas")
        await s.pulsa("Crear 2 cuentas")
        await s.hay("pep.mas",p.get_by_role("dialog",name="Cuentas creadas"))
        await s.pulsa("Ya las he guardado")
        await s.hay("Mar Soler")
    async with s.paso("cambios con un CSV"):
        await p.locator("main summary",has_text="CSV").click()
        await s.pulsa("Actualizar cuentas con un CSV")
        await s.d.get_by_label("Archivo CSV").set_input_files(dict(name="c.csv",mimeType="text/csv",buffer="usuario;nombre;grupo;activa\npep.mas;Pep Más Año;;\nnadie;;A;\n".encode("cp1252")))
        await s.pulsa("Revisar")
        await s.hay("1 cuenta cambia",s.d)
        await s.mira("revisión del CSV de cambios")
        await s.pulsa("Actualizar 1 cuenta")
        await s.hay("Pep Más Año")
    async with s.paso("exportar personas"):
        await p.locator("main summary",has_text="CSV").click()
        async with p.expect_download() as d:
            await s.pulsa("Exportar las que se ven aquí")
        t=Path(await (await d.value).path()).read_text("utf-8-sig")
        s.vistas["CSV de personas"]=limpio(t)
    async with s.paso("ver como otra persona"):
        await s.menu(s.fila("José Núñez"),"Ver como esta persona")
        await s.pulsa("Ver como esta persona")
        await s.hay("Estás viendo Pupitre como")
        await s.mira("suplencia")
        await s.pulsa("Volver a mi cuenta")
        await expect(p.locator(".suplente")).to_have_count(0)
        await expect(p.locator("main")).to_be_visible()
    async with s.paso("eliminar una cuenta"):
        await s.ve("personas")
        await s.menu(s.fila("Mar Soler"),"Eliminar")
        await s.pulsa("Eliminar")
        await s.dice("Cuenta eliminada")
        await expect(s.fila("Mar Soler")).to_have_count(0)

async def grupos(s):
    p=s.p
    async with s.paso("grupos"):
        await s.ve("personas/grupos")
        await s.pulsa("Nuevo grupo")
        await s.envia("Crear grupo",nombre="Taller",detalle="Por la tarde")
        await s.hay("Por la tarde")
        await s.menu(s.fila("Taller"),"Editar")
        await s.envia("Guardar",nuevo="Taller 2")
        await s.menu(s.fila("Taller 2"),"Docentes")
        await s.d.locator("input[type=checkbox]").first.check()
        await s.envia("Guardar","Docentes asignados")
        await s.menu(s.fila("Taller 2"),"Cuota y límites")
        await s.mira("diálogo de cuota de grupo")
        await s.d.locator("input[type=number]").first.fill("2")
        await s.envia("Guardar","Cuota guardada")
    async with s.paso("eliminar un grupo"):
        await s.menu(s.fila("Taller 2"),"Eliminar")
        await s.pulsa("Eliminar")
        await s.dice("Grupo eliminado")
    async with s.paso("categorías"):
        await s.ve("personas/categorias")
        await s.pulsa("Nueva categoría")
        await s.envia("Crear categoría",nombre="Tercera",detalle="De paso")
        await s.hay("De paso")
        await s.menu(s.fila("Tercera"),"Normas de contraseña")
        await s.mira("diálogo de normas")
        await s.envia("Guardar",largo="12",numero="1")
        await s.calma()
        await s.menu(s.fila("Tercera"),"Eliminar")
        await s.envia("Eliminar para siempre","Se está eliminando",confirma="Tercera")
        await expect(s.fila("Tercera")).to_have_count(0,timeout=15000)
    async with s.paso("cuota por tipo de cuenta"):
        await s.pulsa("Cambiar",s.fila("Alumnado"))
        await s.d.locator("input[type=number]").first.fill("6")
        await s.envia("Guardar","Cuota guardada")

async def clase(s):
    async with s.paso("preparar una clase"):
        await s.ve("")
        await s.pulsa("Preparar una clase",n=0)
        await s.mira("diálogo de preparar una clase")
        await s.envia("Preparar clase",grupo="A",lista="Leo Sanz\nIris Vila",plantilla="base",ram="1024",cpu="1")
        await s.hay("leo.sanz",s.p.get_by_role("dialog",name="Cuentas creadas"))
        await s.pulsa("Ya las he guardado")
        await expect(s.p.locator("article.tarjeta",has_text="Iris Vila").locator(".chapa").first).to_have_text("Parado",timeout=15000)
    async with s.paso("órdenes a un grupo"):
        g=s.p.locator("main section.grupo",has=s.p.get_by_role("heading",name="A",exact=False)).first
        await s.pulsa("Iniciar todos",g)
        await s.dice("iniciando")
        await expect(s.p.locator("article.tarjeta",has_text="Iris Vila").locator(".chapa").first).to_have_text("En marcha",timeout=15000)

async def aula(s):
    p=s.p
    async with s.paso("aula en vivo"):
        await s.ve("aula")
        await p.get_by_label("Grupo o despliegue").select_option(value="grupo:general/A")
        await s.mira("aula de un grupo")
        await s.pulsa("Atención")
        await s.dice("Clase parada")
        await s.pulsa("Soltar la clase")
        await expect(p.get_by_role("button",name="Soltar la clase")).to_have_count(0)
    async with s.paso("mensaje a la clase"):
        await s.pulsa("Mensaje")
        await s.envia("Enviar","Mensaje enviado",texto="Guardad el trabajo")
    async with s.paso("asistencia"):
        await s.ve("asistencia")
        await s.pulsa("Ver asistencia")
        await s.hay("se conectaron")

async def redes(s):
    async with s.paso("red de prácticas"):
        await s.ve("redes")
        await s.pulsa("Nueva red",n=0)
        await s.mira("diálogo de nueva red")
        await s.envia("Crear red",nombre="Cliente y servidor",grupo="general/A")
        await s.hay("Cliente y servidor")
        await s.hay("Escritorio de Ana")
    async with s.paso("editar y compartir una red"):
        r=s.p.locator("section.red-p",has_text="Cliente y servidor").first
        await s.menu(r,"Editar")
        await s.envia("Guardar",nombre="Red de clase",rango="192.168.77.0/24")
        await s.hay("192.168.77.0/24")
        r=s.p.locator("section.red-p",has_text="Red de clase").first
        await s.menu(r,"Compartir")
        await s.d.get_by_label("Profe Dos",exact=False).check()
        await s.envia("Guardar")
        await s.pulsa("Quitar",r.locator("tr",has_text="Escritorio de Ana"))
        await s.dice("Desconectado")
    async with s.paso("redes personales"):
        await s.ve("redes")
        await s.pulsa("Redes personales")
        await s.envia("Dar redes personales",grupo="general/A")
        await expect(s.p.locator("section.red-p")).not_to_have_count(1)
    async with s.paso("redes de un escritorio"):
        await s.ve("")
        await s.menu(s.p.locator("article.tarjeta",has_text="Ana Gil").first,"Redes")
        await s.mira("diálogo de redes de un escritorio")
        await s.d.get_by_label("Red de clase",exact=False).first.check()
        await s.pulsa("Guardar")
        await s.dice("Redes guardadas")
    async with s.paso("eliminar una red"):
        await s.ve("redes")
        await s.menu(s.p.locator("section.red-p",has_text="Red de clase").first,"Eliminar")
        await s.pulsa("Eliminar")
        await s.dice("Red eliminada")

async def reservas(s):
    p=s.p
    async with s.paso("activar un recurso"):
        await s.ve("reservas")
        await s.pulsa("Recursos") if await p.get_by_role("heading",name="No hay nada que reservar").count() else await s.menu(p.locator("main .util"),"Recursos")
        await s.mira("diálogo de recursos")
        await s.pulsa("Nuevo recurso")
        await s.envia("Guardar","Recurso guardado",nombre="Licencia CAD",detalle="Dos puestos",unidades="2")
        await expect(s.d).to_contain_text("Licencia CAD")
        await s.cierra()
    async with s.paso("reservar"):
        await s.ve("horarios")
        await s.ve("reservas")
        await s.pulsa("Reservar")
        await s.mira("diálogo de reservar")
        d=await p.evaluate("(()=>{const d=new Date(Date.now()+86400000);return d.toLocaleDateString('sv-SE')})()")
        op=await s.d.locator("[name=recurso] option",has_text="Licencia CAD").get_attribute("value")
        await s.envia("Reservar","Reserva hecha",recurso=op,para="g:general/A",puestos="1",fecha=d,desde="10:00",hasta="11:00",titulo="Dibujo")
        r=p.locator(".cal-reserva",has_text="Dibujo").first
        await expect(r).to_be_visible()
        await r.click()
        await s.mira("detalle de una reserva")
        await s.pulsa("Anular la reserva")
        await s.dice("Reserva anulada")
        await expect(p.locator(".cal-reserva",has_text="Dibujo")).to_have_count(0)
    async with s.paso("vista de semana y de día"):
        for t in ("Semana","Día","Siguiente","Anterior","Hoy"):
            await s.pulsa(t)
            await s.calma()
    async with s.paso("reglas de reserva"):
        await s.menu(p.locator("main .util"),"Reglas")
        await s.pulsa("Nueva regla")
        await s.envia("Crear","Regla creada",nombre="Corta",duracion="60")
        await expect(s.d).to_contain_text("Corta")
        await s.mira("diálogo de reglas")
        await s.menu(s.d.locator("tr",has_text="Corta"),"Eliminar")
        await s.pulsa("Eliminar")

async def horarios(s):
    async with s.paso("horario"):
        await s.ve("horarios")
        await s.pulsa("Nuevo horario",n=0)
        await s.mira("diálogo de nuevo horario")
        for n in range(7):
            await s.d.locator(f"[data-dia='{n}']").set_checked(True,force=True)
        await s.envia("Guardar","Horario guardado",nombre="Mañanas",para="grupo:general/A",encender="08:00",apagar="14:00")
        await s.hay("Mañanas")
        await s.pulsa("Hoy no",s.fila("Mañanas"))
        await s.dice("Hoy no se hará")
        await expect(s.fila("Mañanas")).to_contain_text("Hoy sí")
        await s.menu(s.fila("Mañanas"),"Editar")
        await s.envia("Guardar","Horario guardado",nombre="Tardes",activo=False)
        await s.hay("Desactivado")
    async with s.paso("festivos"):
        await s.pulsa("Festivos")
        await s.envia("Guardar",fechas="2030-12-25\n2031-01-06")
        await s.hay("Próximos días sin horarios")
    async with s.paso("pasar y eliminar un horario"):
        await s.menu(s.fila("Tardes"),"Pasar a otro docente")
        await s.envia("Pasar","Horario pasado",persona="3")
        await s.menu(s.fila("Tardes"),"Eliminar")
        await s.pulsa("Eliminar")
        await expect(s.fila("Tardes")).to_have_count(0)

async def despliegues(s):
    p=s.p
    async with s.paso("nuevo despliegue"):
        await s.ve("despliegues")
        await s.pulsa("Nuevo despliegue")
        await s.mira("diálogo de nuevo despliegue")
        await s.d.locator("[name=nombre]").first.fill("Práctica de redes")
        await s.d.locator("[name=plantilla]").select_option("base")
        await s.d.locator("[name=ram]").select_option("1024")
        await s.d.locator("fieldset .casilla",has_text=re.compile("^A")).first.click()
        await s.pulsa("Crear despliegue")
        await expect(p.get_by_role("heading",name="Práctica de redes")).to_be_visible(timeout=15000)
        await expect(p.locator("main tbody .chapa.paso")).to_have_count(0,timeout=20000)
    async with s.paso("órdenes a un despliegue"):
        await s.pulsa("Iniciar todos")
        await s.dice("Iniciando")
        await expect(p.locator("main tbody .chapa.listo").first).to_be_visible(timeout=15000)
        await expect(p.locator("main tbody .chapa.paso")).to_have_count(0,timeout=20000)
        await s.pulsa("Parar todos")
        await s.pulsa("Parar")
        await expect(p.locator("main tbody .chapa.listo")).to_have_count(0,timeout=20000)
    async with s.paso("ocultar, mostrar y editar un despliegue"):
        await s.pulsa("Ocultar",p.locator("main .util"))
        await s.dice("Oculto")
        await s.pulsa("Mostrar",p.locator("main .util"))
        await s.dice("Visible.")
        await s.menu(p.locator("main .util"),"Editar")
        await s.envia("Guardar",detalle="Con dos máquinas",restaurable=False)
        await s.hay("no puede restaurar")
    async with s.paso("añadir otro escritorio por persona"):
        await s.menu(p.locator("main .util"),"Añadir otro escritorio por persona")
        await s.d.locator("[name=plantilla]").select_option("base")
        await s.d.locator("[name=nombre]").fill("Servidor")
        await s.pulsa("Añadir")
        await expect(p.locator("main thead")).to_contain_text("Servidor")
        await expect(p.locator("main tbody .chapa.paso")).to_have_count(0,timeout=20000)
    async with s.paso("codocentes y enlaces en CSV"):
        await s.menu(p.locator("main .util"),"Codocentes")
        await s.d.locator("input").first.check()
        await s.envia("Guardar","Guardado")
        await s.menu(p.locator("main .util"),"Enlaces directos en CSV")
        async with p.expect_download():
            await s.pulsa("Crear y descargar CSV")
    async with s.paso("lista de despliegues"):
        await s.ve("despliegues")
        await s.hay("Práctica de redes")

async def tareas(s):
    p=s.p
    async with s.paso("repartir una tarea"):
        await s.ve("tareas")
        await s.pulsa("Repartir archivos",n=0,exacto=False)
        await s.mira("diálogo de nueva tarea")
        await s.d.locator("[data-que=archivos]").set_input_files([dict(name="enunciado.txt",mimeType="text/plain",buffer=b"Hola"),dict(name="año.txt",mimeType="text/plain",buffer=b"x"*5000)])
        await s.d.locator("[data-k=ambito]").select_option(value="grupo:general/A")
        await s.envia("Repartir","Repartiendo",titulo="Práctica 3",detalle="Lee el enunciado",recoge=True)
        await s.hay("Lee el enunciado")
        await s.hay("Ana Gil")
    async with s.paso("cambiar una tarea"):
        await s.menu(p.locator("main .util"),"Cambiar instrucciones o plazo")
        await s.envia("Guardar",detalle="Lee bien el enunciado")
        await s.hay("Lee bien el enunciado")
    async with s.paso("lista de tareas"):
        await s.ve("tareas")
        await s.hay("Práctica 3")

async def avisos(s):
    async with s.paso("aviso para todos"):
        await s.ve("avisos")
        await s.pulsa("Nuevo aviso")
        await s.mira("diálogo de nuevo aviso")
        await s.d.get_by_label("Todo el mundo").check()
        await s.envia("Publicar",titulo="Mañana no hay clase",texto="Volvemos el lunes",tono="ojo",enlace="https://ejemplo.test/")
        await s.hay("Se ve ahora")
        await s.pulsa("Cambiar",s.fila("Mañana no hay clase"))
        await s.envia("Guardar",titulo="El viernes no hay clase")
        await s.hay("El viernes no hay clase")
    async with s.paso("aviso en la entrada"):
        await s.pulsa("Nuevo aviso")
        await s.envia("Publicar",donde="entrada",titulo="Bienvenida",texto="A la entrada")
        await s.hay("Página de entrada")
    async with s.paso("clave de registro"):
        await s.ve("claves")
        await s.pulsa("Nueva clave")
        await s.envia("Crear clave",grupo="A",rol="alumno",dias="7",maximo="2")
        s.guardado["registro"]=await s.d.locator(".clave-grande").inner_text()
        await s.cierra()
        await s.hay("0 de 2")

async def almacenaje(s):
    p=s.p
    async with s.paso("almacenamiento"):
        await s.ve("almacenamiento")
        await s.hay("Disco del servidor")
        for t in ("Personas","Grupos","Categorías","Plantillas","Escritorios"):
            await s.pulsa(t,p.locator("main .reparto"))
            await s.mira("almacenamiento por "+t.lower())
        await s.pulsa("Gestionar",s.fila("Escritorio de Ana"))
        await s.hay("Tamaño del disco",s.d)
        await s.cierra()
    async with s.paso("discos sueltos",ver=False):
        await s.pulsa("Buscar discos sueltos")
        await s.calma()
        await s.cierra()
    async with s.paso("copia de seguridad",ver=False):
        await s.ve("copias")
        await s.pulsa("Ajustes")
        await s.envia("Guardar","Ajustes guardados",activa=True,cada="dia",hora="03:30",conservar="3")
        await s.hay("cada día a las")
        await s.pulsa("Hacer una copia ahora")
        await expect(p.locator("main tbody tr")).to_have_count(1,timeout=30000)
        await expect(p.locator("main .trabajo")).to_have_count(0,timeout=30000)
    async with s.paso("comprobar y eliminar una copia",ver=False):
        await s.menu(p.locator("main tbody tr").first,"Comprobar que está bien")
        await expect(p.locator("main tbody tr").first).to_contain_text("Comprobada",timeout=30000)
        await expect(p.locator("main .trabajo")).to_have_count(0,timeout=30000)
        await s.menu(p.locator("main tbody tr").first,"Eliminar")
        await s.pulsa("Eliminar")
        await expect(p.locator("main tbody tr")).to_have_count(0,timeout=15000)
    async with s.paso("guardar las copias en otro equipo"):
        await s.pulsa("Guardarlas en otro equipo")
        await s.d.get_by_text("Un NAS o un equipo con Windows").click()
        await s.rellena(equipo="192.168.1.20",compartida="copias")
        await s.pulsa("Ver los pasos")
        await s.hay("Abre una terminal",s.d)

async def servidor(s):
    p=s.p
    async with s.paso("estado del servidor",ver=False):
        await s.ve("servidor")
        await s.hay("Comprobación diaria")
        await s.pulsa("Ver los datos en una tabla")
        await s.cierra()
    async with s.paso("comprobación diaria",ver=False):
        await s.pulsa("Cambiar",p.locator("main section",has_text="Comprobación diaria").last)
        await s.envia("Guardar","Guardado.",activa=True,hora="06:15",copia=False)
        await s.hay("Cada día a las 06:15")
    async with s.paso("límites generales",ver=False):
        await s.pulsa("Cambiar",s.fila("Para todos"))
        await s.envia("Guardar","Límites guardados",bajada="50")
        await expect(s.fila("Para todos")).to_contain_text("50 Mbit/s")
    async with s.paso("apagado automático"):
        await s.ve("apagado")
        await p.get_by_label("Sin uso, General").select_option("60")
        await s.dice("Guardado.")
    async with s.paso("ajustes de visores"):
        await s.ve("visores")
        await p.locator("[data-k=v-sonido]").uncheck()
        await s.dice("Guardado.")
        await p.locator("[data-k=v-cert]").select_option("0")
        await s.calma()

async def acceso(s):
    p=s.p
    async def caja(t):
        return p.locator("article.ajuste",has=p.get_by_role("heading",name=t,exact=True))
    async with s.paso("acceso: dirección y sesiones"):
        await s.ve("acceso")
        await s.pulsa("Cambiar dirección",await caja("Dirección y cifrado"))
        await s.envia("Guardar",direccion="https://pupitre.ejemplo.test")
        await s.hay("https://pupitre.ejemplo.test")
        await s.pulsa("Cambiar",await caja("Sesiones"))
        await s.envia("Guardar",horas="24",inactiva="60")
        await s.hay("Se cierran solas")
    async with s.paso("acceso: proveedor"):
        await s.pulsa("Añadir")
        await s.mira("formas de entrar")
        await s.d.get_by_text("Cuentas de Google").click()
        await s.calma()
        await s.mira("diálogo de Google")
        await s.envia("Guardar","Forma de entrar añadida",nombre="Google",cliente="cliente.ejemplo",secreto="un secreto",dominios="ejemplo.test")
        await s.hay("Google")
        await s.pulsa("Configurar",s.fila("Google"))
        await s.envia("Guardar","Cambios guardados",nombre="Google del centro")
        await s.menu(s.fila("Google del centro"),"Eliminar")
        await s.pulsa("Eliminar")
        await expect(s.fila("Google del centro")).to_have_count(0)
    async with s.paso("acceso: correo"):
        await s.pulsa("Configurar",await caja("Correo"),exacto=False) if await (await caja("Correo")).get_by_role("button",name="Configurar").count() else await (await caja("Correo")).get_by_role("button").first.click()
        await s.mira("diálogo de correo")
        await s.envia("Guardar",servidor="127.0.0.1",puerto="9",cifrado="tls",remitente="pupitre@ejemplo.test")
        await s.hay("Envía como pupitre@ejemplo.test")
    async with s.paso("acceso: mantenimiento"):
        await s.pulsa("Cambiar",await caja("Mantenimiento"))
        await s.envia("Guardar",**{"cat otra":True})
        await s.hay("Parcial")
        await s.pulsa("Cambiar",await caja("Mantenimiento"))
        await s.envia("Guardar",**{"cat otra":False})
        await expect(p.locator("main").get_by_text("Parcial",exact=True)).to_have_count(0)
    async with s.paso("acceso: mudanzas"):
        await s.pulsa("Ver",await caja("Paso de una cuenta a otra"))
        await s.hay("Nadie ha pasado nada",s.d)

async def claves_api(s):
    async with s.paso("clave de API"):
        await s.ve("api")
        await s.pulsa("Nueva clave")
        await s.mira("diálogo de clave de API")
        await s.envia("Crear clave",nombre="Encender el aula",permiso="lectura",dias="7",clave=CLAVE)
        k=await s.d.locator("code").first.inner_text()
        await s.pulsa("Ya la he guardado")
        r=await s.p.context.request.get(s.url+"/api/estado",headers={"Authorization":"Bearer "+k,"Cookie":""})
        assert r.status==200,r.status
        await s.hay("Encender el aula")
        await s.mira("API con una clave")
        await s.pulsa("Anular",s.fila("Encender el aula"))
        await s.pulsa("Anular")
        await expect(s.fila("Encender el aula")).to_have_count(0)

async def cuenta(s):
    p=s.p
    async def abre():
        await s.cierra()
        await p.get_by_title("Mi cuenta").click()
        await s.hay("Cambiar de cuenta",s.d)
    async with s.paso("mi cuenta"):
        await abre()
        await s.mira("diálogo de mi cuenta")
    async with s.paso("cambiar la contraseña propia",400,403):
        await abre()
        await s.pulsa("Cambiar contraseña")
        await s.rellena(actual="no es esta clave",nueva=CLAVE+" 2",otra=CLAVE+" 2")
        await s.pulsa("Cambiar")
        await expect(s.d.get_by_role("alert")).to_be_visible()
        await s.rellena(actual=CLAVE)
        await s.pulsa("Cambiar")
        await s.dice("Contraseña cambiada")
    async with s.paso("código de mudanza"):
        await abre()
        await s.pulsa("Llevar")
        await s.envia("Crear código",clave=CLAVE+" 2")
        s.guardado["mudanza"]=await s.d.locator("code").first.inner_text()
        await s.pulsa("Ya lo he copiado")

async def mudanza(s):
    p=s.p
    async with s.paso("traer lo de otra cuenta"):
        await s.cierra()
        await p.get_by_title("Mi cuenta").click()
        await s.pulsa("Traer")
        await s.envia("Seguir",codigo=s.guardado["mudanza"])
        await s.hay("pasará a ser tuyo",s.d)
        await s.mira("confirmar la mudanza")
        await s.pulsa("Traer")
        await s.dice("Hecho.")

async def alumnado(s):
    p=s.p
    async with s.paso("lo que ve el alumnado"):
        await s.ve("")
        await s.hay("Escritorio de Alumno")
        await s.hay("El viernes no hay clase")
        await s.pulsa("No volver a mostrar",n=0)
        await expect(p.locator("main").get_by_text("El viernes no hay clase")).to_have_count(0)
        await s.pulsa("Entendido",n=0)
    async with s.paso("el alumnado inicia y para"):
        f=s.ficha("Escritorio de Alumno")
        if await f.get_by_role("button",name="Iniciar",exact=True).count():
            await s.pulsa("Iniciar",f)
        await s.estado("Escritorio de Alumno","En marcha")
        await s.pulsa("Parar",f)
        await s.estado("Escritorio de Alumno","Parado")
    async with s.paso("tareas del alumnado"):
        await s.ve("tareas")
        await s.hay("Práctica 3")
    async with s.paso("bienvenida y ayuda"):
        await s.ve("ayuda")
        await p.locator("main input[type=search]").first.fill("contraseña")
        await s.calma(400)

async def registro(s):
    async with s.paso("crear la cuenta con una clave de registro"):
        p=await s.persona("registro")
        await p.goto(s.url)
        await s.hay("Bienvenida",p.locator("body"))
        await s.mira("entrada con aviso")
        await p.goto(s.url+"/#registro")
        await p.reload()
        await s.rellena(clave=s.guardado["registro"])
        await p.get_by_role("button",name="Seguir").click()
        await expect(p.locator("[name=usuario]")).to_be_visible()
        await s.mira("registro")
        await s.rellena(nombre="Nora Pi",usuario="nora.pi",nueva="otra clave muy larga",otra="otra clave muy larga")
        await p.get_by_role("button",name="Crear cuenta y entrar").click()
        await expect(p.get_by_role("heading",name="Escritorios",exact=True)).to_be_visible(timeout=15000)
    async with s.paso("primera entrada con contraseña temporal"):
        p=await s.persona("eva.paz")
        await p.goto(s.url)
        await s.rellena(usuario="eva.paz",clave=s.guardado["temporal"])
        await p.get_by_role("button",name="Entrar",exact=True).click()
        await expect(p.get_by_role("heading",name="Elige tu contraseña")).to_be_visible(timeout=15000)
        await s.rellena(actual=s.guardado["temporal"],nueva="otra clave muy larga",otra="otra clave muy larga")
        await p.get_by_role("button",name="Guardar y continuar").click()
        await expect(p.get_by_role("heading",name="Escritorios",exact=True)).to_be_visible(timeout=15000)
    async with s.paso("salir"):
        await p.get_by_role("button",name="Salir").click()
        await expect(p.get_by_role("heading",name="Entrar")).to_be_visible()

# Botones y opciones de menú de la vista, sin los que llevan a otra página o abren un archivo
MANDOS="""()=>{const v=(b)=>b.getClientRects().length||b.closest("details.menu"),t=(b)=>(b.getAttribute("aria-label")||b.innerText||b.textContent).trim().replace(/\\s+/g," "),r=[],n={};
for(const b of document.querySelectorAll("main.pag button")){if(!v(b)||b.disabled)continue;const k=t(b);n[k]=(n[k]||0)+1;if(n[k]<=2)r.push([k,n[k]-1])}return r}"""
PULSA="""([k,n])=>{const t=(b)=>(b.getAttribute("aria-label")||b.innerText||b.textContent).trim().replace(/\\s+/g," "),b=[...document.querySelectorAll("main.pag button")].filter((b)=>(b.getClientRects().length||b.closest("details.menu"))&&!b.disabled&&t(b)===k)[n];b?.click();return !!b}"""
FUERA=re.compile(r"^(Abrir\b.*|Mirar\b.*|Controlar\b.*|Ver su pantalla|Pantalla completa|Salir|En el navegador.*|Escritorio remoto.*|Continuar|Volver a mi cuenta)$")

async def pasear(s,rol):
    """Todas las vistas del menú, con sus pestañas, y todo lo que se abre desde ellas. Sin cambiar nada."""
    p=s.p=s.paginas[rol]
    s.donde=f"paseo de {rol}"
    await s.cierra()
    await p.goto(s.url)
    await expect(p.locator("nav a").first).to_be_attached()
    await s.calma()
    vistas=await p.evaluate("[...document.querySelectorAll('.lado nav a')].map((a)=>a.getAttribute('href').slice(1))")
    s.vistas[f"menú de {rol}"]=vistas
    s.paseo=True
    hechas=set()
    try:
        while vistas:
            v=vistas.pop(0)
            if v in hechas:
                continue
            hechas.add(v)
            async with s.paso(f"{rol}: #{v}",409):
                await s.ve(v)
                await s.calma(300)
                vistas+=await p.evaluate("[...document.querySelectorAll('main .pestanas a')].map((a)=>a.getAttribute('href').slice(1))")
                if v in ("servidor","copias"):       # cifras del equipo en ese instante
                    await s.mira("aparte")
                    del s.vistas["aparte"]
                    continue
            if v=="ayuda":
                continue
            for k,n in await p.evaluate(MANDOS):
                if FUERA.match(k):
                    continue
                async with s.paso(f"{rol}: #{v} «{k}» {n}",409,ver=False):
                    if not await p.evaluate(PULSA,[k,n]):
                        continue
                    await s.calma(60)
                    if await p.locator("dialog[open]").count():
                        await s.mira()
                    if not p.url.startswith(s.url+"/#") and p.url!=s.url+"/":
                        s.falta("navega",p.url)
                        await p.goto(s.url)
                    await s.ve(v)
    finally:
        s.paseo=False

async def recorrer(s,partes):
    for u in ROLES:
        await entra(s,u,u=="alumno")
    if "flujos" in partes:
        s.p=s.paginas["admin"]
        for f in (escritorios,papelera,plantillas,medios,personas,grupos,clase,aula,redes,reservas,horarios,despliegues,tareas,avisos,almacenaje,servidor,acceso,claves_api):
            await f(s)
        s.p=s.paginas["alumno"]
        await alumnado(s)
        s.p=s.paginas["gestor"]
        await cuenta(s)
        s.p=s.paginas["docente"]
        await mudanza(s)
        await registro(s)
    for r in partes:
        if r in ROLES:
            await pasear(s,r)

async def principal(medida,partes):
    png=io.BytesIO()
    Image.new("RGB",(640,360),(30,120,140)).save(png,"PNG")
    equipos.Modulo.__init__=con_medios(equipos.Modulo.__init__)
    async with portales(sembrar,Motor()) as (_,original,datos,_), rust(datos) as base, async_playwright() as pw:
        nav=await pw.chromium.launch(executable_path=NAVEGADOR or chromium())
        py,rs=Sitio("python",original,nav,medida),Sitio("rust",base,nav,medida)
        for s in (py,rs):
            s.guardado["png"]=png.getvalue()
        await asyncio.gather(recorrer(py,partes),recorrer(rs,partes))
        await nav.close()
    malas=0
    for x in rs.faltas+[x for x in py.faltas if x not in rs.faltas]:
        ajena=any("#"+v in x[0] or f"/api/{v}" in x[2] for v in AJENAS)
        igual=x in py.faltas and x in rs.faltas
        # Un paso que no se puede dar en ninguno de los dos no prueba nada: también es un fallo.
        cuenta_=not ajena and (x in rs.faltas and not igual or x[1]=="paso")
        malas+=cuenta_
        print("FALLO" if cuenta_ else "nota ","los dos" if igual else "Rust" if x in rs.faltas else "Python",*x,sep=" · ")
    for k in dict.fromkeys([*py.vistas,*rs.vistas]):
        a,b=py.vistas.get(k),rs.vistas.get(k)
        if a!=b:
            ajena=any("#"+v in k for v in AJENAS)
            malas+=not ajena
            print("nota " if ajena else "FALLO","se ve distinto",k,sep=" · ")
            for l in [l for l in difflib.unified_diff(a or ["(no está)"],b or ["(no está)"],"python","rust",n=0,lineterm="") if not l.startswith(("---","+++","@@"))][:14]:
                print("       ",l[:300])
    print(f"{medida}: {len(rs.vistas)} páginas y diálogos comparados, {malas} fallos")
    return malas

def chromium():
    """El que haya, aunque no sea el de esta versión de Playwright."""
    l=sorted((Path.home()/".cache/ms-playwright").glob("chromium_headless_shell-*/*/chrome-headless-shell"))
    if not l:
        raise SystemExit("Falta Chromium en ~/.cache/ms-playwright. Con NAVEGADOR=ruta se usa otro.")
    return l[-1]

if __name__=="__main__":
    medida,*partes=sys.argv[2:] or ["ordenador"]
    raise SystemExit(bool(asyncio.run(principal(medida,partes or ["flujos",*ROLES]))))
