use super::*;

const TARDE: i64 = 30;
const AVISO: i64 = 10;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub enum Orden {
    Encender,
    Apagar,
}

pub trait Servicio {
    fn ocupado(&self, id: &str) -> bool;
    fn sin_paradas(&self, id: &str) -> Option<String>;
    fn ejecutar(&mut self, id: &str, orden: Orden) -> Result<(), String>;
}
fn ocupado(s: &impl Servicio, id: &str, estado: &str, orden: Orden) -> bool {
    s.ocupado(id)
        || matches!(
            estado,
            "creando"
                | "restaurando"
                | "borrando"
                | "guardando"
                | "copiando"
                | "desechando"
                | "papelera"
        )
        || orden == Orden::Encender && estado == "apagando"
}
fn procede(estado: &str, orden: Orden) -> bool {
    matches!(estado, "listo" | "arrancando") == (orden == Orden::Apagar)
}

impl Horarios<'_> {
    fn toca(&self, x: &Horario, dia: NaiveDate) -> Resultado<bool> {
        let fecha = dia.to_string();
        Ok(x.activo
            && x.dias
                .contains(&dia.weekday().num_days_from_monday().to_string())
            && x.saltar != fecha
            && !self.festivos()?.contains(&fecha)
            && self.pausa(x)?.is_empty())
    }
    fn activos(&self) -> Resultado<Vec<Horario>> {
        let mut consulta = self.bd.prepare("SELECT * FROM horarios WHERE activo=1")?;
        Ok(consulta
            .query_map([], horario)?
            .collect::<rusqlite::Result<_>>()?)
    }
    fn ejecutar(&self, s: &mut impl Servicio, id: &str, orden: Orden) -> Resultado<Option<String>> {
        // La prohibición de parar también se comprueba al salir de una copia.
        let error = if orden == Orden::Apagar
            && let Some(motivo) = s.sin_paradas(id)
        {
            Some(motivo)
        } else {
            s.ejecutar(id, orden).err()
        };
        if let Some(aviso) = &error {
            self.bd.execute(
                "UPDATE escritorios SET aviso=? WHERE id=? AND estado IN('apagado','error')",
                params![aviso, id],
            )?;
        }
        Ok(error)
    }
    pub fn pasar(&mut self, s: &mut impl Servicio, hoy: NaiveDateTime) -> Resultado<()> {
        for ((id, orden), fin) in self.insistir.clone() {
            let estado: Option<String> = self
                .bd
                .query_row("SELECT estado FROM escritorios WHERE id=?", [&id], |r| {
                    r.get(0)
                })
                .optional()?;
            if let Some(e) = estado.as_deref()
                && Instant::now() < fin
                && ocupado(s, &id, e, orden)
            {
                continue;
            }
            self.insistir.remove(&(id.clone(), orden));
            if let Some(e) = estado
                && Instant::now() < fin
                && procede(&e, orden)
            {
                self.ejecutar(s, &id, orden)?;
            }
        }
        for x in self.activos()? {
            for (orden, h, hecho, campo) in [
                (
                    Orden::Encender,
                    &x.encender,
                    &x.hecho_encender,
                    "hecho_encender",
                ),
                (Orden::Apagar, &x.apagar, &x.hecho_apagar, "hecho_apagar"),
            ] {
                if h.is_empty() {
                    continue;
                }
                let t = ultima(hoy, h)?;
                let fecha = t.date().to_string();
                if *hecho != fecha
                    && hoy - t < TimeDelta::minutes(TARDE + 1)
                    && self.toca(&x, t.date())?
                {
                    let sql = format!("UPDATE horarios SET {campo}=? WHERE id=? AND {campo}<>?");
                    if self.bd.execute(&sql, params![fecha, x.id, fecha])? == 1 {
                        self.orden(s, &x, orden, hoy)?;
                    }
                }
            }
        }
        Ok(())
    }
    fn orden(
        &mut self,
        s: &mut impl Servicio,
        x: &Horario,
        orden: Orden,
        hoy: NaiveDateTime,
    ) -> Resultado<()> {
        let (mut bien, mut esperan, mut mal) = (0, 0, vec![]);
        for e in self.escritorios(x)? {
            if ocupado(s, &e.id, &e.estado, orden) {
                esperan += 1;
                self.insistir.insert(
                    (e.id, orden),
                    Instant::now() + Duration::from_secs(TARDE as u64 * 60),
                );
            } else if procede(&e.estado, orden) {
                match self.ejecutar(s, &e.id, orden)? {
                    Some(mensaje) => mal.push(mensaje),
                    None => bien += 1,
                }
            }
        }
        let accion = if orden == Orden::Encender {
            "iniciados"
        } else {
            "parados"
        };
        let mut res = format!(
            "{}/{} {}: {bien} {accion}",
            hoy.day(),
            hoy.month(),
            hoy.format("%H:%M")
        );
        if esperan > 0 {
            let n = if esperan > 1 { "n" } else { "" };
            res.push_str(&format!(
                ", {esperan} en cuanto acabe{n} lo que está{n} haciendo"
            ));
        }
        if let Some(primero) = mal.first() {
            res.push_str(&format!(", {} no. {primero}", mal.len()))
        }
        self.bd.execute(
            "UPDATE horarios SET resultado=? WHERE id=?",
            params![res, x.id],
        )?;
        let texto: String = format!("«{}», {res}", x.nombre).chars().take(400).collect();
        self.bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria) SELECT ?,'horario',?,p.id,p.rol,p.categoria FROM (SELECT 1) LEFT JOIN personas p ON p.usuario='horario'",params![ahora(),texto])?;
        Ok(())
    }
    /// El primer apagado de un horario en ese rato que alcanza a este escritorio, y cómo se llama.
    pub fn cierra(
        &self,
        id: &str,
        desde: NaiveDateTime,
        hasta: NaiveDateTime,
    ) -> Resultado<Option<(NaiveDateTime, String)>> {
        let mut primero: Option<(NaiveDateTime, String)> = None;
        for x in self.activos()? {
            if x.apagar.is_empty() {
                continue;
            }
            for dia in [desde.date(), hasta.date()] {
                let t = dia.and_time(reloj(&x.apagar)?);
                if t > desde
                    && t <= hasta
                    && primero.as_ref().is_none_or(|p| t < p.0)
                    && self.toca(&x, dia)?
                    && self.escritorios(&x)?.iter().any(|e| e.id == id)
                {
                    primero = Some((t, x.nombre.clone()));
                }
            }
        }
        Ok(primero)
    }
    /// Lo que los horarios van a iniciar en ese rato: cuándo y qué escritorios.
    pub fn encendidos(
        &self,
        desde: NaiveDateTime,
        hasta: NaiveDateTime,
    ) -> Resultado<Vec<(NaiveDateTime, Vec<String>)>> {
        let mut res = vec![];
        for x in self.activos()? {
            if x.encender.is_empty() {
                continue;
            }
            for dia in [desde.date(), hasta.date()] {
                let t = dia.and_time(reloj(&x.encender)?);
                if t > desde && t <= hasta && self.toca(&x, dia)? {
                    res.push((t, self.escritorios(&x)?.into_iter().map(|e| e.id).collect()));
                    break;
                }
            }
        }
        res.sort_by_key(|x| x.0);
        Ok(res)
    }
    pub fn por_parar(
        &self,
        s: &impl Servicio,
        hoy: NaiveDateTime,
    ) -> Resultado<BTreeMap<String, (i64, i64)>> {
        let mut res = BTreeMap::new();
        for x in self.activos()? {
            if x.apagar.is_empty() {
                continue;
            }
            let t = hoy.date().and_time(reloj(&x.apagar)?);
            if t > hoy
                && t - hoy <= TimeDelta::minutes(AVISO)
                && x.hecho_apagar != hoy.date().to_string()
                && self.toca(&x, hoy.date())?
            {
                let instante = instante(t).ok_or_else(horas_invalidas)?;
                for e in self.escritorios(&x)? {
                    if s.sin_paradas(&e.id).is_none() {
                        res.insert(e.id, (instante, x.id));
                    }
                }
            }
        }
        Ok(res)
    }
}
