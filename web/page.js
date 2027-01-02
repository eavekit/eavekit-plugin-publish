// 现成的发布页，在后台安装时由插件管理加载。站点也可以不用它，照 index.js 自己写
import { h, reactive } from 'vue'
import { createQueue, publishPlugin } from './index.js'
import { ago, changes, inZone, page, stamp, t } from './parts.js'
import { words } from './text.js'

export const createPage = host => {
  inZone(host)
  let past = () => {}
  const queue = createQueue(host, { reactive, sent: () => past() })
  const load = async ({ s }) => { past = async () => { s.sent = await queue.history().catch(() => s.sent) }; await Promise.all([queue.load(), past()]) }
  const state = j => j.state === 'going' ? t('going') : j.state === 'clash' ? h('small', { class: 'bad' }, t('clash')) : j.state === 'later' ? t('later', { at: stamp(j.at) })
    : j.behind ? t('behind') : j.error ? h('small', { class: 'bad' }, t('retry', { why: j.error, at: stamp(j.after) })) : t('soon')
  const look = (k, j) => async () => { k.s.look = { id: j.id, title: j.title, clash: j.state === 'clash', ...await queue.look(j.id) } }
  const acts = (k, j) => j.state === 'going' ? [] : [
    k.act(t('diff'), look(k, j)),
    j.state === 'later' && k.act(t('now'), () => queue.when(j.id, { at: null })),
    j.state === 'wait' && j.error && k.act(t('again'), () => queue.again(j.id)),
    k.sure(j.id, t('drop'), j.post ? t('drop.draft') : t('drop.lost'), t('drop'), async () => { await queue.drop(j.id); k.s.look = null; k.say(j.post ? t('dropped.draft') : t('dropped')) })
  ]
  return page('publish', () => t('page.title'), {
    state: { sent: [], look: null }, load, fresh: true, leave: queue.stop,
    view: k => {
      const { look: seen, sent } = k.s
      return [
        h('div', { class: 'acts' }, k.main(t('test'), async () => { const got = await queue.check(); k.say(t('tested', { head: got.head.slice(0, 7), n: got.files })) })),
        h('h3', t('waiting')),
        queue.s.items.length ? h('ul', queue.s.items.map(j => k.row(j.id, j.title, state(j), acts(k, j)))) : k.none(t('none')),
        seen && queue.s.items.some(j => j.id === seen.id) && h('section', { 'aria-label': t('diff.of', { title: seen.title }) }, [
          h('h3', t('diff.title', { title: seen.title })), changes(seen.parts),
          h('div', { class: 'acts' }, [seen.clash && k.sure('force', t('force'), t('force.why'), t('force.do'), async () => { await queue.force(seen.id, { seen: seen.seen }); k.s.look = null; k.say(t('forced')) }), k.button(t('close'), () => { k.s.look = null })])
        ]),
        sent.length > 0 && [h('h3', t('sent')), h('ul', sent.map(x => k.row(x.id, x.title, ago(x.at), x.url ? h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, t('commit')) : [])))]
      ]
    }
  })
}

// 下面的 title 给旧版框架看，新版用 label，跟着语言变
export default host => publishPlugin({ blocks: [{ id: 'all', path: '/publishing', title: '发布', label: () => words(host)('page.title'), component: createPage(host), perm: 'publish:manage', fits: ['page'] }] }) // i18n: 旧版框架只认 title
