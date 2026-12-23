"""El taller de averías en un navegador de verdad, en ordenador y en móvil, con el motor simulado.
Uso: ~/vdi/venv-pruebas/bin/python -m unittest pruebas.navegador_taller. Con FOTOS=carpeta deja capturas."""
import unittest
from playwright.async_api import expect
from pruebas import navegador_web
from pruebas.test_taller import Falso


class Taller(navegador_web.Navegador):
    async def recorrer(self, nombre, **x):
        t = self.p.por_nombre["taller"]; inv = Falso(); t.invitado = lambda uuid: inv
        p = await self.pagina("ana", **x); await p.goto(str(self.srv.make_url("/")) + "#taller"); principal = p.locator("main")
        await expect(principal).to_contain_text("No tienes ningún escritorio con Linux"); await self.uno(self.gente[1][1], nombre="De Luis", encender=True)
        await self.uno(self.gente[0][1], nombre="Mío", encender=True); crear = p.get_by_role("button", name="Crear la avería"); await expect(crear).to_be_visible()
        await expect(p.get_by_label("Escritorio", exact=True).locator("option")).to_have_text(["Mío"]); await self.cabe(p); await self.foto(p, nombre + "-1-antes")
        await crear.click(); mirar = p.get_by_role("button", name="Comprobar", exact=True); await expect(mirar).to_be_visible(); await mirar.click()
        await expect(principal).to_contain_text("Nota propuesta: 0 de 10"); await expect(p.locator(".senal-pp.no")).to_have_count(3); await expect(p.locator(".pista")).to_have_count(3); await self.cabe(p); await self.foto(p, nombre + "-2-rota")
        inv.como = "a mano"; await mirar.click(); await expect(principal).to_contain_text("Nota propuesta: 8 de 10"); await expect(principal).to_contain_text("Todavía no.")
        inv.como = "arreglada"; await mirar.click(); await expect(principal).to_contain_text("Arreglado."); await expect(principal).to_contain_text("la decide tu docente"); await expect(p.locator(".senal-pp.si")).to_have_count(3); await self.cabe(p); await self.foto(p, nombre + "-3-arreglada")
        await p.get_by_role("button", name="Empezar de nuevo").click(); d = p.get_by_role("dialog"); await expect(d).to_contain_text("8085"); await self.foto(p, nombre + "-4-aviso"); await d.get_by_role("button", name="Empezar de nuevo").click()
        await expect(p.locator(".senal-pp.si")).to_have_count(0); self.assertEqual(inv.como, "rota")
        await expect(mirar).to_be_enabled(); await p.reload(); await expect(mirar).to_be_visible(); await expect(principal).not_to_contain_text("Nota propuesta")        # no se guarda
        await p.get_by_role("button", name="Quitar la avería").click(); await d.get_by_role("button", name="Quitar la avería").click(); await expect(crear).to_be_visible(); self.assertIsNone(inv.como)
        inv.como = "ajeno"; await crear.click(); await expect(p.locator("#avisos .mal")).to_contain_text("No se ha tocado nada"); self.assertEqual(self.errores, [])

    async def test_ordenador(self): await self.recorrer("ordenador")

    async def test_movil(self): await self.recorrer("movil", ancho=375, alto=740, has_touch=True)


for n in [n for n in dir(navegador_web.Navegador) if n.startswith("test_")]: setattr(Taller, n, None)      # esas ya corren en su módulo
if __name__ == "__main__": unittest.main()
