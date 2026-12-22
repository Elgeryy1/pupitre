# Cómo contribuir a Pupitre

## Desde el aula

No necesitas saber programar. Al abrir una incidencia, elige la plantilla que mejor encaje.

- Para [proponer una práctica](.github/ISSUE_TEMPLATE/propuesta-docente.md), cuéntanos qué debería aprender el grupo, qué necesita al empezar y cómo comprobarías el resultado. Por ejemplo, en una práctica de Apache podrías pedir que cada estudiante publique una página y la abra desde otro escritorio de la red de prácticas.
- Para [contar un problema](.github/ISSUE_TEMPLATE/problema.md), indica desde qué tipo de cuenta trabajabas, qué pulsaste, qué esperabas y qué pasó. Si recuerdas el mensaje de la pantalla, copia el texto.
- Para [sugerir una mejora](.github/ISSUE_TEMPLATE/idea.md), describe un momento de la clase que te gustaría simplificar y cómo sabrías que el cambio ayuda.

Para probar un cambio, usa una clase ficticia en un entorno de pruebas. Por ejemplo, reparte un archivo como docente, ábrelo y entrégalo como estudiante y vuelve a «Tareas» para comprobar qué ha llegado. Anota en qué paso dudaste y qué palabra o botón buscabas.

Usa solo datos inventados. Revisa las capturas, incluidas las pantallas en miniatura. Quita nombres reales, direcciones, correos, códigos y contraseñas. Para un posible fallo de seguridad, sigue [el procedimiento privado](SECURITY.md).

## Con código

1. Lee [AGENTS.md](AGENTS.md) y la [guía técnica](LEEME.md). Trabaja en una rama aparte y limita el cambio al problema que quieres resolver.
2. Si corriges un fallo, añade una prueba que lo reproduzca. Comprueba qué ve cada tipo de cuenta afectado. Usa únicamente datos de prueba.
3. Pasa las unitarias de [AGENTS.md](AGENTS.md) y las pruebas reales que correspondan en un servidor desechable. Si cambias la interfaz, revisa el resultado en ordenador y móvil.
4. En la [solicitud de cambios](.github/PULL_REQUEST_TEMPLATE.md), explica cómo repetir la comprobación, qué has probado y qué falta. Si cambian la instalación o el uso del portal, actualiza la documentación correspondiente.
