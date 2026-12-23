"""Situaciones que rompen un portal de escritorios: copias sin sitio, órdenes cruzadas, trabajos cortados y restos de un intento anterior.
Con motor simulado. Uso: python -m unittest pruebas.test_base_motor"""
import asyncio, datetime, time, uuid
from unittest import mock
from vdi import almacen, servicio, web
from vdi.motor import mac
from vdi.partes import equipos
from pruebas.test_almacenaje import Caso
from pruebas.test_equipos import Equipos

G = 2**30


def solo_lo_suyo(clase):
    """Las pruebas heredadas ya corren en su archivo."""
    for n in dir(clase):
        if n.startswith("test_") and n not in vars(clase): setattr(clase, n, None)
    return clase


@solo_lo_suyo
class Sitio(Caso):
    """Llenar el disco del servidor congela a la vez todas las máquinas: antes de copiar hay que saber cuánto va a ocupar la copia."""
    def pesa(self, **gib):
        """Hace que esos discos ocupen lo que se diga."""
        de = self.m.volumen
        mock.patch.object(self.m, "volumen", lambda n: {**de(n), **({"ocupado": gib[n] * G} if n in gib else {})}).start()

    async def en_marcha(self):
        i, e = await self.escritorio(); await self.va(self.admin, "POST", f"escritorios/{i}/encender")
        return i, await self.hasta(i, "listo")

    async def test_plantilla_que_no_cabe(self):
        i, e = await self.en_marcha()
        self.pesa(**{e["volumen"]: 2, web.BASE: 3}); self.m.libre = 15 * G         # sin comprimir, la plantilla son 2 + 3 × 4
        d = await self.va(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Grande", detalle=""), 409)
        self.assertIn("sitio", d["error"]); self.assertEqual(self.p.a.escritorio(i)["estado"], "listo")
        self.assertIn(e["uuid"], self.m.vivos); self.assertEqual(self.p.a.todos("SELECT 1 FROM plantillas WHERE nombre='Grande'"), [])
        self.m.libre = 20 * G
        await self.va(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Grande", detalle=""), 202); await self.hasta(i, "apagado"); self.coherente()

    async def test_el_sitio_se_acaba_mientras_espera_turno(self):
        i, e = await self.en_marcha(); self.pesa(**{e["volumen"]: 2, web.BASE: 3}); self.m.libre = 100 * G
        for _ in range(3): await self.p.s.turno_discos.acquire()
        await self.va(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Tarde", detalle=""), 202); await asyncio.sleep(.05)
        self.m.libre = 15 * G
        for _ in range(3): self.p.s.turno_discos.release()
        await self.quieto(); x = await self.hasta(i, "listo")                       # ni se para ni se pierde: sigue en marcha y se dice por qué
        self.assertIn("sitio", x["aviso"]); self.assertEqual(self.p.a.todos("SELECT 1 FROM plantillas WHERE nombre='Tarde'"), []); self.coherente()

    async def test_varias_copias_a_la_vez_no_cuentan_el_mismo_sitio(self):
        es = [await self.usado() for _ in range(3)]
        self.pesa(**{e["volumen"]: 4 for _, e in es}); self.m.libre = 10 * G; self.m.lento = .2      # caben 5 GiB más el margen: uno de 4, no tres
        r = await asyncio.gather(*(self.ped(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="P")) for i, _ in es)); await self.quieto()
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM puntos")["n"], 1)
        dicho = [d["error"] if s == 409 else self.p.a.escritorio(i)["aviso"] for (s, d), (i, _) in zip(r, es)]      # al pedirlo o al llegarle el turno, pero se dice
        self.assertEqual(sorted("sitio" in x for x in dicho), [False, True, True]); self.coherente()


@solo_lo_suyo
class Ordenes(Caso):
    async def test_iniciar_mientras_se_para(self):
        """Quien para y se arrepiente no debe acabar con un error: se le dice que espere."""
        i, e = await self.usado(); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        with mock.patch.object(self.m, "apagar", lambda u: None):                   # el sistema se está cerrando
            await self.va(self.admin, "POST", f"escritorios/{i}/apagar"); await self.quieto()
            await self.va(self.admin, "POST", f"escritorios/{i}/encender", espera=409); await self.quieto()
        self.m.vivos.discard(e["uuid"]); x = await self.hasta(i, "apagado"); self.assertEqual(x["aviso"], "")
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")

    async def test_el_motivo_no_se_pierde_si_la_maquina_sigue_en_marcha(self):
        """Un punto que no se ha podido guardar porque el sistema no se apagaba: la máquina sigue, y el aviso también."""
        i, e = await self.usado(); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        with mock.patch.object(self.p.s, "parar", mock.AsyncMock(return_value=False)):
            await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="P", parar=True), 202); await self.quieto()
        x = await self.hasta(i, "listo"); await self.p.s.conciliar()
        self.assertIn("a tiempo", self.p.a.escritorio(i)["aviso"]); self.assertIn(e["uuid"], self.m.vivos)
        await self.va(self.admin, "POST", f"escritorios/{i}/apagar"); self.assertEqual((await self.hasta(i, "apagado"))["aviso"], "")

    async def test_reinicio_sin_respuesta_se_dice(self):
        i, _ = await self.usado(); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); duerme = asyncio.sleep
        with mock.patch.object(servicio.asyncio, "sleep", lambda s: duerme(min(s, .001))):
            self.p.s.reiniciar(i); await self.quieto()
        self.assertIn("reinicio", (await self.hasta(i, "listo"))["aviso"])

    async def test_uno_atascado_arrancando_no_cuenta_dos_veces(self):
        """Lo que lleva rato en marcha ya ocupa su memoria: volver a restársela deja a otros sin escritorio."""
        i, _ = await self.usado(); j, _ = await self.usado(); s = self.p.s
        s.marcar(i, "arrancando"); e = self.p.a.escritorio(j)
        with mock.patch.object(servicio, "memoria_libre", lambda: s.ram_reserva + 1024 + 500):
            with self.assertRaises(almacen.Problema): s.comprobar_ram(e)
            s.desde[i] = time.monotonic() - 600; s.comprobar_ram(e)

    async def test_dos_escritorios_nunca_tienen_la_misma_mac(self):
        """La MAC sale del principio del UUID. Con dos iguales en la red, el servidor da a las dos máquinas la misma dirección."""
        a, b, c = [uuid.UUID(x + "-0000-4000-8000-00000000000" + n) for x, n in (("abcdef01", "1"), ("abcdef02", "2"), ("11111111", "3"))]
        with mock.patch.object(almacen.uuid, "uuid4", side_effect=[uuid.UUID(int=1 << 90), a, uuid.UUID(int=2 << 90), b, c]):
            x, y = [self.p.a.nuevo_escritorio("E", 1, "debian13xfce", 1024, 1, "internet", "vdi") for _ in range(2)]
        self.assertNotEqual(mac(x["uuid"]), mac(y["uuid"]))


@solo_lo_suyo
class Restos(Caso):
    async def test_un_disco_a_medias_no_se_da_por_bueno(self):
        """Volver a un punto falla y el resto no se puede borrar todavía. Restaurar después no puede quedarse con él."""
        i, e = await self.usado(); resto = f"vdi-{i}-g2.qcow2"
        self.m.nuevo(resto, web.BASE, b"a medias"); self.p.a.hacer("INSERT INTO sobrantes VALUES(?)", resto)
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado")
        self.assertEqual(self.dentro(i), b""); self.coherente()

    async def test_crear_que_falla_se_puede_repetir(self):
        with mock.patch.object(self.m, "disco_desde", mock.Mock(side_effect=RuntimeError("libvirt"))):
            i = await self.crear(1, encender=False, ram=1024); await self.hasta(i, "error")
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.coherente()

    async def test_disco_que_falta_no_se_cambia_por_uno_vacio(self):
        """Si ya se ha usado, un disco nuevo escondería la pérdida: se avisa y decide la persona."""
        i, e = await self.usado(); self.m.discos.discard(e["volumen"])
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); x = await self.hasta(i, "error")
        self.assertIn("Falta el disco", x["aviso"]); self.assertNotIn(e["volumen"], self.m.discos)
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "error"); self.assertNotIn(e["volumen"], self.m.discos)

    async def test_plantilla_que_falla_no_se_lleva_el_escritorio(self):
        i, e = await self.usado(); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.m.fallar = "copiar"
        await self.va(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Mala", detalle=""), 202); await self.hasta(i, "error"); self.m.fallar = None
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.assertEqual(self.dentro(i), b"apuntes"); self.coherente()

    async def test_libvirt_caido_no_para_ni_borra_nada(self):
        """Que libvirt no conteste no quiere decir que las máquinas estén paradas."""
        i, _ = await self.usado(temporal=False); j = await self.crear(1, ram=1024, temporal=True); await self.hasta(j, "listo")
        with mock.patch.object(self.m, "en_marcha", mock.Mock(side_effect=RuntimeError("sin conexión"))):
            for _ in range(3):
                with self.assertRaises(RuntimeError): await self.p.s.conciliar()
        self.assertEqual((self.p.a.escritorio(i)["estado"], self.p.a.escritorio(j)["estado"]), ("apagado", "listo"))


@solo_lo_suyo
class Horas(Caso):
    async def test_el_horario_espera_a_lo_que_esta_ocupado(self):
        """A la hora de parar, uno está copiando su disco. En cuanto acabe se para: si no, se queda encendido toda la noche."""
        h = self.p.por_nombre["recursos"].horarios; i, e = await self.usado(); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        j, _ = await self.usado()
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 8, 0)
        for n, x, d in (("Noche", i, dict(encender="", apagar="21:00")), ("Pronto", j, dict(encender="21:00", apagar=""))):
            await self.va(self.admin, "POST", "horarios", dict(nombre=n, ambito="escritorio", objeto=x, dias=list(range(7)), **d))
        self.m.lento = .2
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="P", parar=True), 202); await self.va(self.admin, "POST", f"discos/{j}/puntos", dict(nombre="P"), 202)
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 21, 0); h.pasar()
        await self.quieto(); await self.hasta(i, "listo"); h.pasar()
        await self.hasta(i, "apagado"); await self.hasta(j, "listo")
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); h.pasar(); await self.quieto()
        self.assertEqual(self.p.a.escritorio(i)["estado"], "listo")                 # una sola vez


@solo_lo_suyo
class Instalados(Equipos):
    async def test_disco_vacio_que_no_se_pudo_crear(self):
        """Uno que se instala desde una ISO no tiene plantilla a la que volver: Iniciar tiene que bastar."""
        await self.configurar(); m = await self.medio()
        with mock.patch.object(self.m, "disco_vacio", mock.Mock(side_effect=RuntimeError("libvirt"))):
            s, d = await self.ped(self.admin, "POST", "escritorios", dict(nombre="W", ram=1024, cpu=1, red="internet", so="linux", medio=m, encender=False)); self.assertEqual(s, 201, d)
            await self.hasta(d["id"], "error")
        self.assertEqual((await self.ped(self.admin, "POST", f"escritorios/{d['id']}/encender", {}))[0], 200); await self.hasta(d["id"], "listo")

    async def test_un_servidor_que_se_cae_vuelve(self):
        await self.configurar(); q = self.q; e = await self.nuevo(plantilla="debian13xfce"); u = self.p.a.escritorio(e)["uuid"]
        self.assertEqual((await self.ped(self.admin, "POST", f"equipos/{e}", dict(servidor=True)))[0], 200)
        await self.ped(self.admin, "POST", f"escritorios/{e}/encender", {}); await self.hasta(e, "listo")
        self.m.vivos.discard(u); await self.hasta(e, "apagado"); real, salto = time.monotonic, [0]
        v = self.p.por_nombre["cuidado"]; await q.tarea(); await v.levantar(); await self.hasta(e, "apagado")     # no al momento: el equipo puede estar apagándose
        with mock.patch.object(equipos.time, "monotonic", lambda: real() + salto[0]):
            salto[0] = 90; await q.tarea(); self.assertEqual(self.p.a.escritorio(e)["estado"], "apagado", "solo lo levanta uno, el que lleva la cuenta"); await v.levantar()
        await self.hasta(e, "listo")
        await self.ped(self.admin, "POST", f"escritorios/{e}/apagar", {}); await self.hasta(e, "apagado")
        with mock.patch.object(equipos.time, "monotonic", lambda: real() + salto[0]):
            salto[0] = 300; await q.tarea(); await v.levantar()
        self.assertEqual(self.p.a.escritorio(e)["estado"], "apagado")               # si lo para alguien, parado se queda


del Caso, Equipos
