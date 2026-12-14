export type Mode = 'idle' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'offline'

/** Lo que enseña la ventana de Jarvis: estado, último intercambio e interruptores. */
export type JarvisView = {
  mode: Mode
  detail: string
  heard: string
  reply: string
  voiceOn: boolean
  micOn: boolean
}

declare module 'claude-code' {
  interface PluginState {
    jarvis: { view: Shaped<JarvisView> }
  }
}
