import { expect, test } from 'claude-code/testing'

import { speakable } from '../hooks/register'

test('lo que se lee en voz alta va sin código, tablas ni enlaces', async () => {
  const text = speakable('Hola **mundo**.\n```js\nconst x = 1\n```\n| a | b |\n- Mira [la guía](https://x.com) `ya`')
  expect(text).toBe('Hola mundo. Mira la guía ya')
})

test('una respuesta larga se corta en una frase y avisa', async () => {
  const text = speakable('Frase larga. '.repeat(100))
  expect(text.length < 760).toBe(true)
  expect(text.endsWith('El resto lo tienes en pantalla.')).toBe(true)
})
