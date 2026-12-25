//! Los guiones de sh que van a un escritorio. El agente apunta en el diario de la máquina cada orden con sus argumentos, y ahí
//! los puede leer quien administre dentro. Lo que entra por la entrada no se apunta: por ahí van el guion y sus datos.

macro_rules! lee {
    () => {
        r#"g=$(cat); exec </dev/null; eval "$g""#
    };
}
/// Lo único que va en la orden: lee el guion y lo deja sin entrada, como siempre.
pub const LEE: &str = lee!();
/// Igual, cortando a los «$1» segundos.
pub const LEE_CON_PLAZO: &str = concat!(r#"exec timeout -k 2 "$1" /bin/sh -c '"#, lee!(), "'");

/// El guion con sus datos ya puestos en «$1», «$2»… Entre comillas simples, sh no interpreta nada.
pub fn por_la_entrada<T: AsRef<str>>(guion: &str, args: &[T]) -> String {
    let mut res = String::from("set --");
    for a in args {
        res += &format!(" '{}'", a.as_ref().replace('\'', r"'\''"));
    }
    res + "\n" + guion
}
