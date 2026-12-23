//! Ida y vuelta del navegador a un proveedor de acceso, y vincular la cuenta propia con una externa.
//! Se habla con el proveedor sin la base cogida. Al apuntar se comprueba otra vez que nada ha cambiado.
use super::{
    claves::vacio,
    fichas_acceso::{
        ALTA, IDA, azar, leer_galleta, nueva, poner_galleta, quitar_galleta, salta, usar,
    },
    mudanzas::{Res, conflicto, contestar, datos, escribir, frenar, no, quien},
    reconocer::{Externo, enlazar, reconocer},
    saml_peticion::Portal,
    *,
};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use subtle::ConstantTimeEq;
use url::form_urlencoded;

pub(super) enum Paso {
    Ir(String),
    Vuelta(String),
    Fin,
    /// Llega como formulario desde la web del proveedor.
    Respuesta(String),
    Salida(String),
}

pub(super) fn paso(m: &Method, camino: &[&str]) -> Option<Paso> {
    let id = |s: &str| {
        percent_encoding::percent_decode_str(s)
            .decode_utf8_lossy()
            .into_owned()
    };
    Some(match (m, camino) {
        (_, ["acceso", _, ""] | ["acceso", "saml", "", ..]) => return None,
        (&Method::GET | &Method::HEAD, ["acceso", "ir", p]) => Paso::Ir(id(p)),
        (&Method::GET | &Method::HEAD, ["acceso", "vuelta", p]) => Paso::Vuelta(id(p)),
        (&Method::GET | &Method::HEAD, ["acceso", "fin"]) => Paso::Fin,
        (&Method::POST, ["acceso", "saml", p]) => Paso::Respuesta(id(p)),
        (&Method::GET | &Method::HEAD, ["acceso", "saml", p, "salida"]) => Paso::Salida(id(p)),
        _ => return None,
    })
}

/// Lo que trae el navegador en uno de esos pasos.
pub(super) struct Llega {
    pub consulta: String,
    pub formulario: Vec<u8>,
    pub cabeceras: hyper::HeaderMap,
    pub sesion: String,
    pub ip: String,
}

/// Un proveedor y lo que hace falta para hablar con él sin la base.
struct Preparado {
    v: Externo,
    base: String,
    secreto: Option<String>,
}

struct Ida {
    url: String,
    galleta: String,
    estado: String,
    datos: Value,
}

struct Vuelve {
    persona: Option<Vincula>,
    datos: Value,
    p: Result<Preparado, Respuesta>,
}

/// Quien vincula, con la contraseña que tenía al gastar la ficha. Si cambia antes de acabar, ya no se vincula:
/// el disparador que anula las fichas no alcanza a una gastada.
struct Vincula {
    persona: i64,
    clave: String,
}

impl Vincula {
    fn de(bd: &Connection, persona: Option<i64>) -> Result<Option<Self>, Error> {
        let Some(persona) = persona else {
            return Ok(None);
        };
        let clave = bd.query_row("SELECT clave FROM personas WHERE id=?", [persona], |f| {
            f.get(0)
        })?;
        Ok(Some(Self { persona, clave }))
    }

    /// Por qué no puede seguir, si no puede.
    fn impide(&self, bd: &Connection) -> Result<Option<&'static str>, Error> {
        let fila = bd
            .query_row(
                "SELECT activa,clave FROM personas WHERE id=?",
                [self.persona],
                |f| Ok((f.get(0)?, f.get::<_, String>(1)?)),
            )
            .optional()?;
        Ok(match fila {
            Some((true, clave)) if clave == self.clave => None,
            Some((true, _)) => Some("caducado"),
            _ => Some("inactiva"),
        })
    }
}

fn entrada_con(motivo: &str) -> Result<Respuesta, Error> {
    salta(&format!("/#entrada/{motivo}"))
}

fn fallida(v: &Externo, r: &Respuesta) -> Result<Respuesta, Error> {
    let codigo = r.status().as_u16();
    eprintln!("Entrada con «{}» fallida ({codigo}).", v.proveedor.nombre);
    entrada_con(match codigo {
        403 => "permiso",
        409 => "ocupada",
        _ => "proveedor",
    })
}

fn preparar(bd: &Connection, v: Externo) -> Result<Result<Preparado, Respuesta>, Error> {
    let direccion = sesion::ajuste(bd, "direccion")?;
    let Some(base) = direccion.as_str().filter(|s| !s.is_empty()) else {
        return Ok(Err(error(
            StatusCode::CONFLICT,
            "Falta poner la dirección del portal en «Acceso».",
        )));
    };
    let secreto = if v.proveedor.tipo == "saml" {
        configuracion_acceso::secreto(bd, &format!("saml:{}", v.id))?
    } else {
        configuracion_acceso::secreto(bd, &v.id)?
    };
    Ok(Ok(Preparado {
        base: base.to_owned(),
        secreto,
        v,
    }))
}

impl Preparado {
    fn vuelta(&self) -> String {
        let cual = if self.v.proveedor.tipo == "saml" {
            "saml"
        } else {
            "vuelta"
        };
        format!("{}/api/acceso/{cual}/{}", self.base, self.v.id)
    }

    fn saml<T>(&self, f: impl FnOnce(Portal<'_>) -> Result<T, Error>) -> Result<T, Error> {
        f(Portal {
            ajustes: &self.v.cfg,
            vuelta: &self.vuelta(),
            secreto: self.secreto.as_deref(),
        })
    }
}

/// La ficha vale una vez, para su proveedor y en el navegador que empezó: aunque no coincida, queda gastada.
fn vuelve(
    bd: &Connection,
    (tipo, ficha): (&str, Option<&str>),
    galleta: &str,
    prov: Option<&str>,
) -> Result<Option<Vuelve>, Error> {
    let Some(ficha) = ficha else { return Ok(None) };
    let Some((persona, datos)) = usar(bd, tipo, ficha)? else {
        return Ok(None);
    };
    let texto = |k: &str| datos[k].as_str().unwrap_or_default();
    let (suyo, huella) = (texto("prov"), sesion::sha256(galleta));
    if prov.is_some_and(|p| p != suyo)
        || !bool::from(huella.as_bytes().ct_eq(texto("galleta").as_bytes()))
    {
        return Ok(None);
    }
    let Some(v) = Externo::activo(bd, suyo)? else {
        return Ok(None);
    };
    let persona = Vincula::de(bd, persona)?;
    let p = preparar(bd, v)?;
    Ok(Some(Vuelve { persona, datos, p }))
}

/// El primero con ese nombre.
fn campo(cuerpo: &[u8], nombre: &str) -> Option<String> {
    form_urlencoded::parse(cuerpo)
        .find(|(k, _)| k == nombre)
        .map(|(_, v)| v.into_owned())
}

impl PortalSolo {
    pub(super) fn atender_externo(&self, paso: &Paso, r: &Llega) -> Result<Respuesta, Error> {
        match paso {
            Paso::Ir(id) => self.ir(id),
            Paso::Vuelta(id) => self.vuelta(id, r),
            Paso::Fin => self.fin(r),
            Paso::Respuesta(id) => self.respuesta_saml(id, r),
            Paso::Salida(id) => self.salida_saml(id, &r.consulta),
        }
    }

    fn ida(&self, p: &Preparado) -> Result<Result<Ida, Respuesta>, Error> {
        let [estado, galleta, nonce, verif] = std::array::from_fn(|_| azar());
        let (url, peticion) = if p.v.proveedor.tipo == "saml" {
            let (url, id) = p.saml(|s| s.ida(&estado))?;
            (url.into(), Some(id))
        } else {
            let azares = (estado.as_str(), nonce.as_str(), verif.as_str());
            match self.ida_oidc(&p.v.id, &p.v.proveedor, &p.v.cfg, &p.vuelta(), azares) {
                Ok(url) => (url, None),
                Err(r) => return Ok(Err(r)),
            }
        };
        let datos = json!({"prov":p.v.id,"nonce":nonce,"verif":verif,"peticion":peticion,
            "galleta":sesion::sha256(&galleta)});
        Ok(Ok(Ida {
            url,
            galleta,
            estado,
            datos,
        }))
    }

    fn ir(&self, id: &str) -> Result<Respuesta, Error> {
        let p = {
            let e = self.estado()?;
            match Externo::activo(&e.bd.0, id)? {
                Some(v) if v.proveedor.tipo != "ldap" => match preparar(&e.bd.0, v)? {
                    Ok(p) => p,
                    Err(_) => return entrada_con("proveedor"),
                },
                _ => return entrada_con("proveedor"),
            }
        };
        let ida = match self.ida(&p)? {
            Ok(i) => i,
            Err(r) => {
                fallida(&p.v, &r)?;
                return entrada_con("proveedor");
            }
        };
        self.estado()?.bd.a_la_vez(|bd| {
            if !p.v.sigue(bd)? {
                return entrada_con("proveedor");
            }
            nueva(bd, "ida", &ida.datos, 600., None, &ida.estado)?;
            let mut r = salta(&ida.url)?;
            poner_galleta(&mut r, IDA, &ida.galleta, 600)?;
            Ok(r)
        })
    }

    /// Vuelta desde Google u OpenID Connect.
    fn vuelta(&self, id: &str, r: &Llega) -> Result<Respuesta, Error> {
        let q = |k: &str| campo(r.consulta.as_bytes(), k);
        let estado = q("state");
        let f = self.estado()?.bd.a_la_vez(|bd| {
            vuelve(
                bd,
                ("ida", estado.as_deref()),
                leer_galleta(&r.cabeceras, IDA),
                Some(id),
            )
        })?;
        let Some(f) = f else {
            return entrada_con("caducado");
        };
        let p = match f.p {
            Ok(p) if p.v.proveedor.tipo == "saml" => return entrada_con("caducado"),
            Ok(p) => p,
            Err(_) => return entrada_con("ocupada"),
        };
        let codigo = q("code").filter(|c| !c.is_empty() && c.chars().count() <= 4096);
        let Some(codigo) = codigo.filter(|_| q("error").is_none()) else {
            return entrada_con("cancelado");
        };
        if q("iss").is_some_and(|s| p.v.cfg["emisor"] != s) {
            return entrada_con("caducado");
        }
        let texto = |k: &str| {
            f.datos[k]
                .as_str()
                .filter(|s| !s.is_empty())
                .ok_or("Falta un dato de la ida.")
        };
        let canje = oidc_canje::Canje {
            codigo: &codigo,
            vuelta: &p.vuelta(),
            nonce: texto("nonce")?,
            verificador: texto("verif")?,
            secreto: p.secreto.as_deref(),
        };
        let ident = self.canjear_oidc(&p.v.id, &p.v.proveedor, &p.v.cfg, &canje);
        self.llegada(&p.v, f.persona, ident, r)
    }

    /// Llega desde otra web, así que sin galleta: se comprueba la firma y el navegador sigue a «fin», donde ya la trae.
    fn respuesta_saml(&self, id: &str, r: &Llega) -> Result<Respuesta, Error> {
        let (respuesta, estado) = (
            campo(&r.formulario, "SAMLResponse"),
            campo(&r.formulario, "RelayState"),
        );
        let hay = self.estado()?.bd.a_la_vez(|bd| {
            let f = match &estado {
                Some(s) => usar(bd, "ida", s)?,
                None => None,
            };
            let v = Externo::activo(bd, id)?.filter(|v| v.proveedor.tipo == "saml");
            Ok(match (f, v) {
                (Some((persona, datos)), Some(v)) if datos["prov"] == v.id.as_str() => {
                    Some((Vincula::de(bd, persona)?, datos, preparar(bd, v)?))
                }
                _ => None,
            })
        })?;
        let (Some((persona, mut datos, p)), Some(respuesta)) = (hay, respuesta) else {
            return entrada_con("caducado");
        };
        let Ok(p) = p else {
            return entrada_con("proveedor");
        };
        let peticion = datos["peticion"].as_str().unwrap_or_default();
        let ahora = segundos()? as i64;
        match saml_respuesta::comprobar(&p.v.cfg, &p.vuelta(), &respuesta, peticion, ahora) {
            Ok(ident) => datos["ident"] = ident,
            Err(r) => {
                fallida(&p.v, &r)?;
                return entrada_con("proveedor");
            }
        }
        self.estado()?.bd.a_la_vez(|bd| {
            if !p.v.sigue(bd)? {
                return entrada_con("proveedor");
            }
            if let Some(motivo) = persona.as_ref().map_or(Ok(None), |p| p.impide(bd))? {
                return entrada_con(motivo);
            }
            let ficha = azar();
            let persona = persona.as_ref().map(|p| p.persona);
            nueva(bd, "llegada", &datos, 120., persona, &ficha)?;
            salta(&format!("/api/acceso/fin?f={ficha}"))
        })
    }

    fn fin(&self, r: &Llega) -> Result<Respuesta, Error> {
        let ficha = campo(r.consulta.as_bytes(), "f");
        let f = self.estado()?.bd.a_la_vez(|bd| {
            vuelve(
                bd,
                ("llegada", ficha.as_deref()),
                leer_galleta(&r.cabeceras, IDA),
                None,
            )
        })?;
        let Some(mut f) = f else {
            return entrada_con("caducado");
        };
        let Ok(p) = f.p else {
            return entrada_con("ocupada");
        };
        self.llegada(&p.v, f.persona, Ok(f.datos["ident"].take()), r)
    }

    fn llegada(
        &self,
        v: &Externo,
        persona: Option<Vincula>,
        ident: Result<Value, Respuesta>,
        r: &Llega,
    ) -> Result<Respuesta, Error> {
        let ident = match ident {
            Ok(i) => i,
            Err(r) => return fallida(v, &r),
        };
        // Lo apuntado al negar la entrada se conserva: todo sale por Ok.
        self.estado()?.bd.a_la_vez(|bd| {
            if !v.sigue(bd)? {
                return entrada_con("proveedor");
            }
            let t = segundos()?;
            if let Some(persona) = persona {
                if let Some(motivo) = persona.impide(bd)? {
                    return entrada_con(motivo);
                }
                return match enlazar(bd, v, &ident, persona.persona, t)? {
                    None => salta("/#vinculada"),
                    Some(r) => fallida(v, &r),
                };
            }
            let cuenta = match reconocer(bd, v, &ident, t)? {
                Ok(Some(c)) => c,
                Ok(None) => {
                    let ficha = azar();
                    let datos = json!({"prov":v.id,"ident":ident});
                    nueva(bd, "alta", &datos, 900., None, &ficha)?;
                    let mut r = salta("/#registro/externo")?;
                    poner_galleta(&mut r, ALTA, &ficha, 900)?;
                    return Ok(r);
                }
                Err(r) => return fallida(v, &r),
            };
            if !cuenta.activa {
                return entrada_con("inactiva");
            }
            if cuenta.bloqueo(bd)?.is_some() {
                return entrada_con("mantenimiento");
            }
            let motivo = entrada::Motivo::Web {
                proveedor: v.id.clone(),
                nombre: v.proveedor.nombre.clone(),
                salida: Some(&ident["salida"])
                    .filter(|s| !vacio(s))
                    .map(Value::to_string),
            };
            let mut res = entrada::abrir(bd, cuenta.persona.id, &r.sesion, &r.ip, t, motivo)?;
            quitar_galleta(&mut res, IDA)?;
            Ok(res)
        })
    }

    /// Vuelta de cerrar la sesión en el proveedor, o petición suya de cerrarla aquí.
    fn salida_saml(&self, id: &str, consulta: &str) -> Result<Respuesta, Error> {
        let p = {
            let e = self.estado()?;
            match Externo::activo(&e.bd.0, id)? {
                Some(v)
                    if v.proveedor.tipo == "saml"
                        && campo(consulta.as_bytes(), "SAMLRequest").is_some() =>
                {
                    preparar(&e.bd.0, v)?
                }
                _ => return salta("/"), // la de aquí ya estaba cerrada
            }
        };
        let p = match p {
            Ok(p) => p,
            Err(r) => return Ok(r),
        };
        let ahora = segundos()? as i64;
        let pide = saml_salida::leer(&p.v.cfg, &p.vuelta(), consulta, ahora).and_then(|pide| {
            let url = p.saml(|s| s.cerrada(&pide.id, pide.estado.as_deref()));
            Some((url.ok()?, pide))
        });
        let mala = || {
            error(
                StatusCode::FORBIDDEN,
                "La petición del proveedor de acceso no es válida.",
            )
        };
        let Some((url, pide)) = pide else {
            return Ok(mala());
        };
        self.estado()?.bd.a_la_vez(|bd| {
            if !p.v.sigue(bd)? {
                return Ok(mala());
            }
            let t = segundos()?;
            let abiertas = filas(
                bd,
                "SELECT z.huella,z.salida,s.persona FROM plazos z JOIN sesiones s ON s.huella=z.huella
                 WHERE z.proveedor=? AND z.salida IS NOT NULL",
                [&p.v.id],
            )?;
            for s in abiertas {
                let suya: Value = serde_json::from_str(s["salida"].as_str().unwrap_or("null"))?;
                let indice = suya["i"].as_str();
                if suya["n"] == pide.nombre.as_str()
                    && (pide.sesiones.is_empty()
                        || pide.sesiones.iter().any(|i| Some(i.as_str()) == indice))
                {
                    bd.execute("DELETE FROM sesiones WHERE huella=?", [s["huella"].as_str()])?;
                    let persona = s["persona"].as_i64().ok_or("Falta la persona.")?;
                    let aviso = format!("Sale desde {}", p.v.proveedor.nombre);
                    entrada::apuntar(bd, persona, t, &aviso)?;
                }
            }
            salta(url.as_str())
        })
    }

    /// Adónde llevar el navegador al salir de una sesión abierta con SAML. Si algo falla, la de aquí se cierra igual.
    pub(super) fn salida_de(&self, bd: &Connection, huella: &str) -> Result<Option<String>, Error> {
        let fila = bd
            .query_row(
                "SELECT proveedor,salida FROM plazos WHERE huella=? AND proveedor IS NOT NULL AND salida IS NOT NULL",
                [huella],
                |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)),
            )
            .optional()?;
        let Some((id, salida)) = fila else {
            return Ok(None);
        };
        if sesion::identificar(bd, huella, segundos()?, true)?.is_err() {
            return Ok(None);
        }
        let Some(v) = Externo::activo(bd, &id)? else {
            return Ok(None);
        };
        let salir = &v.cfg["salir"];
        if !salir.is_null() && vacio(salir) || vacio(&v.cfg["idp"]["salida"]) {
            return Ok(None);
        }
        let Ok(p) = preparar(bd, v)? else {
            return Ok(None);
        };
        let salida = serde_json::from_str(&salida)?;
        p.saml(|s| s.salir(&salida)).map(|u| Some(u.into()))
    }

    pub(super) fn vincular(
        &self,
        id: &str,
        d: Option<Value>,
        huella: &str,
        turno: &mut Turno,
    ) -> Result<Respuesta, Error> {
        contestar(self.vincular_con(id, d, huella, turno))
    }

    fn vincular_con(
        &self,
        id: &str,
        d: Option<Value>,
        huella: &str,
        turno: &mut Turno,
    ) -> Res<Respuesta> {
        let (d, v) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            quien(self, bd, huella, segundos()?, false)?;
            let d = datos(d)?;
            let Some(v) = Externo::activo(bd, id)? else {
                return no(StatusCode::NOT_FOUND, "Ese proveedor no existe.");
            };
            (d, v)
        };
        let yo = self.demostrar(&d, huella)?;
        turno.soltar_cifrado(); // lo que falta es esperar a la red
        // La cuenta y el proveedor pueden cambiar mientras tanto.
        let vigente = |bd: &Connection, v: &Externo| -> Res<()> {
            if quien(self, bd, huella, segundos()?, false)?.clave != yo.clave {
                return conflicto("La cuenta ha cambiado. Inténtalo de nuevo.");
            }
            if !v.sigue(bd)? {
                return conflicto("El proveedor ha cambiado. Inténtalo de nuevo.");
            }
            Ok(())
        };
        if v.proveedor.tipo != "ldap" {
            let p = preparar(&self.estado()?.bd.0, v)?.map_err(aviso)?;
            let ida = self.ida(&p)?.map_err(aviso)?;
            return escribir(&mut self.estado()?.bd, |bd| {
                vigente(bd, &p.v)?;
                nueva(bd, "ida", &ida.datos, 600., Some(yo.p.id), &ida.estado)?;
                let mut r = sesion::json_respuesta(StatusCode::OK, json!({"ir":ida.url}));
                poner_galleta(&mut r, IDA, &ida.galleta, 600)?;
                Ok(r)
            });
        }
        let marca = format!("vincular:{}", yo.p.id);
        let texto = |k: &str| d[k].as_str().unwrap_or_default();
        let ident = {
            let _turno = self.turno_directorio()?;
            // Con el turno ya cogido: quien esperaba cuenta los fallos de los de delante.
            let secreto = {
                let e = self.estado()?;
                frenar(&e.freno, &[&marca])?;
                configuracion_acceso::secreto(&e.bd.0, &v.id)?
            };
            let (usuario, clave) = (texto("usuario").trim(), texto("clave_externa"));
            let ident =
                ldap_leer::autenticar(&v.cfg, secreto.as_deref(), usuario, clave).map_err(aviso)?;
            if ident.is_none() {
                self.estado()?.freno.fallo(&[&marca]);
            }
            ident
        };
        let Some(ident) = ident else {
            return no(
                StatusCode::FORBIDDEN,
                "El usuario o la contraseña de esa cuenta no son correctos.",
            );
        };
        escribir(&mut self.estado()?.bd, |bd| {
            vigente(bd, &v)?;
            match enlazar(bd, &v, &ident, yo.p.id, segundos()?)? {
                Some(r) => Err(aviso(r)),
                None => Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true}))),
            }
        })
    }

    /// Espera turno sin la base: pocas consultas a la vez para no ahogar al directorio.
    fn turno_directorio(&self) -> Result<tokio::sync::SemaphorePermit<'_>, Error> {
        Ok(tokio::runtime::Handle::current().block_on(self.turno_ldap.acquire())?)
    }

    fn preguntar_ldap(
        &self,
        v: &Externo,
        secreto: Option<&str>,
        usuario: &str,
        clave: &str,
    ) -> Result<Result<Option<Value>, Respuesta>, Error> {
        let _turno = self.turno_directorio()?;
        Ok(ldap_leer::autenticar(&v.cfg, secreto, usuario, clave))
    }

    /// Usuario y contraseña en los directorios, en orden. Uno caído no impide probar el siguiente.
    pub(super) fn identificar_ldap(
        &self,
        usuario: &str,
        clave: &str,
    ) -> Result<Result<Option<(Externo, Value)>, Respuesta>, Error> {
        let directorios = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let ids = bd
                .prepare(
                    "SELECT id FROM proveedores WHERE activo=1 AND tipo='ldap' ORDER BY creado,id",
                )?
                .query_map([], |f| f.get(0))?
                .collect::<rusqlite::Result<Vec<String>>>()?;
            let mut l = Vec::new();
            for id in ids {
                if let Some(v) = Externo::activo(bd, &id)? {
                    let secreto = configuracion_acceso::secreto(bd, &id)?;
                    l.push((v, secreto));
                }
            }
            l
        };
        let mut fallo = None;
        for (v, secreto) in directorios {
            match self.preguntar_ldap(&v, secreto.as_deref(), usuario, clave)? {
                Ok(Some(ident)) => return Ok(Ok(Some((v, ident)))),
                Ok(None) => {}
                Err(r) => {
                    eprintln!("Directorio «{}» sin respuesta válida.", v.proveedor.nombre);
                    fallo = Some(r);
                }
            }
        }
        Ok(fallo.map_or(Ok(None), Err))
    }
}

fn aviso(r: Respuesta) -> mudanzas::Fallo {
    mudanzas::Fallo::Aviso(Box::new(r))
}
