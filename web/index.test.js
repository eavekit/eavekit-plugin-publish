import assert from 'node:assert/strict'
import { register } from 'node:module'
import { test } from 'node:test'

// 检查时不装 eavekit-web，给最小的替身。认不认得由框架那边拿真的再查一遍
const stub = 'data:text/javascript,' + encodeURIComponent('export const definePlugin = x => x')
register('data:text/javascript,' + encodeURIComponent(`export const resolve = (name, at, next) => name === 'eavekit-web' ? { url: ${JSON.stringify(stub)}, shortCircuit: true } : next(name, at)`))
const { createQueue, publishPlugin } = await import('./index.js')

test('报名字、版本和菜单', () => {
  assert.deepEqual(publishPlugin(), { name: 'publish', protocol: '0.1', blocks: [] })
})

test('发空了说一声；做完一件事重新取一遍', async () => {
  let done = 0
  const posted = [], rounds = [[{ id: 1, state: 'going', error: '' }], []]
  const api = { get: async () => ({ items: rounds.shift() }), post: async (path, body) => posted.push([path, body]) }
  const queue = createQueue({ api }, { sent: () => done++ })
  await queue.load()
  assert.equal(done, 0)
  await queue.force(1, { seen: 'x' })
  queue.stop()
  assert.deepEqual(posted, [['/admin/publishing/1/force', { seen: 'x' }]])
  assert.equal(done, 1)
})

test('改什么时候发，定了时间的不盯着', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let asked = 0
  const sent = [], api = { get: async () => { asked++; return { items: [{ id: 1, state: 'later', at: 5, error: '' }] } }, post: async (...x) => { sent.push(x) } }
  const queue = createQueue({ api })
  await queue.when(1, { at: null })
  assert.deepEqual(sent, [['/admin/publishing/1/when', { at: null }]])
  t.mock.timers.tick(19000)
  assert.equal(asked, 1)
  queue.stop()
})

test('试连接，看发出去的', async () => {
  const queue = createQueue({ api: { get: async path => ({ items: [path] }), post: async path => path } })
  assert.equal(await queue.check(), '/admin/publishing/check')
  assert.deepEqual(await queue.history(), ['/admin/publishing/sent'])
})
