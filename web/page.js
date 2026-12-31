// 现成的发布页，在后台安装时由插件管理加载。站点也可以不用它，照 index.js 自己写
import { h, reactive } from 'vue'
import { createQueue, publishPlugin } from './index.js'
import { ago, changes, inZone, page, stamp } from './parts.js'

export const createPage = host => {
  inZone(host)
  let past = () => {}
  const queue = createQueue(host, { reactive, sent: () => past() })
  const load = async ({ s }) => { past = async () => { s.sent = await queue.history().catch(() => s.sent) }; await Promise.all([queue.load(), past()]) }
  const state = j => j.state === 'going' ? '正在推送到 GitHub' : j.state === 'clash' ? h('small', { class: 'bad' }, '与仓库中的更改冲突，未发布') : j.state === 'later' ? `将于 ${stamp(j.at)} 发布`
    : j.behind ? '等待前一项发布完成' : j.error ? h('small', { class: 'bad' }, `${j.error}，将于 ${stamp(j.after)} 重试`) : '即将发布'
  const look = (k, j) => async () => { k.s.look = { id: j.id, title: j.title, clash: j.state === 'clash', ...await queue.look(j.id) } }
  const acts = (k, j) => j.state === 'going' ? [] : [
    k.act('查看差异', look(k, j)),
    j.state === 'later' && k.act('立即发布', () => queue.when(j.id, { at: null })),
    j.state === 'wait' && j.error && k.act('立即重试', () => queue.again(j.id)),
    k.sure(j.id, '取消发布', j.post ? '内容将退回草稿，可以继续编辑' : '本次更改将丢失', '取消发布', async () => { await queue.drop(j.id); k.s.look = null; k.say(j.post ? '已退回草稿' : '已取消发布') })
  ]
  return page('publish', '发布', {
    state: { sent: [], look: null }, load, fresh: true, leave: queue.stop,
    view: k => {
      const { look: seen, sent } = k.s
      return [
        h('div', { class: 'acts' }, k.main('测试连接', async () => { const got = await queue.check(); k.say(`连接成功，最新提交 ${got.head.slice(0, 7)}，可读取 ${got.files} 个文件`) })),
        h('h3', '待发布'),
        queue.s.items.length ? h('ul', queue.s.items.map(j => k.row(j.id, j.title, state(j), acts(k, j)))) : k.none('暂无待发布的内容'),
        seen && queue.s.items.some(j => j.id === seen.id) && h('section', { 'aria-label': `${seen.title}的差异` }, [
          h('h3', `${seen.title}：与仓库当前内容的差异`), changes(seen.parts),
          h('div', { class: 'acts' }, [seen.clash && k.sure('force', '覆盖仓库内容', '仓库中标红的行将被删除', '覆盖', async () => { await queue.force(seen.id, { seen: seen.seen }); k.s.look = null; k.say('正在发布') }), k.button('收起', () => { k.s.look = null })])
        ]),
        sent.length > 0 && [h('h3', '最近发布'), h('ul', sent.map(x => k.row(x.id, x.title, ago(x.at), x.url ? h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, '查看提交') : [])))]
      ]
    }
  })
}

export default host => publishPlugin({ blocks: [{ id: 'all', path: '/publishing', title: '发布', component: createPage(host), perm: 'publish:manage', fits: ['page'] }] })
