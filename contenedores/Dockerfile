# Las partes de Pupitre salen de aquí: motor, portal, red y entrada. Se construye desde la raíz del proyecto.
# Las bases llevan versión fija. Los paquetes son los de Debian 13 del día en que se construye.
ARG DEBIAN=debian:trixie-20251208-slim
ARG RUST=rust:1.100.0-slim-trixie

FROM ${RUST} AS compilar
ARG HILOS=4
RUN apt-get update && apt-get install -y --no-install-recommends libvirt-dev pkg-config clang curl ca-certificates \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /fuente
# Lo que el programa lleva dentro al compilarlo está también en vdi/ y asistente/.
COPY rust rust
COPY vdi vdi
COPY asistente asistente
RUN cd rust && CARGO_BUILD_JOBS=${HILOS} cargo build --release --locked --bin pupitre --bin conmutador --bin enlace-red

# La web, con noVNC e IronRDP comprobados por su resumen, igual que en la instalación normal.
FROM compilar AS web
COPY web web
COPY ayuda ayuda
COPY instalar.sh .
RUN chown -R nobody . && runuser -u nobody -- env PUPITRE=/tmp HOME=/tmp bash instalar.sh --solo-novnc

# Las cuentas van antes que los paquetes: motor y portal tienen que dar el mismo número a cada una.
FROM ${DEBIAN} AS comun
RUN groupadd -r -g 990 libvirt && groupadd -r -g 992 kvm && groupadd -r -g 64055 libvirt-qemu \
  && useradd -r -u 64055 -g kvm -G libvirt-qemu -d /var/lib/libvirt -s /usr/sbin/nologin libvirt-qemu \
  && groupadd -g 10001 pupitre \
  && useradd -u 10001 -g pupitre -G libvirt -d /tmp -s /usr/sbin/nologin portal \
  && useradd -u 10002 -g pupitre -d /tmp -s /usr/sbin/nologin entrada \
  && useradd -u 10003 -g pupitre -d /tmp -s /usr/sbin/nologin red \
  && useradd -u 10004 -g pupitre -G libvirt -d /datos/nodo -s /bin/sh -p '*' nodo \
  && install -d -o portal -g pupitre -m 0750 /run/portal \
  && install -d -o red -g pupitre -m 0770 /run/red \
  && install -d -m 0755 /run/marca && install -d -g libvirt -m 0755 /run/libvirt
ENV LANG=C.UTF-8

FROM comun AS motor
# xorriso y curl: para preparar la plantilla de fábrica.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libvirt-daemon libvirt-daemon-driver-qemu libvirt-daemon-driver-network libvirt-daemon-driver-nwfilter \
    libvirt-daemon-driver-storage libvirt-daemon-driver-secret libvirt-daemon-config-nwfilter libvirt-clients \
    qemu-system-x86 qemu-system-gui qemu-system-modules-spice qemu-utils ovmf swtpm swtpm-tools \
    dnsmasq-base iptables nftables iproute2 xorriso curl ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && cp -a /etc/libvirt /usr/share/libvirt-de-serie
COPY contenedores/motor.sh contenedores/construir-plantilla.sh /usr/local/bin/
COPY plantilla /usr/local/share/pupitre/plantilla
CMD ["bash", "/usr/local/bin/motor.sh"]
HEALTHCHECK --interval=10s --timeout=10s --start-period=60s --retries=3 CMD ["bash", "/usr/local/bin/motor.sh", "salud"]

FROM comun AS portal
# ovmf: el portal pone el logotipo en el firmware. openssl: entrada con SAML. ffmpeg: grabaciones de examen.
# openssh-client: para hablar con los otros servidores (docs/nodos.md).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libvirt0 ovmf openssl ffmpeg curl ca-certificates tzdata openssh-client \
  && rm -rf /var/lib/apt/lists/*
COPY --from=compilar /fuente/rust/target/release/pupitre /usr/local/lib/pupitre/pupitre
# El portal inicia «conmutador»: aquí es el enlace con el contenedor de red.
COPY --from=compilar /fuente/rust/target/release/enlace-red /usr/local/lib/pupitre/conmutador
COPY --from=web /fuente/web /usr/local/share/pupitre/web
COPY --from=web /fuente/ayuda /usr/local/share/pupitre/ayuda
COPY contenedores/portal.sh contenedores/vigilar-motor.sh /usr/local/bin/
RUN ln -s /usr/local/lib/pupitre/pupitre /usr/local/bin/pupitre
USER portal
CMD ["bash", "/usr/local/bin/vigilar-motor.sh", "bash", "/usr/local/bin/portal.sh"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 CMD ["bash", "/usr/local/bin/portal.sh", "salud"]

FROM comun AS red
COPY --from=compilar /fuente/rust/target/release/enlace-red /fuente/rust/target/release/conmutador /usr/local/lib/pupitre/
COPY contenedores/vigilar-motor.sh /usr/local/bin/
USER red
CMD ["bash", "/usr/local/bin/vigilar-motor.sh", "/usr/local/lib/pupitre/enlace-red", "servir"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 CMD ["/usr/local/lib/pupitre/enlace-red", "salud"]

FROM comun AS entrada
RUN apt-get update && apt-get install -y --no-install-recommends libvirt0 curl ca-certificates \
  && rm -rf /var/lib/apt/lists/*
# El mismo programa que el portal, en modo «delante»: pone HTTPS y pasa las peticiones.
COPY --from=compilar /fuente/rust/target/release/pupitre /usr/local/lib/pupitre/pupitre
COPY --from=web /fuente/web /usr/local/share/pupitre/web
COPY --from=web /fuente/ayuda /usr/local/share/pupitre/ayuda
COPY contenedores/entrada.sh /usr/local/bin/
USER entrada
CMD ["bash", "/usr/local/bin/entrada.sh"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 CMD ["bash", "/usr/local/bin/entrada.sh", "salud"]

# Otro servidor de escritorios (docs/nodos.md): SSH con la orden fija «pupitre nodo» sobre el libvirt de su motor.
FROM comun AS nodo
# Las claves que crea el paquete se borran en el mismo paso: la de cada nodo se genera al arrancar, en su carpeta.
RUN apt-get update && apt-get install -y --no-install-recommends libvirt0 openssh-server openssh-client iproute2 \
  && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_*
COPY --from=compilar /fuente/rust/target/release/pupitre /usr/local/bin/pupitre
COPY contenedores/nodo.sh /usr/local/bin/
COPY contenedores/nodo.sshd_config /etc/ssh/nodo.conf
USER nodo
CMD ["bash", "/usr/local/bin/nodo.sh"]
HEALTHCHECK --interval=10s --timeout=10s --start-period=30s --retries=3 CMD ["bash", "/usr/local/bin/nodo.sh", "salud"]

# Una sola vez antes de arrancar: comprueba el servidor y deja las carpetas con su dueño.
FROM comun AS preparar
COPY contenedores/comprobar.sh /usr/local/bin/
CMD ["bash", "/usr/local/bin/comprobar.sh", "preparar"]
