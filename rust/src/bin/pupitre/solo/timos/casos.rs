//! Catálogo de correos ficticios para el laboratorio de timos.
//! Solo empresas inventadas y dominios RFC 2606 (`.example`, `.invalid`, `.test`).
//! Nunca se imitan marcas reales ni se incluyen enlaces activos ni adjuntos ejecutables.
use serde_json::{Value, json};

#[derive(Clone, Copy)]
pub(super) struct Senal {
    pub(super) id: &'static str,
    pub(super) texto: &'static str,
}

#[derive(Clone, Copy)]
pub(super) struct Enlace {
    pub(super) texto: &'static str,
    pub(super) destino: &'static str,
    pub(super) aviso: &'static str,
}

#[derive(Clone, Copy)]
pub(super) struct Adjunto {
    pub(super) nombre: &'static str,
    pub(super) tipo: &'static str,
    pub(super) tamano: &'static str,
    pub(super) huella: &'static str,
    pub(super) riesgo: &'static str,
}

#[derive(Clone, Copy)]
pub(super) struct Cabeceras {
    pub(super) de: &'static str,
    pub(super) responder_a: &'static str,
    pub(super) retorno: &'static str,
    pub(super) spf: &'static str,
    pub(super) dkim: &'static str,
    pub(super) dmarc: &'static str,
    pub(super) recibido: &'static str,
}

#[derive(Clone, Copy)]
pub(super) struct Correo {
    pub(super) id: &'static str,
    pub(super) asunto: &'static str,
    pub(super) fecha: &'static str,
    pub(super) empresa_real: &'static str,
    pub(super) cabeceras: Cabeceras,
    pub(super) cuerpo: &'static [&'static str],
    pub(super) enlaces: &'static [Enlace],
    pub(super) adjuntos: &'static [Adjunto],
    pub(super) pista: &'static str,
    pub(super) es_timo: bool,
    pub(super) senales: &'static [&'static str],
    pub(super) explicacion: &'static str,
}

#[derive(Clone, Copy)]
pub(super) struct Escenario {
    pub(super) id: &'static str,
    pub(super) titulo: &'static str,
    pub(super) nivel: &'static str,
    pub(super) resumen: &'static str,
    pub(super) correos: &'static [Correo],
}

pub(super) const SENALES: &[Senal] = &[
    Senal {
        id: "remitente_falso",
        texto: "El remitente o «Responder a» no coincide con la empresa",
    },
    Senal {
        id: "dominio_parecido",
        texto: "Dominio parecido o subdominio engañoso",
    },
    Senal {
        id: "spf_falla",
        texto: "Fallo de autenticación SPF, DKIM o DMARC",
    },
    Senal {
        id: "enlace_enganoso",
        texto: "El enlace lleva a otro sitio o no usa HTTPS",
    },
    Senal {
        id: "urgencia",
        texto: "Prisa artificial, amenazas o promesas exageradas",
    },
    Senal {
        id: "pide_clave",
        texto: "Pide contraseña, tarjeta, cuenta bancaria o códigos",
    },
    Senal {
        id: "adjunto_sospechoso",
        texto: "Adjunto con doble extensión o tipo peligroso",
    },
    Senal {
        id: "error_gramatical",
        texto: "Fallos de redacción o tono poco profesional",
    },
];

pub(super) const ESCENARIOS: &[Escenario] = &[
    Escenario {
        id: "oficina-basico",
        titulo: "Correo diario de una oficina ficticia",
        nivel: "Básico",
        resumen: "Cuatro correos inventados (dos timos y dos legítimos) para practicar la revisión de remitente, SPF/DKIM/DMARC, enlaces y urgencia.",
        correos: &[
            Correo {
                id: "paquete-retenido",
                asunto: "URGENTE: Paquete #8841 retenido — pague en 24 horas",
                fecha: "2026-12-20 09:14 +0100",
                empresa_real: "Paquetería Albor (paqueteria-albor.example)",
                cabeceras: Cabeceras {
                    de: "Paquetería Albor <avisos@paqueteria-alb0r.invalid>",
                    responder_a: "cobros-urgentes@pagos-rapidos.invalid",
                    retorno: "<rebote@correo-externo.invalid>",
                    spf: "fail (IP no autorizada)",
                    dkim: "none",
                    dmarc: "fail (p=reject)",
                    recibido: "desde nodo-desconocido.invalid (198.51.100.44)",
                },
                cuerpo: &[
                    "Estimado cliente:",
                    "Su paquete número 8841 está retenido en el almacén por falta de pago de una tasa de aduana de 2,95 €.",
                    "Si no realiza el pago en las próximas 24 horas, el envío será devuelto y perderá la mercancía.",
                    "Pulse el enlace inferior e introduzca los datos de su tarjeta para liberar el paquete hoy mismo.",
                ],
                enlaces: &[Enlace {
                    texto: "https://paqueteria-albor.example/envio-8841",
                    destino: "https://pagar-tasa.paqueteria-alb0r.invalid/envio-8841",
                    aviso: "El texto muestra .example, pero el destino real cambia la «o» por un cero en un dominio .invalid.",
                }],
                adjuntos: &[],
                pista: "Fíjate bien en la letra «o» del dominio del remitente y compara el texto del enlace con su destino real.",
                es_timo: true,
                senales: &[
                    "remitente_falso",
                    "dominio_parecido",
                    "spf_falla",
                    "urgencia",
                    "enlace_enganoso",
                    "pide_clave",
                ],
                explicacion: "Es un timo de suplantación: usa el dominio parecido «paqueteria-alb0r.invalid», falla SPF y DMARC, mete prisa (24 h), pide la tarjeta y el enlace lleva a otro dominio.",
            },
            Correo {
                id: "factura-papeleria",
                asunto: "Albarán mensual de noviembre — pedido 2026-114",
                fecha: "2026-12-20 11:02 +0100",
                empresa_real: "Suministros Loma (suministros-loma.example)",
                cabeceras: Cabeceras {
                    de: "Facturación Suministros Loma <facturacion@suministros-loma.example>",
                    responder_a: "facturacion@suministros-loma.example",
                    retorno: "<facturacion@suministros-loma.example>",
                    spf: "pass",
                    dkim: "pass (d=suministros-loma.example)",
                    dmarc: "pass",
                    recibido: "desde correo.suministros-loma.example (203.0.113.10)",
                },
                cuerpo: &[
                    "Hola:",
                    "Adjuntamos el albarán del material de oficina entregado el día 18 de noviembre (pedido 2026-114).",
                    "Si detectáis cualquier incidencia con las cajas recibidas, podéis responder a este mismo correo en horario de atención habitual.",
                    "Un saludo, equipo de facturación de Suministros Loma.",
                ],
                enlaces: &[],
                adjuntos: &[Adjunto {
                    nombre: "albaran_2026_114.pdf",
                    tipo: "application/pdf (ficticio)",
                    tamano: "84 KB",
                    huella: "000000000000000000000000000000000000000000000000000000000000a114",
                    riesgo: "bajo",
                }],
                pista: "Comprueba si SPF, DKIM y DMARC coinciden con el dominio real y si el correo pide datos sensibles.",
                es_timo: false,
                senales: &[],
                explicacion: "Es un correo legítimo de control: dominio exacto, SPF/DKIM/DMARC en «pass», Responder a coincide, tono tranquilo, sin pedir claves y con un único PDF ficticio sin doble extensión.",
            },
            Correo {
                id: "cambio-clave-falso",
                asunto: "Aviso final: su cuenta Aula Nube se bloqueará en 2 horas",
                fecha: "2026-12-21 08:30 +0100",
                empresa_real: "Aula Nube (aula-nube.example)",
                cabeceras: Cabeceras {
                    de: "Soporte Aula Nube <seguridad@aula-nube-seguridad.invalid>",
                    responder_a: "verificacion@aula-nube-seguridad.invalid",
                    retorno: "<no-reply@envios-externos.invalid>",
                    spf: "softfail",
                    dkim: "none",
                    dmarc: "fail",
                    recibido: "desde relay-9.invalid (192.0.2.88)",
                },
                cuerpo: &[
                    "Hemos detectado una actualización pendiente de seguridad en su cuenta de Aula Nube.",
                    "Para evitar el cierre definitivo en 2 horas, confirme su contraseña actual y el código de verificación recibido por SMS.",
                    "No ignore este mensaje o perderá todos sus documentos.",
                ],
                enlaces: &[Enlace {
                    texto: "Confirmar cuenta en Aula Nube",
                    destino: "https://aula-nube.example.acceso-seguro.invalid/clave",
                    aviso: "«aula-nube.example» es solo un subdominio de «acceso-seguro.invalid».",
                }],
                adjuntos: &[],
                pista: "Mira cuál es el dominio principal (el último tramo antes de la primera barra) del enlace.",
                es_timo: true,
                senales: &[
                    "remitente_falso",
                    "dominio_parecido",
                    "spf_falla",
                    "urgencia",
                    "pide_clave",
                    "enlace_enganoso",
                ],
                explicacion: "Es un timo para robar credenciales: amenaza con bloquear la cuenta en 2 horas, pide contraseña y código SMS, falla SPF/DMARC y usa el subdominio engañoso «aula-nube.example.acceso-seguro.invalid».",
            },
            Correo {
                id: "reunion-tutoria",
                asunto: "Recordatorio: reunión de tutoría el jueves a las 17:00",
                fecha: "2026-12-21 12:15 +0100",
                empresa_real: "Centro Brisa (centro-brisa.example)",
                cabeceras: Cabeceras {
                    de: "Tutoría Centro Brisa <tutoria@centro-brisa.example>",
                    responder_a: "tutoria@centro-brisa.example",
                    retorno: "<tutoria@centro-brisa.example>",
                    spf: "pass",
                    dkim: "pass (d=centro-brisa.example)",
                    dmarc: "pass",
                    recibido: "desde correo.centro-brisa.example (203.0.113.25)",
                },
                cuerpo: &[
                    "Buenas tardes:",
                    "Os recordamos que este jueves a las 17:00 tenemos la reunión de seguimiento del trimestre en el aula 2.",
                    "Si alguien no puede asistir, podéis cambiar la hora desde el calendario del centro.",
                ],
                enlaces: &[Enlace {
                    texto: "Calendario de Centro Brisa",
                    destino: "https://calendario.centro-brisa.example/tutoria",
                    aviso: "Coincide con el dominio del centro y usa HTTPS.",
                }],
                adjuntos: &[],
                pista: "Revisa si el enlace pertenece al mismo dominio que el remitente autenticado.",
                es_timo: false,
                senales: &[],
                explicacion: "Es un correo legítimo de control: remitente y enlace pertenecen a «centro-brisa.example», pasa SPF/DKIM/DMARC y no mete urgencia ni pide datos.",
            },
        ],
    },
    Escenario {
        id: "fraude-avanzado",
        titulo: "Fraude dirigido y adjuntos peligrosos",
        nivel: "Intermedio",
        resumen: "Cuatro correos con técnicas habituales: falso directivo, doble extensión, aviso legítimo de mantenimiento y subvención fraudulenta.",
        correos: &[
            Correo {
                id: "falso-director",
                asunto: "Encargo urgente — ¿estás disponible?",
                fecha: "2026-12-22 10:05 +0100",
                empresa_real: "Centro Brisa (centro-brisa.example)",
                cabeceras: Cabeceras {
                    de: "Dirección Centro Brisa <direccion@centro-brisa-gestion.invalid>",
                    responder_a: "urgente.despacho@correo-rapido.invalid",
                    retorno: "<urgente.despacho@correo-rapido.invalid>",
                    spf: "fail",
                    dkim: "none",
                    dmarc: "fail",
                    recibido: "desde smtp-despacho.invalid (198.51.100.77)",
                },
                cuerpo: &[
                    "Hola, estoy en una reunión ahora mismo y no puedes llamarme por teléfono.",
                    "Necesito que compras 4 tarjetas regalo digitales de 100 € y me envies los códigos antes del mediodía.",
                    "Es confidencial para una sorpresa del equipo, te lo devuelvo mañana sin falta. No digas nada a nadie.",
                ],
                enlaces: &[],
                adjuntos: &[],
                pista: "Desconfía si te piden secretismo, no llamar por teléfono y comprar tarjetas regalo.",
                es_timo: true,
                senales: &[
                    "remitente_falso",
                    "dominio_parecido",
                    "spf_falla",
                    "urgencia",
                    "error_gramatical",
                ],
                explicacion: "Es un fraude del falso directivo: dominio falso, «Responder a» en otro proveedor, SPF/DMARC en fallo, faltas de redacción («no puedes llamarme», «que compras»), prisa y aislamiento para evitar comprobaciones.",
            },
            Correo {
                id: "nomina-doble-ext",
                asunto: "Revisión salarial 2026 — abrir de inmediato",
                fecha: "2026-12-22 13:40 +0100",
                empresa_real: "Empresa Vega (empresa-vega.example)",
                cabeceras: Cabeceras {
                    de: "Recursos Humanos <rrhh@empresa-vega.invalid>",
                    responder_a: "rrhh@empresa-vega.invalid",
                    retorno: "<envio@masivo-prueba.invalid>",
                    spf: "fail",
                    dkim: "fail",
                    dmarc: "fail",
                    recibido: "desde nodo-12.invalid (192.0.2.19)",
                },
                cuerpo: &[
                    "Adjuntamos el documento con la revisión salarial de diciembre.",
                    "Ábralo hoy mismo desde su ordenador para confirmar las nuevas condiciones antes de que cierre el plazo.",
                ],
                enlaces: &[],
                adjuntos: &[Adjunto {
                    nombre: "revision_salarial_2026.pdf.exe",
                    tipo: "application/octet-stream (ficticio, NO existe archivo real)",
                    tamano: "1,4 MB",
                    huella: "000000000000000000000000000000000000000000000000000000000000d0b1",
                    riesgo: "alto",
                }],
                pista: "Mira el final real del nombre del archivo adjunto.",
                es_timo: true,
                senales: &[
                    "remitente_falso",
                    "spf_falla",
                    "adjunto_sospechoso",
                    "urgencia",
                ],
                explicacion: "Es un timo con adjunto peligroso: «revision_salarial_2026.pdf.exe» intenta parecer un PDF pero es un ejecutable. Además, falla SPF, DKIM y DMARC.",
            },
            Correo {
                id: "aviso-mantenimiento",
                asunto: "Mantenimiento programado de Aula Nube — sábado 08:00 a 10:00",
                fecha: "2026-12-22 16:00 +0100",
                empresa_real: "Aula Nube (aula-nube.example)",
                cabeceras: Cabeceras {
                    de: "Sistemas Aula Nube <sistemas@aula-nube.example>",
                    responder_a: "sistemas@aula-nube.example",
                    retorno: "<sistemas@aula-nube.example>",
                    spf: "pass",
                    dkim: "pass (d=aula-nube.example)",
                    dmarc: "pass",
                    recibido: "desde correo.aula-nube.example (203.0.113.12)",
                },
                cuerpo: &[
                    "El próximo sábado de 08:00 a 10:00 realizaremos tareas de mantenimiento en Aula Nube.",
                    "Durante esa franja el acceso puede interrumpirse brevemente. No hace falta realizar ninguna acción ni enviarnos contraseñas.",
                    "El estado del servicio se publicará en la página habitual.",
                ],
                enlaces: &[Enlace {
                    texto: "https://estado.aula-nube.example/",
                    destino: "https://estado.aula-nube.example/",
                    aviso: "Dominio oficial de Aula Nube con HTTPS.",
                }],
                adjuntos: &[],
                pista: "Comprueba si pide hacer algo urgente o si el enlace coincide exactamente.",
                es_timo: false,
                senales: &[],
                explicacion: "Es un correo legítimo de control: todas las comprobaciones pasan, el enlace coincide exactamente y no pide credenciales ni acciones urgentes.",
            },
            Correo {
                id: "subvencion-falsa",
                asunto: "Enhorabuena: ayuda directa de 1.200 € pendiente de cobro",
                fecha: "2026-12-23 09:00 +0100",
                empresa_real: "Ayuntamiento Brisa (ayuntamiento-brisa.example)",
                cabeceras: Cabeceras {
                    de: "Ayudas <ayudas@ayuntamiento-brisa.tramites-ahora.invalid>",
                    responder_a: "tramites@tramites-ahora.invalid",
                    retorno: "<boletin@tramites-ahora.invalid>",
                    spf: "fail",
                    dkim: "none",
                    dmarc: "fail",
                    recibido: "desde servidor-77.invalid (198.51.100.99)",
                },
                cuerpo: &[
                    "Has sido seleccionado para recibir un ayuda directa de 1.200 € sin presentar papeles.",
                    "Rellene el formulario hoy antes de las 23:59 con tu número de cuenta bancaria (IBAN) y clave de acceso al banco para el ingreso inmediato.",
                ],
                enlaces: &[Enlace {
                    texto: "Cobrar ayuda municipal",
                    destino: "http://formulario-ayudas.tramites-ahora.invalid/iban",
                    aviso: "No usa HTTPS y el dominio real es «tramites-ahora.invalid».",
                }],
                adjuntos: &[],
                pista: "Fíjate en el protocolo del enlace (http frente a https), la promesa de dinero sin papeles y los datos bancarios que pide.",
                es_timo: true,
                senales: &[
                    "remitente_falso",
                    "dominio_parecido",
                    "spf_falla",
                    "enlace_enganoso",
                    "pide_clave",
                    "error_gramatical",
                    "urgencia",
                ],
                explicacion: "Es un timo económico: promesa exagerada sin trámites, subdominio engañoso, enlace sin HTTPS, pide IBAN y clave bancaria, mezcla tú/usted con errores («un ayuda»), falla SPF/DMARC y mete prisa.",
            },
        ],
    },
];

pub(super) fn escenarios() -> Vec<Value> {
    ESCENARIOS
        .iter()
        .map(|e| {
            json!({
                "id": e.id,
                "titulo": e.titulo,
                "nivel": e.nivel,
                "resumen": e.resumen,
                "correos": e.correos.len(),
            })
        })
        .collect()
}

pub(super) fn senales() -> Vec<Value> {
    SENALES
        .iter()
        .map(|s| json!({ "id": s.id, "texto": s.texto }))
        .collect()
}

pub(super) fn buscar_escenario(id: &str) -> Option<&'static Escenario> {
    ESCENARIOS.iter().find(|e| e.id == id)
}

pub(super) fn buscar_correo(escenario: &Escenario, id: &str) -> Option<&'static Correo> {
    escenario.correos.iter().find(|c| c.id == id)
}

pub(super) fn senal_valida(id: &str) -> bool {
    SENALES.iter().any(|s| s.id == id)
}

/// Convierte un enlace o correo en texto inerte (no pulsable) para exportaciones `.txt`.
pub(super) fn desactivar(s: &str) -> String {
    s.replace("https://", "hxxps://")
        .replace("http://", "hxxp://")
        .replace('@', "[@]")
        .replace('.', "[.]")
}

/// Copia inerte en texto plano para abrir en un escritorio temporal o fuera del navegador.
pub(super) fn exportar_texto(escenario: &Escenario, correo: &Correo) -> String {
    let mut out = String::new();
    out.push_str("=== LABORATORIO DE TIMOS (CORREO FICTICIO E INERTE) ===\n");
    out.push_str("Solo para formación. Dominios inventados (.example/.invalid).\n");
    out.push_str("Enlaces y direcciones desactivados para evitar clics accidentales.\n\n");
    out.push_str(&format!(
        "Escenario: {} ({})\n",
        escenario.titulo, escenario.id
    ));
    out.push_str(&format!("Correo ID: {}\n", correo.id));
    out.push_str(&format!(
        "Empresa simulada: {}\n",
        desactivar(correo.empresa_real)
    ));
    out.push_str(&format!("Fecha: {}\n", correo.fecha));
    out.push_str(&format!("Asunto: {}\n", correo.asunto));
    out.push_str(&format!("De: {}\n", desactivar(correo.cabeceras.de)));
    out.push_str(&format!(
        "Responder a: {}\n",
        desactivar(correo.cabeceras.responder_a)
    ));
    out.push_str(&format!(
        "Return-Path: {}\n",
        desactivar(correo.cabeceras.retorno)
    ));
    out.push_str(&format!("SPF: {}\n", correo.cabeceras.spf));
    out.push_str(&format!("DKIM: {}\n", correo.cabeceras.dkim));
    out.push_str(&format!("DMARC: {}\n", correo.cabeceras.dmarc));
    out.push_str(&format!(
        "Received: {}\n\n",
        desactivar(correo.cabeceras.recibido)
    ));
    out.push_str("--- Cuerpo ---\n");
    for p in correo.cuerpo {
        out.push_str(p);
        out.push_str("\n\n");
    }
    if !correo.enlaces.is_empty() {
        out.push_str("--- Enlaces desactivados ---\n");
        for e in correo.enlaces {
            out.push_str(&format!(
                "- Texto: {}\n  Destino real: {}\n",
                desactivar(e.texto),
                desactivar(e.destino)
            ));
        }
        out.push('\n');
    }
    if !correo.adjuntos.is_empty() {
        out.push_str("--- Adjuntos ficticios (solo metadatos, no incluidos) ---\n");
        for a in correo.adjuntos {
            out.push_str(&format!(
                "- {} | {} | {} | riesgo: {} | sha256 ficticio: {}\n",
                a.nombre, a.tipo, a.tamano, a.riesgo, a.huella
            ));
        }
    }
    out
}

pub(super) fn correo_json(correo: &Correo, ver_solucion: bool) -> Value {
    let mut v = json!({
        "id": correo.id,
        "asunto": correo.asunto,
        "fecha": correo.fecha,
        "empresa_real": correo.empresa_real,
        "cabeceras": {
            "de": correo.cabeceras.de,
            "responder_a": correo.cabeceras.responder_a,
            "retorno": correo.cabeceras.retorno,
            "spf": correo.cabeceras.spf,
            "dkim": correo.cabeceras.dkim,
            "dmarc": correo.cabeceras.dmarc,
            "recibido": correo.cabeceras.recibido,
        },
        "cuerpo": correo.cuerpo,
        "enlaces": correo.enlaces.iter().map(|e| json!({
            "texto": e.texto,
            "destino": e.destino,
            "aviso": if ver_solucion { e.aviso } else { "" },
        })).collect::<Vec<_>>(),
        "adjuntos": correo.adjuntos.iter().map(|a| json!({
            "nombre": a.nombre,
            "tipo": a.tipo,
            "tamano": a.tamano,
            "huella": a.huella,
            "riesgo": if ver_solucion { a.riesgo } else { "por revisar" },
        })).collect::<Vec<_>>(),
    });
    if ver_solucion {
        v["es_timo"] = json!(correo.es_timo);
        v["senales"] = json!(correo.senales);
        v["explicacion"] = json!(correo.explicacion);
    }
    v
}
