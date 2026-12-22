"""Quién puede qué. Todo permiso pasa por aquí: ninguna parte escribe sus propias reglas de alcance."""
from .almacen import Problema

ROLES = ("alumno", "docente", "gestor", "admin")        # de menos a más


def nivel(rol):
    return ROLES.index(rol)


def al_menos(persona, rol):
    return nivel(persona["rol"]) >= nivel(rol)


def alcance(persona, alias="p"):
    """Condición SQL (texto, argumentos) sobre la persona dueña: a quién alcanza quien pregunta.
    admin: todo. gestor: su categoría. docente: lo suyo y el alumnado de sus grupos. alumno: lo suyo."""
    if persona["rol"] == "admin":
        return "1", []
    if persona["rol"] == "gestor":
        return f"({alias}.categoria=? AND ({alias}.rol<>'admin' OR {alias}.id=?))", [persona["categoria"], persona["id"]]
    if persona["rol"] == "docente":
        return (f"({alias}.id=? OR ({alias}.rol='alumno' AND {alias}.categoria=? AND {alias}.grupo IN "
                f"(SELECT grupo FROM docencia WHERE persona=?)))"), [persona["id"], persona["categoria"], persona["id"]]
    return f"{alias}.id=?", [persona["id"]]


def alcanza(almacen, persona, otra_id):
    """¿Puede ver y manejar lo de esa persona?"""
    donde, args = alcance(persona)
    return bool(almacen.uno(f"SELECT 1 FROM personas p WHERE p.id=? AND {donde}", otra_id, *args))


def manda_sobre(almacen, persona, otra):
    """Gestionar una cuenta ajena: hace falta alcanzarla y, salvo admin, tener un rol superior."""
    return (persona["id"] != otra["id"] and alcanza(almacen, persona, otra["id"])
            and (persona["rol"] == "admin" or nivel(persona["rol"]) > nivel(otra["rol"])))


# Compartir: una sola tabla para plantillas, medios, redes y recursos reservables.
CON = ("todos", "rol", "categoria", "grupo", "persona")


def compartido_con(almacen, tipo, objeto):
    return almacen.todos("SELECT con, valor FROM compartido WHERE tipo=? AND objeto=? ORDER BY con, valor", tipo, str(objeto))


def compartir(almacen, persona, tipo, objeto, lista):
    """Sustituye la lista completa. Solo admin comparte con todos, por rol o fuera de su categoría. Grupo: «categoria/grupo»."""
    if not isinstance(lista, list) or len(lista) > 500:
        raise Problema("Revisa con quién se comparte.")
    filas, ya = set(), {(x["con"], x["valor"]) for x in compartido_con(almacen, tipo, objeto)}
    for x in lista:
        con, valor = (x.get("con"), str(x.get("valor", ""))) if isinstance(x, dict) else (None, "")
        if con not in CON:
            raise Problema("Revisa con quién se comparte.")
        if persona["rol"] != "admin" and (con, valor) not in ya:        # lo que otra persona ya compartió se puede conservar
            propio = (con == "categoria" and valor == persona["categoria"] or con == "grupo" and valor.startswith(persona["categoria"] + "/")
                      or con == "persona" and valor.isdigit() and almacen.uno("SELECT 1 FROM personas WHERE id=? AND categoria=?", int(valor), persona["categoria"]))
            if not propio:
                raise Problema("Solo puedes compartir dentro de tu categoría.", 403)
        filas.add((con, valor))
    with almacen.cerrojo:
        almacen.hacer("DELETE FROM compartido WHERE tipo=? AND objeto=?", tipo, str(objeto))
        for con, valor in filas:
            almacen.hacer("INSERT INTO compartido VALUES(?,?,?,?)", tipo, str(objeto), con, valor)


def dejar_de_compartir(almacen, tipo, tabla, dueno, categoria):
    """Lo de esa persona deja de estar abierto a la gente de una categoría. Lo compartido con todos o por rol lo decidió administración."""
    almacen.hacer(f"DELETE FROM compartido WHERE tipo=? AND objeto IN(SELECT id FROM {tabla} WHERE dueno=?) AND (con='categoria' AND valor=? OR con='grupo' AND substr(valor,1,?)=? "
                  "OR con='persona' AND valor IN(SELECT CAST(id AS TEXT) FROM personas WHERE categoria=?))", tipo, dueno, categoria, len(categoria) + 1, categoria + "/", categoria)


def accesible(almacen, persona, tipo, objeto, dueno=None):
    """¿Puede usar ese objeto? Siempre admin y quien lo posee; el resto, si se ha compartido con él."""
    if persona["rol"] == "admin" or dueno is not None and dueno == persona["id"]:
        return True
    return bool(almacen.uno(
        "SELECT 1 FROM compartido WHERE tipo=? AND objeto=? AND (con='todos' OR con='rol' AND valor=? OR con='categoria' AND valor=? "
        "OR con='grupo' AND (valor=? OR valor IN (SELECT ?||'/'||grupo FROM secundarios WHERE persona=?)) OR con='persona' AND valor=?)",
        tipo, str(objeto), persona["rol"], persona["categoria"], persona["categoria"] + "/" + persona["grupo"], persona["categoria"], persona["id"], str(persona["id"])))
