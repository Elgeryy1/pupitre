"""El logotipo de arranque sobre el OVMF instalado. Uso: python -m unittest pruebas.test_firmware (se salta si no hay OVMF)"""
import os, unittest
from vdi import firmware
from vdi.hardware import FIRMWARE, LOGO, OVMF


@unittest.skipUnless(os.path.exists(OVMF + "OVMF_CODE_4M.fd"), "sin OVMF")
class Firmware(unittest.TestCase):
    def test_cambia_solo_el_logotipo(self):
        with open(LOGO, "rb") as f: bmp = f.read()
        for x in filter(None, FIRMWARE.values()):
            with open(OVMF + x[0], "rb") as f: fd = f.read()
            res = firmware.con_logo(fd, bmp)
            self.assertEqual(firmware.leer_logo(res), firmware._imagen_bmp(bmp)); self.assertEqual(len(res), len(fd))
            with self.assertRaises(firmware.NoVale): firmware.comprobar(fd, fd, bmp)
            roto = bytearray(res); roto[0x100000] ^= 1
            with self.assertRaises(Exception): firmware.comprobar(fd, bytes(roto), bmp)

    def test_no_traga_cualquier_cosa(self):
        with open(LOGO, "rb") as f: bmp = f.read()
        with open(OVMF + "OVMF_CODE_4M.fd", "rb") as f: fd = f.read()
        for a, b in ((b"", bmp), (b"\0" * 5000, bmp), (fd[:90000], bmp), (fd, b"GIF89a" + bmp), (fd, bmp[:5000])):
            with self.assertRaises(firmware.NoVale): firmware.con_logo(a, b)


if __name__ == "__main__":
    unittest.main()
