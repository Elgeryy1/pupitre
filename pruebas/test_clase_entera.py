import ast
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, mock_open

with patch.object(sys, 'argv', ['real_clase_entera.py', '/tmp/clase-entera']):
    spec = importlib.util.spec_from_file_location('clase_entera', os.path.join(os.path.dirname(__file__), 'real_clase_entera.py'))
    clase = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(clase)


class Cuentas(unittest.TestCase):
    def test_presion_ausente_y_orden(self):
        with patch('builtins.open', side_effect=OSError):
            self.assertEqual(clase.presion_io(), (None, None))
        texto = 'full avg10=0 total=200\nsome avg10=0 total=400\n'
        with patch('builtins.open', mock_open(read_data=texto)):
            self.assertEqual(clase.presion_io(), (400, 200))
        self.assertEqual(clase.porcentaje_presion((None, None), (400, 200), 1), (None, None))
        self.assertEqual(clase.porcentaje_presion((0, 0), (500000, 200000), 1), (50, 20))

    def test_percentiles_y_respuestas(self):
        self.assertIsNone(clase.cuantil([], .9))
        self.assertEqual(clase.cuantil([10, 1, 3, 2], .5), 2)
        self.assertEqual(clase.cuantil([10, 1, 3, 2], .9), 10)
        self.assertEqual(clase.respuestas({'ordenes': []}, 'iniciar'), '-')
        self.assertEqual(clase.respuestas({'ordenes': [{'orden': 'iniciar', 'respuesta_s': 0}]}, 'iniciar'), '0/0/0 (1)')

    def test_guardia(self):
        calma = [(0, 0)] * 20
        intercambio = [(1025, 1025)] * 8
        self.assertIsNone(clase.motivo_guardia(2048, 2048, calma, 'iniciar'))
        self.assertIn('memoria', clase.motivo_guardia(2047, 2048, calma, 'iniciar'))
        self.assertIsNone(clase.motivo_guardia(4096, 2048, intercambio, 'esperando'))
        self.assertIsNone(clase.motivo_guardia(4096, 2048, intercambio, 'montaje'))
        self.assertIn('intercambio', clase.motivo_guardia(4096, 2048, intercambio, 'docente 2 iniciar'))
        self.assertIsNone(clase.motivo_guardia(4096, 2048, [(1024, 1025)] * 8, 'iniciar'))
        self.assertIsNone(clase.motivo_guardia(4096, 2048, intercambio[:7], 'iniciar'))

    def test_limite_disco(self):
        limite = 20 * 2 ** 30
        for valor, corta in ((None, False), (limite, False), (limite - 1, True)):
            self.assertEqual(bool(clase.motivo_guardia(4096, 2048, [], 'montaje', valor)), corta)
        with patch.object(clase.os, 'statvfs', side_effect=OSError):
            self.assertIsNone(clase.disco_libre())

    def test_rojo_limpieza_anterior(self):
        # Bloque finally de main en 71e01f3f, ejecutado con dependencias simuladas.
        prueba = ast.parse("""if muestreo.is_alive():
    muestreo.cerrar()
if sucesos:
    sucesos.cerrar()
print(informe(todo, ruta), flush=True)
di("datos en bruto en", ruta)
if not ARG.conservar:
    desmontar()
""")
        desmontar = unittest.mock.Mock()
        entorno = {'muestreo': unittest.mock.Mock(), 'sucesos': None, 'informe': unittest.mock.Mock(side_effect=OSError('disco lleno')),
                   'todo': {}, 'ruta': '', 'di': unittest.mock.Mock(), 'desmontar': desmontar, 'ARG': clase.ARG}
        entorno['muestreo'].is_alive.return_value = False
        with self.assertRaises(OSError):
            exec(compile(prueba, '<anterior>', 'exec'), entorno)
        desmontar.assert_not_called()

    def test_cierre_falla_y_desmonta(self):
        for falla in ('muestreo', 'sucesos'):
            muestreo, sucesos = unittest.mock.Mock(), unittest.mock.Mock()
            muestreo.is_alive.return_value = True
            (muestreo if falla == 'muestreo' else sucesos).cerrar.side_effect = OSError('fallo')
            with patch.object(clase, 'desmontar') as desmontar, self.assertRaises(OSError):
                clase.finalizar({}, '', muestreo, sucesos)
            desmontar.assert_called_once()

    def test_corte_nivel_apaga_y_desmonta(self):
        from types import SimpleNamespace
        admin = unittest.mock.Mock()
        admin.json.return_value = (201, {'id': 'propio', 'hechos': 0})
        muestreo = SimpleNamespace(fase='', filas=[])
        with patch.object(clase, 'memoria', return_value={'MemAvailable': 4096}), \
                patch.object(clase, 'esperar', side_effect=clase.Corte('guardia')), \
                patch.object(clase, 'apagar_todo') as apagar, patch.object(clase, 'virsh', return_value=''), \
                patch.object(clase, 'compose', return_value=SimpleNamespace(stdout='')), \
                patch.object(clase, 'borrar_despliegue'), patch.object(clase, 'informe', return_value=''), \
                patch.object(clase, 'desmontar') as desmontar:
            resultado = clase.nivel('docente', 0, admin, [], muestreo, None)
            clase.finalizar({}, '', None, None)
        self.assertEqual(resultado['cortado'], 'guardia')
        apagar.assert_called_once()
        desmontar.assert_called_once()

    def test_desmontar_propios(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as carpeta:
            env = os.path.join(carpeta, 'env')
            with open(env, 'w') as f:
                f.write('PUPITRE_VERSION=prueba\n')
            os.mkdir(os.path.join(carpeta, 'datos'))
            propios = {'contenedores': ['pupcarga-motor-1'], 'redes': ['pupcarga_red'], 'volúmenes': ['pupcarga_datos']}
            with patch.object(clase, 'CARPETA', carpeta), patch.object(clase, 'ENV', env), \
                    patch.object(clase, 'lo_mio', side_effect=[propios, {'contenedores': [], 'redes': [], 'volúmenes': []}]), \
                    patch.object(clase, 'compose') as compose, patch.object(clase, 'orden', return_value=SimpleNamespace(stdout='')) as orden, \
                    patch.object(clase.os.path, 'isdir', side_effect=[True, False]):
                clase.desmontar()
            self.assertEqual(compose.call_args.args[:3], ('down', '-v', '--remove-orphans'))
            args = orden.call_args.args
            self.assertIn('pupcarga-limpiar', args)
            self.assertIn(f'{carpeta}:/d', args)
            self.assertEqual(args[-3:], ('rm', '-rf', '/d/datos'))
            self.assertNotIn('prune', args)

    def test_disco_denegado(self):
        self.assertTrue(any(x in 'No queda sitio en disco' for x in clase.NEGADO))
        self.assertFalse(any(x in 'Otro fallo' for x in clase.NEGADO))

    def test_limpieza_aunque_falle_informe(self):
        with patch.object(clase, 'informe', side_effect=OSError('disco lleno')), patch.object(clase, 'desmontar') as desmontar:
            with self.assertRaises(OSError):
                clase.finalizar({}, '/inventado', None, None)
            desmontar.assert_called_once()

    def test_desmontar_rechaza_ajeno(self):
        with tempfile.TemporaryDirectory() as carpeta:
            env = os.path.join(carpeta, 'env')
            with open(env, 'w') as f:
                f.write('PUPITRE_VERSION=prueba\n')
            with patch.object(clase, 'CARPETA', carpeta), patch.object(clase, 'ENV', env), \
                    patch.object(clase, 'lo_mio', return_value={'contenedores': ['ajeno'], 'redes': [], 'volúmenes': []}), \
                    patch.object(clase, 'compose') as compose:
                with self.assertRaises(SystemExit):
                    clase.desmontar()
                compose.assert_not_called()


if __name__ == '__main__':
    unittest.main()
