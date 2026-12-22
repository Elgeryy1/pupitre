"""Descripción OpenAPI 3.1 de las rutas del portal, sacada de ellas mismas: la misma lista que se ve en «API». Los datos salen de la primera línea de cada función
(«Hace tal cosa: uno, dos (qué es), tres»), así que llevan nombre y explicación, no tipos."""
import re

ERRORES = {"400": "Falta algo o no vale", "401": "La clave no existe, ha caducado o se ha anulado", "403": "No tienes permiso", "404": "No existe o no lo alcanzas", "409": "Ahora no se puede", "429": "Demasiados intentos"}


def campos(que):
    """{nombre: explicación} de «Crea algo: nombre, dias, permiso (lectura o todo)». Si no es una lista de nombres, nada: es mejor callar que inventar."""
    _, hay, l = que.partition(": ")
    res = {}
    for x in re.split(r",\s*(?![^()\[\]{}]*[)\]}])", re.sub(r"\s+y\s+(?=[a-z_0-9]+\s*(\(|$))", ", ", l).rstrip(".")) if hay else ():
        m = re.fullmatch(r"([a-z][a-z_0-9]*)(?:\s*\((.*)\)|\s*(\[.*\]))?", x.strip())
        if not m:
            return {}
        res[m[1]] = m[2] or m[3] or ""
    return res


def describir(rutas, direccion=""):
    """rutas: [{metodo, ruta, que, rol, permiso}]"""
    caminos = {}
    for x in rutas:
        que, metodo = x["que"] or "Sin descripción", x["metodo"].lower()
        nombre = re.sub(r"\W+", "_", x["ruta"].removeprefix("/api/")).strip("_")
        op = {"operationId": f"{metodo}_{nombre}", "summary": que.partition(": ")[0][:120], "description": f"{que}.\n\nDesde el tipo de cuenta «{x['rol'] or 'alumno'}». Basta una clave de API con permiso «{x['permiso']}».",
              "tags": [x["ruta"].split("/")[2]], "x-permiso": x["permiso"], "x-rol": x["rol"] or "alumno",
              "responses": {"2XX": {"description": "Hecho", "content": {"application/json": {"schema": {}}}}, **{k: {"$ref": f"#/components/responses/E{k}"} for k in ERRORES}}}
        if metodo in ("post", "put", "patch"):
            op["requestBody"] = {"content": {"application/json": {"schema": {"type": "object", "properties": {k: {"description": v} if v else {} for k, v in campos(que).items()}}}}}
        c = caminos.setdefault(x["ruta"], {})
        if (p := re.findall(r"{(\w+)}", x["ruta"])) and "parameters" not in c:
            c["parameters"] = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}} for n in p]
        c[metodo] = op
    return {"openapi": "3.1.0", "info": {"title": "Pupitre", "version": "1", "description": "Lo que puedes pedir al portal con tu clave de API. Los datos van y vuelven en JSON; si algo falla, «error» dice por qué."},
            "servers": [{"url": direccion or "/"}], "security": [{"clave": []}], "paths": caminos,
            "components": {"securitySchemes": {"clave": {"type": "http", "scheme": "bearer", "description": "Se crea en «API», dentro del portal. Empieza por pup_"}},
                           "schemas": {"Error": {"type": "object", "properties": {"error": {"type": "string"}}, "required": ["error"]}},
                           "responses": {"E" + k: {"description": v, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}} for k, v in ERRORES.items()}}}
