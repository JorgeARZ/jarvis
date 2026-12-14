# Jarvis

Asistente personal para Windows. Le hablas o le escribes en español y responde en voz alta.
El cerebro es Claude (Opus 5.5) por API.

## Puesta en marcha

1. Copia `.env.example` como `.env` y pega tu `ANTHROPIC_API_KEY` (platform.claude.com > API keys).
2. Doble clic en `iniciar.bat`: abre la ventana de Jarvis. Con `--texto` arranca sin micrófono ni voz.
3. Si algo falla, `consola.bat` lo arranca en la terminal y se ven los errores. Sin consola, los
   errores quedan en `datos/jarvis.log`.

Arranca solo al iniciar sesión en Windows, por el acceso directo `Jarvis.lnk` de la carpeta de inicio
(`Win+R` → `shell:startup`). Para quitarlo, se borra ese acceso directo. Si se abre estando ya en
marcha, trae al frente la ventana que ya hay.

## La ventana

- **Reactor**: cambia de color según el estado: cian en espera o hablando, verde cuando te escucha,
  ámbar mientras piensa y gris con el micro apagado. Debajo pone qué está haciendo («Consultando el tiempo»…).
- **Telemetría**: CPU, RAM, energía, red, tiempo encendido y cuántos recordatorios y recuerdos guarda.
- **Conversación** a la derecha, y abajo la caja de órdenes. `Esc` o **CALLAR** le cortan mientras habla.
- **MODO VOZ** enciende o apaga el micro; apagado, Windows deja de marcarlo en uso.

Si se borra `.venv`: `py -3.12 -m venv .venv` y `.venv\Scripts\pip install -r requirements.txt`.

## Qué sabe hacer

| Pídele | Ejemplo |
|---|---|
| Abrir programas, webs y carpetas | «Jarvis, abre Discord» · «abre descargas» |
| Cerrar programas | «Jarvis, cierra Chrome» (cierre normal: si hay algo sin guardar, el programa pregunta) |
| Volumen | «sube el volumen» · «pon el volumen al 30» · «silencio» |
| Buscar en internet | «¿cómo quedó el partido de anoche?» |
| El tiempo | «¿qué tiempo hace mañana?» (usa tu ciudad si se la has dicho) |
| Recordar cosas de ti | «recuerda que vivo en Sevilla» · «olvida eso» |
| Hora y recordatorios | «recuérdame en 20 minutos sacar la ropa» · «¿qué recordatorios tengo?» |

Órdenes locales (no gastan API): `nueva conversación` y `salir`, por voz o escritas.

## Cómo funciona

- **Voz**: escucha continua. Solo actúa si oye «Jarvis». Si dices solo «Jarvis», pita y la
  siguiente frase es la orden. El reconocimiento usa el servicio gratuito de Google, así que
  cada frase que oye se envía a Google. Habla con la voz de Windows en español (Helena).
- **Memoria**: `datos/memoria.json`. Se carga al empezar cada conversación.
- **Recordatorios**: `datos/recordatorios.json`. Si llegó la hora con Jarvis apagado, avisa al arrancar.
- **Conversación**: tras 30 minutos sin hablar, empieza una nueva (lo que recuerda de ti se queda).
- **Coste**: cada petición se paga por uso. `esfuerzo` en `config.json` va de `low` (rápido y barato)
  a `max`.

## Configuración (`config.json`)

| Clave | Para qué |
|---|---|
| `idioma` | Idioma del reconocimiento de voz (`es-ES`, `es-AR`, `es-MX`…) |
| `palabras_activacion` | Cómo puede transcribir Google «Jarvis» |
| `esfuerzo` | Cuánto piensa Claude: `low`, `medium`, `high`, `xhigh`, `max` |
| `velocidad_voz` | De -10 a 10 |
| `minutos_conversacion` | Minutos sin hablar antes de empezar conversación nueva (0 = nunca) |
| `aplicaciones` | Nombres propios → comando, para lo que no esté en el menú Inicio |

## Pruebas

`.venv\Scripts\python -m pytest`: no usan red ni la API.
