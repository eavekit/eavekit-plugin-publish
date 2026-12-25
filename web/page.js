// 现成的发布页，在后台安装时由插件管理加载。站点也可以不用它，照 index.js 自己写
import { h, reactive } from 'vue'
import { definePlugin } from 'eavekit-web'
import { createQueue, publishPlugin } from './index.js'
import { ago, changes, page, stamp } from './parts.js'

export const createPage = host => {
  let past = () => {}
  const queue = createQueue(host, { reactive, sent: () => past() })
  const load = async ({ s }) => { past = async () => { s.sent = await queue.history().catch(() => s.sent) }; await Promise.all([queue.load(), past()]) }
  const state = j => j.state === 'going' ? '正在发到 GitHub' : j.state === 'clash' ? h('small', { class: 'bad' }, '仓库里的也改过了，没有发') : j.state === 'later' ? `定在 ${stamp(j.at)} 发`
    : j.behind ? '等前面那件先发完' : j.error ? h('small', { class: 'bad' }, `${j.error}，${stamp(j.after)} 再试`) : '马上就发'
  const look = (k, j) => async () => { k.s.look = { id: j.id, title: j.title, clash: j.state === 'clash', ...await queue.look(j.id) } }
  const acts = (k, j) => j.state === 'going' ? [] : [
    k.act('看差别', look(k, j)),
    j.state === 'later' && k.act('现在就发', () => queue.when(j.id, { at: null })),
    j.state === 'wait' && j.error && k.act('现在再试', () => queue.again(j.id)),
    k.sure(j.id, '不发了', j.post ? '会放回草稿，可以接着改' : '这次的改动会丢掉', '不发了', async () => { await queue.drop(j.id); k.s.look = null; k.say(j.post ? '放回草稿了' : '不发了') })
  ]
  return page('publish', '发布', {
    state: { sent: [], look: null }, load, fresh: true, leave: queue.stop,
    view: k => {
      const { look: seen, sent } = k.s
      return [
        h('div', { class: 'acts' }, k.act('试试能不能连上仓库', async () => { const got = await queue.check(); k.say(`连上了，最新的提交是 ${got.head.slice(0, 7)}，读得到 ${got.files} 个文件`) })),
        h('h3', '没发完的'),
        queue.s.items.length ? h('ul', queue.s.items.map(j => k.row(j.id, j.title, state(j), acts(k, j)))) : k.none('都发完了'),
        seen && queue.s.items.some(j => j.id === seen.id) && h('section', { 'aria-label': `${seen.title}的差别` }, [
          h('h3', `${seen.title}：和仓库里现在的差别`), changes(seen.parts),
          h('div', { class: 'acts' }, [seen.clash && k.sure('force', '用这份盖掉', '仓库里红色的那些行会没有', '盖掉', async () => { await queue.force(seen.id, { seen: seen.seen }); k.s.look = null; k.say('正在发') }), k.button('收起', () => { k.s.look = null })])
        ]),
        sent.length > 0 && [h('h3', '最近发出去的'), h('ul', sent.map(x => k.row(x.id, x.title, ago(x.at), x.url ? h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, '看提交') : [])))]
      ]
    }
  })
}

export default host => definePlugin(publishPlugin({ menus: [{ path: '/publishing', title: '发布', component: createPage(host) }] }))
