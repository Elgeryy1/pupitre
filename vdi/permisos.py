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


# Pertenencia: el grupo principal y los secundarios cuentan igual, y solo se mira aquí. Estar en un grupo no da mando sobre la persona: eso lo dice alcance().
def en_grupo(valor="?", alias="p"):
    """Condición SQL: ¿está esa persona en el grupo «categoría/grupo»?"""
    return (f"{valor} IN (SELECT {alias}.categoria||'/'||{alias}.grupo WHERE {alias}.grupo<>'' "
            f"UNION ALL SELECT {alias}.categoria||'/'||sg.grupo FROM secundarios sg WHERE sg.persona={alias}.id)")


def grupos_de(almacen, persona_id):
    return {x["g"] for x in almacen.todos("SELECT categoria||'/'||grupo g FROM personas WHERE id=? AND grupo<>'' UNION "
                                          "SELECT p.categoria||'/'||s.grupo FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.id=?", persona_id, persona_id)}


def lleva_grupo(almacen, persona, valor):
    """¿Es «categoría/grupo» uno de los grupos con los que trabaja? admin: todos. gestor: los de su categoría. docente: los que tiene asignados."""
    categoria, barra, grupo = valor.partition("/") if isinstance(valor, str) else ("", "", "")
    if not barra or not grupo or not persona or not al_menos(persona, "docente") or persona["rol"] != "admin" and categoria != persona["categoria"]:
        return False
    return persona["rol"] != "docente" or bool(almacen.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", persona["id"], grupo))


def grupos_que_lleva(almacen, persona):
    """Los que tienen alumnado, con quién: [{clave, nombre, categoria, alumnado: [id]}]."""
    l = almacen.todos("SELECT categoria||'/'||grupo clave, grupo nombre, categoria, group_concat(id) alumnado FROM ("
                      "SELECT p.id, p.categoria, p.grupo FROM personas p WHERE p.rol='alumno' AND p.grupo<>'' UNION "
                      "SELECT p.id, p.categoria, s.grupo FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.rol='alumno') GROUP BY categoria, grupo ORDER BY categoria, grupo")
    return [{**x, "alumnado": [int(i) for i in x["alumnado"].split(",")]} for x in l if lleva_grupo(almacen, persona, x["clave"])]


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
        "OR con='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=? AND " + en_grupo("valor") + ") OR con='persona' AND valor=?)",
        tipo, str(objeto), persona["rol"], persona["categoria"], persona["id"], str(persona["id"])))
