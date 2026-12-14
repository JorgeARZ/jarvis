import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { JarvisView, Mode } from '../types'

// La cara es la ventana de Python (jarvis.puente); este mod la une a la sesión de Claude Code.
const HOME = 'C:/Users/Jerar/Desktop/jarvis'
const PYTHON = `${HOME}/.venv/Scripts/pythonw.exe` // sin consola: python.exe abría una ventana negra al frente
const CONTROL = `${HOME}/datos/control`
const MAX_SPOKEN = 700 // lo más largo se queda en pantalla: leer una respuesta entera cansa
const FOLLOW_UP_SECONDS = 12 // tras responder, se puede seguir hablando sin repetir «Jarvis»
const CLOSED_BY_USER = 3 // código con el que sale la ventana cerrada con la X
const ALREADY_OWNED = 4 // código con el que sale si otra sesión de Claude Code ya es Jarvis

const INITIAL: JarvisView = {
  mode: 'offline', detail: 'Abriendo la ventana…', heard: '', reply: '', voiceOn: true, micOn: true,
}
const view = atom({ plugin: 'jarvis', key: 'view' } as const, INITIAL, { shape: 'view-2' })

const STOP_WORDS = new Set(['para', 'calla', 'callate', 'basta', 'silencio', 'stop', 'ya'])
// Respuestas cortas a lo hablado: se piensan y se dicen antes. Lo escrito sigue como siempre.
const VOICE_RULES = 'Jarvis, modo voz: cuando un mensaje del usuario lo envía el plugin jarvis, el usuario te está '
  + 'hablando por voz y oirá tu respuesta en voz alta. Contesta en una a tres frases cortas, en texto plano, sin '
  + 'markdown, tablas, listas ni código. Si la tarea necesita trabajo o detalle, hazlo y resume en voz el resultado; '
  + 'ofrece el detalle solo si lo pide. A lo que se escribe en el chat, responde como siempre.'
const TOOL_LABELS: Record<string, string> = {
  Bash: 'Ejecutando un comando', PowerShell: 'Ejecutando un comando', Read: 'Leyendo un archivo',
  Edit: 'Editando un archivo', Write: 'Escribiendo un archivo', Grep: 'Buscando en el código',
  Glob: 'Buscando archivos', WebSearch: 'Buscando en internet', WebFetch: 'Leyendo una web',
  Agent: 'Delegando una tarea', Skill: 'Cargando una habilidad',
}

// Lo que no hace falta guardar entre recargas: los procesos y qué está pasando ahora.
let thinking = false
let queued = false // orden enviada que aún no ha empezado a pensarse
let awake = false
let speakingNow = false
let bridgeUp = false
let bridgeRunning = false
// Solo la sesión que abrió la ventana es Jarvis: las demás (otro VS Code) ni escriben ni hablan.
let owner = false
let speechId = 0
let speech: { return?: (value?: unknown) => unknown } | null = null

function plain(text: string): string {
  return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^\p{L}\p{N} ]/gu, '').trim()
}

/** Markdown → texto para leer en voz alta: sin código, tablas ni enlaces, y no demasiado largo. */
export function speakable(markdown: string): string {
  let text = markdown.replace(/```[\s\S]*?```/g, ' ')
  text = text.split('\n').filter(line => !/^\s*\|/.test(line)).join('\n')
  text = text.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/https?:\/\/\S+/g, '')
  text = text.replace(/^\s*(?:[-•]|\d+\.)\s+/gm, '').replace(/[`*_#>]/g, '')
  text = text.replace(/\s+/g, ' ').trim()
  if (text.length <= MAX_SPOKEN) return text
  const cut = text.slice(0, MAX_SPOKEN)
  const end = Math.max(cut.lastIndexOf('. '), cut.lastIndexOf('? '), cut.lastIndexOf('! '))
  return `${end > 200 ? cut.slice(0, end + 1) : cut} El resto lo tienes en pantalla.`
}

async function setFlag($: EngineInterface, name: string, value: string): Promise<void> {
  if (!owner) return
  try {
    await $.fs.write(`${CONTROL}/${name}`, value)
  } catch {
    // sin el archivo, la ventana solo se pierde ese cambio
  }
}

/** Recalcula el estado visible y lo deja en estado.json, que la ventana vigila. */
async function refresh($: EngineInterface): Promise<void> {
  const v = await update($, view, current => {
    const mode: Mode = speakingNow ? 'speaking' : thinking || queued ? 'thinking' : awake ? 'listening'
      : !current.micOn ? 'muted' : !bridgeUp ? 'offline' : 'idle'
    return mode === current.mode ? current : { ...current, mode }
  })
  await setFlag($, 'estado.json', JSON.stringify({ ...v, reply: speakable(v.reply) }))
}

/** Durante `seconds` el oído acepta una frase sin «Jarvis» delante; 0 la cierra. */
async function followUp($: EngineInterface, seconds: number): Promise<void> {
  await setFlag($, 'seguir', seconds > 0 ? String(Date.now() / 1000 + seconds) : '0')
}

async function stopSpeaking($: EngineInterface): Promise<void> {
  speechId += 1
  const running = speech
  speech = null
  if (speakingNow) await setFlag($, 'callar', String(Date.now() / 1000)) // la voz lo vigila y se corta al momento
  // Sin await: return() espera a que acabe la lectura en curso y bloquearía la escucha.
  if (running?.return) void Promise.resolve(running.return(undefined)).catch(() => undefined)
  if (speakingNow) {
    speakingNow = false
    await setFlag($, 'hablando', '0')
    await followUp($, FOLLOW_UP_SECONDS)
    await refresh($)
  }
}

async function say($: EngineInterface, markdown: string): Promise<void> {
  await stopSpeaking($)
  const text = speakable(markdown)
  if (!text || !owner) return
  const id = ++speechId
  speakingNow = true
  await setFlag($, 'hablando', '1')
  await followUp($, 300) // con auriculares, mientras hablo también se me puede contestar
  await refresh($)
  const stream = $.process.spawn({ argv: [PYTHON, '-m', 'jarvis.puente', 'hablar', CONTROL], cwd: HOME, input: text })
  speech = stream as unknown as typeof speech
  try {
    for await (const _piece of stream) {
      // la voz no escribe nada: solo se espera a que termine
    }
  } catch {
    // proceso cortado o Python ausente: no hay más que hacer
  } finally {
    if (id === speechId) {
      speech = null
      speakingNow = false
      await setFlag($, 'hablando', '0')
      await followUp($, FOLLOW_UP_SECONDS)
      await refresh($)
    }
  }
}

async function toggleMic($: EngineInterface): Promise<void> {
  const v = await update($, view, w => ({ ...w, micOn: !w.micOn }))
  awake = false
  await setFlag($, 'micro', v.micOn ? '1' : '0')
  await refresh($)
}

async function toggleVoice($: EngineInterface): Promise<void> {
  const v = await update($, view, w => ({ ...w, voiceOn: !w.voiceOn }))
  if (!v.voiceOn) await stopSpeaking($)
  await refresh($)
}

async function handleEvent($: EngineInterface, event: Record<string, unknown>): Promise<void> {
  switch (event.evento) {
    case 'listo': {
      // Esta sesión tiene la ventana: desde aquí escribe el estado y deja los interruptores a punto.
      owner = true
      bridgeUp = true
      const { micOn } = await update($, view, v => ({ ...v, detail: '' }))
      await setFlag($, 'hablando', '0')
      await setFlag($, 'micro', micOn ? '1' : '0')
      await followUp($, 0)
      break
    }
    case 'ocupado':
      bridgeUp = false
      return
    case 'despierto':
    case 'dormido':
      awake = event.evento === 'despierto'
      if (awake) await stopSpeaking($) // «Jarvis» a secas mientras hablo: me callo y escucho
      await update($, view, v => ({ ...v, detail: awake ? 'Dime' : '' }))
      break
    case 'parcial': {
      // Lo que va oyendo, al momento: así se ve que te escucha aunque aún no hayas terminado.
      const text = String(event.texto ?? '').trim()
      if (!text || STOP_WORDS.has(plain(text))) break
      awake = true
      await stopSpeaking($)
      await update($, view, v => ({ ...v, heard: text, detail: 'Te escucho…' }))
      break
    }
    case 'orden': {
      const text = String(event.texto ?? '').trim()
      awake = false
      if (!text) break
      await stopSpeaking($)
      if (STOP_WORDS.has(plain(text))) break // «Jarvis, para»: solo callar, no es una petición
      queued = true
      await update($, view, v => ({ ...v, heard: text, detail: 'Recibido' }))
      void Promise.resolve($.prompt.submit({ text })).catch(async () => {
        queued = false // si no entró, que la esfera no se quede «pensando»
        await refresh($)
      })
      break
    }
    case 'boton':
      if (event.accion === 'micro') await toggleMic($)
      else if (event.accion === 'voz') await toggleVoice($)
      else if (event.accion === 'callar') await stopSpeaking($)
      return
    case 'aviso':
      await update($, view, v => ({ ...v, detail: String(event.texto ?? '') }))
      break
    default:
      return // «oido» y «cerrada» solo sirven para el registro
  }
  await refresh($)
}

/** Mantiene abierta la ventana de Jarvis; si se cae, la relanza. Cerrada con la X, espera a /jarvis. */
async function runBridge($: EngineInterface): Promise<void> {
  if (bridgeRunning) return
  bridgeRunning = true
  try {
    let crashes = 0
    while (crashes < 20) {
      let pending = ''
      let exitCode: number | null = null
      try {
        const child = $.process.spawn({ argv: [PYTHON, '-m', 'jarvis.puente', 'escuchar', CONTROL], cwd: HOME })
        const iterator = child[Symbol.asyncIterator]()
        for (;;) {
          const step = await iterator.next()
          if (step.done) {
            exitCode = step.value?.code ?? null
            break
          }
          const { stream, text } = step.value
          if (stream !== 'stdout') continue
          pending += text
          const lines = pending.split('\n')
          pending = lines.pop() ?? ''
          for (const line of lines) {
            if (!line.trim().startsWith('{')) continue
            try {
              await handleEvent($, JSON.parse(line) as Record<string, unknown>)
            } catch {
              // una línea rota no debe parar la escucha
            }
          }
        }
      } catch {
        // Python no arrancó; se reintenta abajo
      }
      bridgeUp = false
      awake = false
      if (exitCode === ALREADY_OWNED) {
        // Otra sesión es Jarvis, o el puente anterior aún se está cerrando (al recargar el mod):
        // se vuelve a probar con calma, y si aquella sesión se cierra, esta toma el relevo.
        owner = false
        await $.clock.sleep(15_000)
        continue
      }
      crashes += 1
      if (exitCode === CLOSED_BY_USER) {
        await update($, view, v => ({ ...v, detail: 'Ventana cerrada: escribe /jarvis para volver a abrirla' }))
        await refresh($)
        owner = false
        return
      }
      await update($, view, v => ({ ...v, detail: 'La ventana se ha caído; la reabro en 10 s' }))
      await refresh($)
      await $.clock.sleep(10_000)
    }
  } finally {
    bridgeRunning = false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.command.register({ name: 'jarvis', description: 'Abre la ventana de Jarvis' })
    void $.ui.close({ id: 'jarvis' }).catch(() => undefined) // el panel de la versión anterior
    void runBridge($) // si otra sesión ya es Jarvis, el puente sale con ALREADY_OWNED y esta se queda callada
    return started
  })

  on('command.run', { command: 'jarvis' }, async $ => {
    const wasOpen = bridgeRunning
    void runBridge($)
    return { text: wasOpen ? 'La ventana de Jarvis ya está abierta en esta sesión.'
      : 'Abriendo la ventana de Jarvis (si otra sesión ya la tiene, esa sigue siendo Jarvis).' }
  })

  // La regla de brevedad viaja con cada orden hablada (prompt.compose lo salta otro plugin que va antes).
  on('prompt.submit', async ($, e, next) => {
    const fromVoice = e.origin?.kind === 'plugin' && e.origin.name === 'jarvis'
    return next(fromVoice ? { ...e, context: [...(e.context ?? []), VOICE_RULES] } : e)
  })

  on('turn.start', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    thinking = true
    queued = false
    await stopSpeaking($)
    await followUp($, 0) // mientras pienso no se toman frases sueltas
    // Lo dicho por voz ya está en `heard`; aquí solo entra lo escrito (no el aviso con que llega la voz).
    const typed = e.text && !/plugin sent a message/i.test(e.text) ? e.text : ''
    await update($, view, v => ({ ...v, detail: '', heard: typed || v.heard }))
    await refresh($)
    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    // Solo mira: pase lo que pase aquí, la herramienta se ejecuta.
    if (thinking) {
      const label = TOOL_LABELS[e.tool] ?? (e.tool.startsWith('mcp__') ? 'Usando una conexión' : `Usando ${e.tool}`)
      await update($, view, v => ({ ...v, detail: label }))
        .then(() => refresh($))
        .catch(() => undefined)
    }
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    thinking = false
    const answered = e.reason === 'answer' && e.answer.trim() !== ''
    await update($, view, v => ({ ...v, detail: '', reply: answered ? e.answer : v.reply }))
    await refresh($)
    const { voiceOn } = await read($, view)
    if (answered && voiceOn) void say($, e.answer)
    else await followUp($, FOLLOW_UP_SECONDS)
    return next(e)
  })
}
