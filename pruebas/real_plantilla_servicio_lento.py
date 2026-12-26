"""Guardar una plantilla con un servicio que tarda 75 s en parar. Solo en servidor desechable.

VDI_PRUEBA_PORTAL=…/pupitre python pruebas/real_plantilla_servicio_lento.py
Usa la instancia lento; borra sus escritorios y datos al terminar.
"""
import os, signal, socket, subprocess, sys, time
import real_almacenaje as real

NOMBRE, PUERTO, PREFIJO = 'lento', int(os.environ.get('PUERTO', '8177')), 'vdilento-'


def comprobar_libre():
    assert not (real.CASA / NOMBRE).exists(), 'La instancia lento ya existe'
    for args in (('list', '--all', '--name'), ('vol-list', 'vdi'), ('net-list', '--all', '--name'), ('nwfilter-list',)):
        r = subprocess.run(['virsh', *args], capture_output=True, text=True, check=True)
        assert not any(x.startswith(PREFIJO) for x in r.stdout.split()), f'Hay recursos previos: {args}'
    with socket.socket() as s:
        s.bind(('127.0.0.1', PUERTO))


def quitar():
    subprocess.run(['bash', str(real.AQUI / 'pruebas/instancia.sh'), 'quitar', NOMBRE], check=True)


def main():
    comprobar_libre()
    real.CASA.mkdir(parents=True, exist_ok=True)
    try:
        p = real.Portal(NOMBRE, PUERTO)
        p.arrancar()
        p('POST', 'configurar', dict(codigo=(p.datos / 'codigo-instalacion').read_text(), usuario='jefa', nombre='Jefa', clave=real.CLAVE))
        i = p.crear(nombre='Escritorio')
        print('Tiempo de parada:', p.vm(i, 'systemctl show -p DefaultTimeoutStopUSec'), flush=True)
        servicio = """cat > /etc/systemd/system/pupitre-lento.service <<'SERVICIO'
[Unit]
Description=Prueba de apagado lento
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/true
ExecStop=/bin/sleep 75
[Install]
WantedBy=multi-user.target
SERVICIO
systemctl daemon-reload && systemctl start pupitre-lento.service && systemctl is-active pupitre-lento.service"""
        assert p.vm(i, servicio) == 'active', 'No se ha iniciado el servicio'
        uuid = p.e(i)['uuid']
        inicio = time.monotonic()
        p('POST', 'plantillas', {'escritorio': i, 'nombre': 'Plantilla lenta'}, espera=202)
        anterior, apagado, lista = None, None, False
        while time.monotonic() - inicio < 200:
            segundos = time.monotonic() - inicio
            e = p.e(i)
            filas = p.filas("SELECT estado FROM plantillas WHERE nombre=?", 'Plantilla lenta')
            estado = (e['estado'], e['aviso'], filas[0]['estado'] if filas else 'ausente')
            if estado != anterior:
                print(f'{segundos:.1f} s: {estado}', flush=True)
                anterior = estado
            if apagado is None and uuid not in p.m.en_marcha():
                apagado = segundos
                print(f'Máquina apagada a los {segundos:.1f} s', flush=True)
            lista = estado[2] == 'lista'
            if apagado is not None and (lista or estado[0] == 'error' or estado[2] == 'ausente'):
                break
            time.sleep(.5)
        real.ok('Plantilla lista', lista, f'apagado={apagado}, último={anterior}')
        p.matar(signal.SIGTERM)
    finally:
        for p in real.Portal.todos:
            if p.p and p.p.poll() is None:
                p.p.kill(); p.p.wait()
        quitar()


try:
    main()
except BaseException as err:
    real.malos += 1
    print('SE HA CORTADO:', type(err).__name__, err, flush=True)
print('TODO BIEN' if not real.malos else f'{real.malos} FALLOS', flush=True)
sys.exit(bool(real.malos))
