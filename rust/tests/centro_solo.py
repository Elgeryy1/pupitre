"""Nombre y logotipo del centro: permisos por rol, imágenes hostiles, lo que se ve sin entrar y Actividad. Solo existe en Rust."""
import asyncio
import base64
from contextlib import closing
import io
import json
import sqlite3
import warnings

import aiohttp
from PIL import Image
from solo_base import portales, rust, web

warnings.simplefilter("ignore")


def foto(w,h,formato,color=(200,30,30,128)):
    b=io.BytesIO()
    i=Image.new("RGBA",(w,h),color)
    (i.convert("RGB") if formato=="JPEG" else i).save(b,formato)
    return b.getvalue()


def b64(d):
    return base64.b64encode(d).decode()


async def todo(cliente):
    async with portales() as (_,_,datos,sesiones):
        async with rust(datos) as base:
            async def pedir(rol=None,metodo="GET",ruta="centro",cuerpo=None,origen=None):
                h={"Origin":origen or base}
                if rol:
                    h["Cookie"]="vdi_sesion="+sesiones[rol]
                async with cliente.request(metodo,base+"/api/"+ruta,headers=h,json=cuerpo) as r:
                    return r.status,r.headers,await r.read()

            async def ver():
                estado,cab,d=await pedir()
                assert estado==200 and "Set-Cookie" not in cab,(estado,cab)
                d=json.loads(d)
                assert set(d)=={"nombre","logo"},d
                return d

            async def poner(cuerpo,esperado=200,rol="admin",**k):
                estado,_,d=await pedir(rol,"POST",cuerpo=cuerpo,**k)
                assert estado==esperado,(cuerpo.get("nombre"),estado,d[:200])

            assert await ver()=={"nombre":"","logo":None}
            assert (await pedir(ruta="centro/logo"))[0]==404
            nuevo={"nombre":"Instituto «Ñ»","logo":b64(foto(1600,400,"PNG"))}
            for rol,codigo in ((None,401),("alumno",403),("docente",403),("gestor",403)):
                await poner(nuevo,codigo,rol)
            await poner(nuevo,403,origen="http://otra.invalid")
            assert await ver()=={"nombre":"","logo":None}

            await poner(nuevo)
            d=await ver()
            assert d["nombre"]=="Instituto «Ñ»" and d["logo"]>0,d
            for rol in (None,"alumno","admin"):
                for metodo in ("GET","HEAD"):
                    estado,cab,png=await pedir(rol,metodo,"centro/logo")
                    assert estado==200 and cab["Content-Type"]=="image/png" and cab["X-Content-Type-Options"]=="nosniff",cab
                    assert "default-src 'none'" in cab["Content-Security-Policy"] and "Set-Cookie" not in cab,cab
            png=(await pedir(ruta="centro/logo"))[2]
            i=Image.open(io.BytesIO(png))
            assert i.format=="PNG" and i.size==(480,120) and i.mode=="RGBA" and i.getpixel((5,5))[3]==128,(i.size,i.mode)

            for formato,w,h,sale in (("JPEG",300,900,(53,160)),("WEBP",90,90,(90,90)),("PNG",2000,2000,(160,160))):
                version=(await ver())["logo"]
                await poner({"nombre":"Centro","logo":b64(foto(w,h,formato))})
                assert (await ver())["logo"]>version
                png=(await pedir(ruta="centro/logo"))[2]
                assert Image.open(io.BytesIO(png)).size==sale,(formato,Image.open(io.BytesIO(png)).size)
            # Lo que venga detrás de la imagen no se guarda
            await poner({"nombre":"Centro","logo":b64(foto(90,90,"PNG")+b"<script>alert(1)</script>")})
            png=(await pedir(ruta="centro/logo"))[2]
            assert b"script" not in png

            antes=(await ver(),png)
            entera=foto(90,90,"PNG")
            malas=[b64(x) for x in (b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>',b"<!doctype html><script>1</script>",
                foto(9,9,"GIF",(1,2,3,255)),foto(9,9,"BMP"),entera[:len(entera)//2],foto(300,300,"JPEG")[:200],foto(300,300,"WEBP")[:40],
                foto(2001,10,"PNG"),foto(10,2001,"PNG"),entera+bytes(150*1024),b"\x89PNG\r\n\x1a\n",b"")]
            for mala in [*malas,"no es base64 %%",7,True,[],{}]:
                await poner({"nombre":"Otro","logo":mala},400)
            for nombre in ("x"*61,"a\u202eb","a\x00b","   ",7,None):
                await poner({"nombre":nombre},400)
            await poner({},400)
            await poner({"nombre":""},400)               # con logotipo tiene que haber nombre
            await poner({"nombre":"","logo":b64(entera)},400)
            assert (await ver(),(await pedir(ruta="centro/logo"))[2])==antes
            estado,_,_=await pedir("admin","POST",cuerpo={"nombre":"a","logo":"A"*300000})
            assert estado==413,estado

            await poner({"nombre":"  Solo   cambia el nombre "})
            assert await ver()=={"nombre":"Solo cambia el nombre","logo":antes[0]["logo"]}
            await poner({"nombre":"Sin logotipo","logo":None})
            assert await ver()=={"nombre":"Sin logotipo","logo":None}
            assert (await pedir(ruta="centro/logo"))[0]==404
            await poner({"nombre":"","logo":None})
            assert await ver()=={"nombre":"","logo":None}
        with closing(sqlite3.connect(datos/"portal.db")) as db:
            assert not db.execute("SELECT 1 FROM ajustes WHERE clave='centro'").fetchone()
            hechos=db.execute("SELECT quien,que FROM registro WHERE que LIKE '%centro%' ORDER BY rowid").fetchall()
            assert all(q=="admin" for q,_ in hechos) and hechos[0][1]=="Pone el nombre del centro, con logotipo: Instituto «Ñ»",hechos
            assert hechos[-1][1]=="Quita el nombre y el logotipo del centro" and len(hechos)==8,hechos


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await todo(cliente)
    print("centro: bien")


asyncio.run(main())
