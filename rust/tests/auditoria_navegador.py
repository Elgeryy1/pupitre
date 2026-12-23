"""La web de verdad en Chromium, sobre el portal en Rust y sobre el de Python con los mismos datos y el motor simulado.
Recorre las vistas y pulsa sus botones y menús. Compara textos, peticiones y errores de JavaScript. No la lanza Cargo: necesita Playwright.

Desde rust/:  python -B tests/auditoria_navegador.py target/debug/pupitre <modo> <rol> <ancho> <salida.json> [vistas separadas por comas]
  mirar    abre cada botón y cada menú y cancela
  hacer    además rellena y envía lo que se abre, con una base nueva en cada vista
  consola  abre un escritorio y comprueba pantalla, teclado, controles y sonido
El modo consola necesita web/novnc, que deja instalar.sh. FOTOS=<carpeta> guarda una captura de cada vista. NAVEGADOR=<ruta> elige el Chromium."""
import asyncio
from contextlib import asynccontextmanager
import io
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import time

from estado_partes import sembrar
import pantalla_solo
from solo_base import portales, rust
from PIL import Image
from playwright.async_api import async_playwright
from vdi.almacen import cifrar

CLAVE="Clave larga de pruebas 1"
ROLES=("admin","gestor","docente","alumno")
# Lo que saldría a internet: controladores de Windows y proveedores de identidad.
NO=re.compile(r"^(Descargarlos|Probar.*|Salir|Entrar con .*)$")
FIJA=time.time()

def foto():
    b=io.BytesIO()
    Image.new("RGB",(320,200),(40,90,160)).save(b,"JPEG")
    return b.getvalue()

class Motor(pantalla_solo.Motor):
    imagen,arranques=foto(),{}
    def miniatura(self,u,ancho=560): return self.imagen if u in self.vivos else None
    def reiniciar(self,u): self.arranques[u]=time.monotonic()
    reset=reiniciar
    def listo(self,u): return super().listo(u) and time.monotonic()-self.arranques.get(u,0)>1.5

class Pantalla:
    """Servidor VNC mínimo para noVNC: pinta un color y apunta lo que recibe."""
    def __init__(self): self.recibido=[]
    async def atender(self,lee,escribe):
        try:
            escribe.write(b"RFB 003.008\n"); await lee.readexactly(12)
            escribe.write(b"\x01\x01"); await lee.readexactly(1)
            escribe.write(bytes(4)); await lee.readexactly(1)
            escribe.write(struct.pack(">HH",320,200)+struct.pack(">BBBBHHHBBBxxx",32,24,0,1,255,255,255,16,8,0)+struct.pack(">I",4)+b"QEMU")
            while t:=await lee.readexactly(1):
                t=t[0]
                if t==0: await lee.readexactly(19)
                elif t==2: await lee.readexactly(4*struct.unpack(">xH",await lee.readexactly(3))[0])
                elif t==3:
                    if not (await lee.readexactly(9))[0]:
                        escribe.write(struct.pack(">BxH4Hi",0,1,0,0,320,200,0)+bytes((160,90,40,0))*64000)
                elif t==4: self.recibido.append(("tecla",*struct.unpack(">BxxI",await lee.readexactly(7))))
                elif t==5: self.recibido.append(("raton",*struct.unpack(">BHH",await lee.readexactly(5))))
                elif t==6: await lee.readexactly(abs(struct.unpack(">xxxi",await lee.readexactly(7))[0]))
                elif t==150: await lee.readexactly(9)
                elif t==250: await lee.readexactly(3)
                elif t==251: await lee.readexactly(16*(await lee.readexactly(7))[5])
                elif t==255:
                    if (await lee.readexactly(1))[0]==0: await lee.readexactly(10)
                    elif struct.unpack(">H",await lee.readexactly(2))[0]==2: await lee.readexactly(6)
                else: raise AssertionError(t)
        except (asyncio.IncompleteReadError,ConnectionError): pass
        finally: escribe.close()

def preparar(motor):
    def f(a):
        sembrar(a)
        a.crear_persona("vecino","Vecino","","docente",categoria="otra",cifrada="externa$$")
        a.db.execute("PRAGMA foreign_keys=1")
        h=cifrar(CLAVE)
        for r in ROLES: a.hacer("UPDATE personas SET clave=?,cambiar=0 WHERE usuario=?",h,r)
        t=FIJA
        for i,nombre,tipo in ((1,"Clase de mañana","portal"),(2,"Antes de entrar","entrada")):
            a.hacer("INSERT INTO avisos(id,donde,titulo,creado) VALUES(?,?,?,0)",i,tipo,nombre)
            a.hacer("INSERT INTO compartido VALUES('aviso',?,'todos','')",str(i))
        a.hacer("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,apagar,creado) VALUES('Tarde',3,'grupo','general/A','0','15:00','17:00',0)")
        a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s','lic','Taller',3,'general','grupo','general/A',1,?,?,10,0)",t+90000,t+97200)
        for i,dueno,estado in (("imagen",3,"listo"),("fallida",3,"error")):
            a.hacer("INSERT INTO medios(id,nombre,tipo,volumen,tam,recibido,estado,origen,archivo,dueno,creado,tocado) VALUES(?,?,'iso',?,2048,2048,?,'','fichero.iso',?,1,?)",i,i.title(),"vdi-medio-"+i,estado,dueno,t)
        a.hacer("INSERT OR IGNORE INTO compartido VALUES('medio','imagen','todos',''),('plantilla','base','todos','')")
        a.hacer("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,disco) VALUES('punto','m','Antes del examen','vdi-punto',1,'manual',20)")
        a.hacer("INSERT OR IGNORE INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('escritorio','p','P',4,3,'Docente',?,4000000000)",t)
        a.hacer("INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado) VALUES('pedida','Servidor web',3,'grupo','general/A','A','general',1)")
        discos=[tuple(f)[0] for q in ("SELECT volumen FROM escritorios","SELECT volumen FROM plantillas","SELECT volumen FROM medios","SELECT volumen FROM puntos") for f in a.db.execute(q)]
        for d in discos:
            if d and d not in motor.discos: motor.nuevo(d)
        motor.vivos|={x["uuid"] for x in a.todos("SELECT uuid FROM escritorios WHERE estado='listo'")}
    return f

@asynccontextmanager
async def dos():
    motor=Motor()
    with tempfile.TemporaryDirectory() as t:
        motor.carpeta=Path(t)
        async with portales(preparar(motor),motor) as (a,original,datos,_):
            servidores,vistas=[],{}
            (datos/"pantallas").mkdir()
            for lado,c in (("py",motor.carpeta),("rs",datos/"pantallas")):
                for i in ("m","e","o"):
                    vistas[lado,i]=v=Pantalla()
                    servidores.append(await asyncio.start_unix_server(v.atender,c/i))
            try:
                async with rust(datos) as base: yield {"py":original,"rs":base},vistas,a
            finally:
                for s in servidores: s.close()

CAMBIOS=((r"127\.0\.0\.1:\d+","SERVIDOR"),(r"\b[0-9a-f]{12,}\b","ID"),(r"\b[A-Za-z0-9_-]{32,}\b","FICHA"),(r"\d{1,2}:\d\d(:\d\d)?","HORA"),(r"(hace|dentro de|en) \d+ \w+","RATO"))
def llano(s):
    for a,b in CAMBIOS: s=re.sub(a,b,s)
    return "\n".join(l for l in (re.sub(r"[ \t\xa0]+"," ",x).strip() for x in s.splitlines()) if l)

RELLENAR="""([d,clave]) => { let n=0; for (const x of d.querySelectorAll('input,textarea,select')) {
  if (x.disabled || x.readOnly || x.offsetParent===null && x.type!=='checkbox') continue;
  const t=x.type, pon=(v)=>{ x.value=v; x.dispatchEvent(new Event('input',{bubbles:true})); x.dispatchEvent(new Event('change',{bubbles:true})); n++; };
  if (t==='file' || t==='hidden' || t==='radio' || t==='search') continue;
  if (t==='checkbox') { if (x.required && !x.checked) { x.click(); n++; } continue; }
  if (x.tagName==='SELECT') { if (!x.value && x.options.length>1) pon([...x.options].find(o=>o.value && !o.disabled)?.value||''); continue; }
  if (x.value && t!=='password') continue;
  const f=new Date(Date.now()+864e5), dia=f.toISOString().slice(0,10);
  if (t==='password') pon(x.name==='actual' ? clave : 'Otra clave larga 22');
  else if (t==='email' || x.name==='correo') pon('prueba@ejemplo.invalid');
  else if (t==='number') pon(String(Math.max(+x.min||1,1)));
  else if (t==='url' || /url|origen|direccion/.test(x.name)) pon('https://ejemplo.invalid/prueba.iso');
  else if (t==='date') pon(dia); else if (t==='time') pon('10:00'); else if (t==='datetime-local') pon(dia+'T10:00');
  else if (x.name==='usuario') pon('nuevo.a');
  else if (x.tagName==='TEXTAREA') pon('Ana Prueba\\nBea Prueba');
  else pon('Prueba '+(x.name||'texto')); }
  const c=[...d.querySelectorAll('.comparte input[type=checkbox]')]; if (c.length && !c.some(x=>x.checked)) { c[0].click(); n++; }
  return n; }"""

class Lado:
    def __init__(self,nombre,base,ancho): self.nombre,self.base,self.ancho,self.pasos,self.mal,self.pets,self.previas=nombre,base,ancho,{},[],[],set()

    async def abre(self,nav,rol):
        alto,movil=(844,True) if self.ancho<700 else (900,False)
        self.ctx=await nav.new_context(viewport={"width":self.ancho,"height":alto},locale="es-ES",timezone_id="Europe/Madrid",has_touch=movil,is_mobile=movil,color_scheme="light",accept_downloads=True)
        self.p=await self.ctx.new_page()
        self.p.set_default_timeout(4000)
        def consola(m):
            if m.type in ("error","warning"): self.mal.append(llano(f"{m.type}: {m.text} [{(m.location or {}).get('url','')}]".replace(self.base,"")))
        self.p.on("console",consola)
        self.p.on("pageerror",lambda e: self.mal.append("excepción: "+llano(str(e))))
        self.p.on("response",lambda r: self.apunta(r.request.method,r.url,r.status))
        self.p.on("requestfailed",lambda r: self.apunta(r.method,r.url,r.failure))
        self.p.on("download",lambda d: self.pets.append("descarga "+llano(d.suggested_filename)))
        self.p.on("dialog",lambda d: asyncio.ensure_future(d.dismiss()))
        self.ctx.on("page",lambda p: self.nueva(p))
        self.rol=rol
        await self.entra()

    async def entra(self):
        await self.ctx.clear_cookies()
        await self.p.goto(self.base+"/")
        await self.p.evaluate("localStorage.clear()")
        await self.p.goto(self.base+"/?otra")
        await self.p.get_by_label("Usuario").fill(self.rol)
        await self.p.get_by_label("Contraseña",exact=True).fill(CLAVE)
        await self.p.get_by_role("button",name="Entrar",exact=True).click()
        await self.p.wait_for_selector(".marco",timeout=15000)
        await self.quieto()

    def nueva(self,p):
        if p!=self.p:
            self.pets.append("ventana "+llano(p.url))
            asyncio.ensure_future(p.close())

    def apunta(self,metodo,url,estado):
        if not url.startswith(self.base): return self.pets.append(f"FUERA {metodo} {url[:80]} {estado}") if url.startswith("http") else None
        x=llano(url.removeprefix(self.base))
        # Lo periódico depende de cuándo toque. Solo consta si falla.
        periodico=re.search(r"^/api/(estado|yo|manual/pendiente|examenes/hora)$|miniatura|^/web/|^/$|^/novnc",x)
        malo=not isinstance(estado,int) or estado>=400
        if periodico and not malo: return
        if "ERR_ABORTED" in str(estado): return
        self.pets.append(f"{metodo} {x} {estado}")

    async def quieto(self,ms=260):
        try: await self.p.wait_for_load_state("networkidle",timeout=2500)
        except Exception: pass
        await self.p.wait_for_timeout(ms)

    async def cierra(self):
        """Fuera diálogos y avisos, sin preguntas."""
        await self.p.evaluate("""() => { for (const d of [...document.querySelectorAll('dialog')].reverse()) { delete d.dataset.fijo; d.close(); }
          document.querySelectorAll('#avisos > *').forEach(x=>x.remove()); document.querySelectorAll('details.menu[open]').forEach(d=>{d.open=false;}); }""")

    async def ve(self):
        return await self.p.evaluate("""() => { const d=[...document.querySelectorAll('dialog[open]')].at(-1), a=[...document.querySelectorAll('#avisos > *')].map(x=>x.innerText);
          const campos=d ? [...d.querySelectorAll('input,select,textarea')].map(x=>`${x.name||x.id}:${x.type}:${x.type==='checkbox'?x.checked:(x.type==='password'?'':x.value)}`) : [];
          return {ruta:location.pathname+location.hash, dialogo:d?d.innerText:'', campos, avisos:a}; }""")

    async def paso(self,clave):
        v=await self.ve()
        self.pasos[clave]={"ruta":llano(v["ruta"]),"dialogo":llano(v["dialogo"]),"campos":[llano(c) for c in v["campos"]],"avisos":[llano(x) for x in v["avisos"]],"peticiones":sorted(set(self.pets)),"js":sorted(set(self.mal))}
        self.pets.clear(); self.mal.clear()
        return v

    async def ir(self,v):
        if (await self.p.evaluate("location.pathname"))!="/":
            await self.p.goto(self.base+"/#"+v)
            await self.p.wait_for_selector(".marco",timeout=8000)
        await self.cierra()
        await self.p.evaluate("v => { if (location.hash.slice(1)===v) dispatchEvent(new HashChangeEvent('hashchange')); else location.hash=v; }",v)
        await self.quieto()

    async def vista(self,v,fotos):
        self.pets.clear(); self.mal.clear()
        await self.ir(v)
        await self.quieto(500)
        await self.paso(f"{v}|vista")
        x=await self.p.evaluate("() => ({t:document.querySelector('main').innerText,ancho:document.documentElement.scrollWidth-innerWidth,titulo:document.title,rotas:[...document.querySelectorAll('main img')].filter(i=>i.complete&&!i.naturalWidth).map(i=>i.src)})")
        self.pasos[f"{v}|vista"].update(texto=llano(x["t"]),desborda=x["ancho"]>1,titulo=x["titulo"],rotas=[llano(r) for r in x["rotas"]])
        if fotos: await self.p.screenshot(path=f"{fotos}/{self.nombre}-{self.ancho}-{v or 'escritorios'}.png",full_page=True)

    LISTA="""() => { const l=[], n={}; for (const x of document.querySelectorAll('main button, main summary, main a[href]')) {
        const m=x.closest('details.menu'); if (x.disabled || (!m && x.offsetParent===null) || (x.tagName==='A' && x.getAttribute('href').startsWith('#'))) continue;
        const t=(x.innerText||x.textContent||'').trim().replace(/\\s+/g,' ') || x.getAttribute('aria-label') || x.title || '?';
        const enMenu=!!m && x.tagName!=='SUMMARY'; if (x.tagName==='SUMMARY' && m) continue;
        const k=(enMenu?'menú · ':'')+t.replace(/\\d+/g,'N'); n[k]=(n[k]||0)+1; if (n[k]>1) continue; x.dataset.audita=k; l.push(k); } return l; }"""

    async def pulsa(self,k):
        """El primero con ese nombre. En un menú, abriéndolo como lo haría una persona."""
        x=self.p.locator(f"[data-audita={json.dumps(k,ensure_ascii=False)}]").first
        for _ in range(4):
            await self.p.evaluate(self.LISTA)
            if await x.count(): break
            await self.p.wait_for_timeout(500)
        else: return False
        if k.startswith("menú · "):
            await x.evaluate("x => { const s=x.closest('details.menu').querySelector('summary'); s.dataset.abre='1'; }")
            await self.p.locator("summary[data-abre='1']").first.click()
        await x.click()
        return True

    async def recorre(self,v,hacer,fotos):
        await self.vista(v,fotos)
        for k in await self.p.evaluate(self.LISTA):
            if NO.match(k.removeprefix("menú · ")): continue
            clave=f"{v}|{k}"
            try:
                await self.ir(v)
                self.pets.clear(); self.mal.clear()
                if not await self.pulsa(k): self.pasos[clave]={"no_esta":True}; continue
                await self.quieto()
                x=await self.paso(clave)
                if x["dialogo"]:
                    if hacer: await self.envia(clave)
                    else: await self.dentro(clave)
            except Exception as e:
                self.pasos[clave]={"fallo":llano(str(e).splitlines()[0])[:200]}
            quien=await self.p.evaluate("location.pathname!=='/' ? null : document.querySelector('.cuenta-yo strong')?.innerText || ''")
            if quien is not None and quien!=self.rol.title():     # ha cerrado la sesión o ha entrado como otra persona
                self.pasos[clave+"|sesión"]={"quien":quien}
                try: await self.entra()
                except Exception as e: self.pasos[clave+"|sesión"]["fallo"]=llano(str(e).splitlines()[0]); return

    async def dentro(self,clave):
        """Segundo nivel: pestañas y botones de un diálogo que solo enseñan."""
        n=await self.p.evaluate("() => { const d=[...document.querySelectorAll('dialog[open]')].at(-1); return [...d.querySelectorAll('[role=tab], .pestanas button')].map((x,i)=>{x.dataset.tab=i;return x.textContent.trim();}); }")
        for i,t in enumerate(n):
            await self.p.locator(f"dialog [data-tab='{i}']").first.click()
            await self.quieto(120)
            await self.paso(f"{clave}|{t}")

    async def envia(self,clave):
        d=self.p.locator("dialog[open]").last
        await d.evaluate("(d,c) => ("+RELLENAR+")([d,c])",CLAVE)
        b=d.locator("form button[type=submit]:visible, .pie button.fuerte:visible, .pie button:not(.suave):visible, .pie button.peligro:visible").last
        if not await b.count() or not await b.is_enabled(): return
        t=(await b.inner_text()).strip()
        if NO.match(t) or t in ("Cerrar","Entendido"): return
        await b.click()
        await self.quieto(500)
        error=await self.p.evaluate("() => [...document.querySelectorAll('dialog [role=alert]:not([hidden])')].map(x=>x.innerText)")
        await self.paso(f"{clave}|envía «{t}»")
        self.pasos[f"{clave}|envía «{t}»"]["error"]=error

def compara(a,b):
    """Lo que cambia entre los dos, y lo que está mal en cualquiera."""
    salida=[]
    for k in list(dict.fromkeys([*a,*b])):
        x,y=a.get(k),b.get(k)
        if x is None or y is None:
            salida.append({"paso":k,"solo":"py" if y is None else "rs"}); continue
        d={}
        for c in dict.fromkeys([*x,*y]):
            u,w=x.get(c),y.get(c)
            if u!=w:
                if isinstance(u,str) and isinstance(w,str): u,w=u.splitlines(),w.splitlines()
                if isinstance(u,list) and isinstance(w,list): d[c]={"py":[i for i in u if i not in w][:12],"rs":[i for i in w if i not in u][:12]}
                else: d[c]={"py":u,"rs":w}
        if d: salida.append({"paso":k,**d})
    return salida

async def consola(nav,rol,ancho,todo):
    async with dos() as (urls,pantallas,_):
        i={"alumno":"e","docente":"m"}.get(rol,"m")
        async def uno(n,u):
            l=Lado(n,u,ancho); await l.abre(nav,rol); l.pets.clear(); l.mal.clear()
            await l.p.goto(f"{u}/consola?id={i}")
            await l.p.wait_for_timeout(2500)
            async def mira(k):
                v=await l.p.evaluate("""() => ({estado:document.getElementById('estado')?.textContent,titulo:document.title,texto:document.body.innerText,
                   lienzo:[...document.querySelectorAll('#pantalla canvas')].map(c=>{const p=c.getContext('2d').getImageData(5,5,1,1).data;return `${c.width}x${c.height} ${[...p]}`;})})""")
                await l.paso(k); l.pasos[k].update({c:(llano(x) if isinstance(x,str) else x) for c,x in v.items()})
            await mira("consola|abre")
            if await l.p.locator("#pantalla canvas").count():
                await l.p.locator("#pantalla canvas").first.click(); await l.p.keyboard.type("hola"); await l.p.wait_for_timeout(400)
            l.pasos["consola|recibe"]={"teclas":[list(t) for t in pantallas[n,i].recibido if t[0]=="tecla"],"raton":any(t[0]=="raton" for t in pantallas[n,i].recibido)}
            botones=await l.p.evaluate("() => [...document.querySelectorAll('header button')].filter(b=>b.offsetParent&&!b.disabled).map((b,n)=>b.id||=`extra-${n}`)")
            l.pasos["consola|botones"]={"botones":botones}
            for b in botones:
                if b in ("salir","volver"): continue
                try:
                    await l.p.locator("#"+b).click(); await l.p.wait_for_timeout(500); await mira("consola|"+b)
                    await l.cierra()
                    if b in ("portapapeles","opciones"): await l.p.locator("#"+b).click()
                except Exception as e: l.pasos["consola|"+b]={"fallo":llano(str(e).splitlines()[0])[:200]}
            for ruta in ("/consola?id=b","/consola?id=nada","/ver?id="+i,"/rdp?id="+i,"/enlace#"+"a"*43):
                l.pets.clear(); l.mal.clear()
                await l.p.goto("about:blank"); await l.p.goto(u+ruta); await l.p.wait_for_timeout(1200); await mira("consola|"+ruta)
            todo[n]=l.pasos; await l.ctx.close()
        await asyncio.gather(*(uno(n,u) for n,u in urls.items()))

async def principal():
    _,_,modo,rol,ancho,salida,*resto=sys.argv
    ancho,todo,fotos=int(ancho),{"py":{},"rs":{}},os.environ.get("FOTOS")
    if fotos: Path(fotos).mkdir(parents=True,exist_ok=True)
    async with async_playwright() as pw:
        nav=await pw.chromium.launch(executable_path=os.environ.get("NAVEGADOR"))
        try:
            if modo=="consola": await consola(nav,rol,ancho,todo)
            else:
                lista=resto[0].split(",") if resto else None
                async def lote(vistas):
                    async with dos() as (urls,_,_):
                        async def uno(n,u):
                            l=Lado(n,u,ancho); await l.abre(nav,rol)
                            await l.paso("entrar"); menu=await l.p.locator("nav a").evaluate_all("l => l.map(a => [a.getAttribute('href').slice(1),a.textContent])")
                            l.pasos["menú"]={"secciones":[" ".join(m) for m in menu]}
                            for v in (vistas if vistas is not None else [m[0] for m in menu]): await l.recorre(v,modo=="hacer",fotos)
                            if vistas is None or "cuenta" in vistas:
                                l.pets.clear(); await l.ir(""); await l.p.locator(".cuenta-yo").click(); await l.quieto(); await l.paso("cuenta|abre")
                            todo[n].update(l.pasos); await l.ctx.close()
                            return [m[0] for m in menu]
                        r=await asyncio.gather(*(uno(n,u) for n,u in urls.items()))
                        return r[0]
                if modo=="hacer":
                    for v in lista or await lote([]): await lote([v])
                else: await lote(lista)
        finally: await nav.close()
    dif=compara(todo["py"],todo["rs"])
    Path(salida).write_text(json.dumps({"dif":dif,**todo},ensure_ascii=False,indent=1))
    js={n:sorted({e for p in x.values() for e in p.get("js",[])}) for n,x in todo.items()}
    malas={n:sorted({e for p in x.values() for e in p.get("peticiones",[]) if not re.search(r" (2|3)\d\d$|^(descarga|ventana)",e)}) for n,x in todo.items()}
    print(modo,rol,ancho,"pasos",{n:len(x) for n,x in todo.items()},"distintos",len(dif),"fallos",{n:sum("fallo" in p for p in x.values()) for n,x in todo.items()})
    print("solo en Rust, consola:",*[e for e in js["rs"] if e not in js["py"]],sep="\n  ")
    print("solo en Rust, peticiones:",*[e for e in malas["rs"] if e not in malas["py"]],sep="\n  ")

if __name__=="__main__":
    asyncio.run(principal())
