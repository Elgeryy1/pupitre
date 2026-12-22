// Añadidos de otras partes a la consola (botones de aula). «visores» solo deja el hueco; lo escribe «clase».
// consola.js llama a preparar(c) una vez, al cargar la página. «c» ofrece:
//   c.id, c.info          identificador y últimos datos del escritorio (los de /api/estado; null hasta la primera respuesta)
//   c.rfb                 conexión noVNC en curso, o null. Cambia al reconectar: léela cada vez
//   c.barra, c.pantalla   nodo de la barra para tus botones y nodo donde se pinta la pantalla
//   c.api(ruta, metodo, cuerpo)   petición con errores ya traducidos
//   c.decir(texto)        mensaje breve en la barra
//   c.al(suceso, f)       "conectado", "cortado", "datos" (c.info acaba de cambiar)
export function preparar() {}
