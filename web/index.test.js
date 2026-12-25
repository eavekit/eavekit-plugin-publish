import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createQueue, publishPlugin } from './index.js'

test('报名字、版本和菜单', () => {
  assert.deepEqual(publishPlugin(), { name: 'publish', protocol: '0.1', requires: [], menus: [] })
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
