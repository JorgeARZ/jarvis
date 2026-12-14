# Jarvis

Asistente personal por voz y texto para Windows, en Python 3.12, con Claude por API. Uso y
configuración: `README.md`.

## Mapa

| Archivo | Qué hace |
|---|---|
| `jarvis/app.py` | Arranque: instancia única, `.env`, ventana o `--consola`, registro en `datos/jarvis.log` |
| `jarvis/core.py` | `Assistant`: cola de peticiones, órdenes locales, errores de la API, estado visible |
| `jarvis/gui.py` | Ventana pywebview (WebView2): `WebUI` empuja a la página, `Api` es lo que la página llama |
| `jarvis/ui/index.html` | La interfaz: HTML, CSS y el reactor en canvas, todo en un archivo y sin CDN |
| `jarvis/brain.py` | Prompt de sistema y bucle manual de herramientas con `client.beta.messages.create` |
| `jarvis/puente.py` | Voz para el **mod de Claude Code** (Jarvis sin API): `escuchar` emite eventos JSON, `hablar` lee stdin. Se coordina con el mod por `datos/control/hablando` y `micro` |
| `jarvis/tools.py` | Definiciones de herramientas (strict) y su ejecución local |
| `jarvis/voice.py` | `Speaker` (SAPI en su hilo COM) y `Listener` (SpeechRecognition + Google) |
| `jarvis/store.py` | `JsonList`: persistencia atómica en `datos/` |

## Jarvis con Claude Code de cerebro (el que se usa: sin créditos de API)

- **Mod**: `mod-claude-code/` (fuente única). Se carga en toda sesión por `CLAUDE_CODE_PLUGIN_DIRS` en
  `~/.claude/settings.json`. Solo la sesión cuyo puente arranca primero es Jarvis («owner»); las demás
  salen con código 4 y ni hablan ni escriben estado.
- **Cara**: `jarvis/cara.py` + `jarvis/cara/index.html` (esfera constelación en azul sobre fondo de universo,
  rendimiento, lo que suena, burbujas). Lo que suena sale de `jarvis/musica.py` (controles multimedia de Windows, winrt). La cara la lanza el mod con
  `python -m jarvis.puente escuchar datos/control`; se coordinan por archivos en `datos/control/`.
- **Arranque**: `arrancar-jarvis.ps1` (acceso directo en la carpeta de inicio) abre Claude Code **minimizado**
  (conhost) en esta carpeta con `--continue`: se ve la esfera, no la terminal. La carpeta tiene que estar aceptada
  como de confianza en Claude Code; si no, se queda en esa pregunta y la esfera no sale.
- **Bandeja**: minimizada, la esfera se esconde junto al reloj (`cara.Tray`, pystray); un clic la trae.
- **Temperatura de CPU**: de LibreHardwareMonitor (winget, tarea de inicio como administrador hecha a mano por
  el usuario), servidor solo en 127.0.0.1:8085.
- Diagnóstico: `datos/voz.log` (lo oído), `datos/cara-crash.log` (fallos nativos), `datos/cara-error.log`.

## Decisiones que no hay que deshacer

- **El historial solo se amplía.** `response.content` se guarda completo, con los bloques de
  pensamiento. Editar o recortar mensajes ya enviados rompe la comprobación de pensamiento preservado
  de Opus 5.5. Para acortar se empieza conversación nueva (`Brain.reset`).
- **El prompt de sistema es fijo durante una conversación.** Así funciona la caché. La hora va en
  cada mensaje del usuario, no en el sistema.
- **`fallbacks="default"`** con la beta `server-side-fallback-2026-07-01`: si el modelo rechaza la
  petición, la API reintenta con otro modelo.
- **`abrir` no ejecuta archivos por ruta.** Los ejecutables y scripts se bloquean porque una página
  web leída por la búsqueda podría pedirlo. Los programas se abren por su nombre en el menú Inicio,
  vía `explorer.exe shell:AppsFolder\<AppID>`.
- **`ELECTRON_RUN_AS_NODE` se borra al arrancar.** VS Code la hereda y sin borrarla las apps
  Electron no abren.
- **Volumen con las teclas multimedia** (cada pulsación mueve un 2 %), sin dependencias.
- **La interfaz solo toma el estilo de `tejasbankar99/JARVIS`**, que no tiene licencia: no copiar su código.
- **CPU calculada a mano** en `gui.Api._cpu`: `psutil.cpu_percent` cuenta por hilo y la página llama
  cada vez desde uno distinto, así que siempre daba 0.
- **Los hilos del núcleo son daemon**: cerrar la ventana con la X tiene que terminar el proceso.

## Forma de trabajar

- **No lanzar peticiones reales contra la API de Claude ni contra Google sin permiso**: cuestan
  dinero o cuota. Las pruebas usan clientes y transportes simulados.
- Validar antes de dar algo por terminado: `.venv\Scripts\python -m pytest`.
- Al terminar un cambio, revisar si introduje algún fallo e informarlo.
- Comentarios en el código: 1-2 líneas como mucho; el porqué largo va al chat.
- Respuestas cortas.
- Git: nada de commit ni push sin que lo pida.
