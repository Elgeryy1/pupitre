import asyncio,sys,solo_base
v=asyncio.create_subprocess_exec
def f(*a,**k):
    if k.get("stderr"): k["stderr"]=None
    return v(*a,**k)
asyncio.create_subprocess_exec=f
import motor_pantalla
asyncio.run(motor_pantalla.principal())
