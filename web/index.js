// 发布队列的逻辑：没发完就隔几秒看一次。页面由站点写
import { definePlugin } from 'eavekit-web'

export const publishPlugin = ({ blocks = [] } = {}) => definePlugin({ name: 'publish', protocol: '0.1', blocks })

// 用 Vue 的站点把 reactive 传进来，s 变了页面就跟着变。sent() 在队列发空时调
export const createQueue = ({ api }, { reactive = x => x, sent = () => {} } = {}) => {
  const s = reactive({ items: [] })
  let timer
  const load = async () => {
    clearTimeout(timer)
    const had = s.items.length
    s.items = (await api.get('/admin/publishing')).items
    if (had && !s.items.length) sent()
    const soon = s.items.some(j => j.state === 'going' || (j.state === 'wait' && !j.error && !j.behind)) // 定了时间的不用盯着
    if (s.items.length) timer = setTimeout(() => load().catch(() => {}), soon ? 3000 : 20000)
  }
  const act = what => async (id, data) => {
    try { return await api.post(`/admin/publishing/${id}/${what}`, data) } finally { await load() }
  }
  // look 看差别，force 覆盖仓库里的，要把 look 给的 seen 带上；drop 不发了，放回草稿
  // when 改什么时候发：{ at: 毫秒 }，null 是现在
  // check 连一次仓库试试，history 是最近发出去的
  return { s, load, check: () => api.post('/admin/publishing/check'), history: async () => (await api.get('/admin/publishing/sent')).items, stop: () => clearTimeout(timer), look: id => api.get(`/admin/publishing/${id}`), again: act('again'), when: act('when'), force: act('force'), drop: act('drop') }
}
