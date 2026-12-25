# 发布 publish

## 做什么

把写作要存的文件提交到 GitHub 仓库。点发布先排进数据库，提交后马上发，断线了隔 1、5、30 分钟再试，不会丢，也不会发两遍。

- 仓库里的文章和资料在数据库里留一份加密的副本，GitHub 打不开时照样能写。
- 一次发布是一个提交，文章和图片一起进去。从不强推。
- 同一个文件在仓库里也改过，就停下来等人看过再决定：覆盖，或者放回草稿。

不做的：网站的生成和上线、拉取请求、GitHub 以外的地方。

## 安装和开关

需要协议 0.1，数据库用 SQLite 或 PostgreSQL 都行，不用参数。

```python
kit = Kit(Site(), [Writing(), Publish(), ...])
```

要先在 GitHub 上建一个 App，只要内容读写（Contents）这一项权限，只装在网站仓库上。然后填 `publish_repo`、`publish_branch`、`publish_app`、`publish_key`，四样缺一样都不发，填好马上生效。`publish_repo` 空着就是关掉，写作改用本机文件夹。

换仓库之前先等队列发完，不然排着的会发到新仓库去。

不要它：先等队列发完，从清单里去掉，重启。

## 依赖

要能力 `vault`，由站点或别的插件提供：`seal(用途, 文字)` 封起来，`open(用途, 密文)` 打开，打不开抛 `ValueError`。这里的用途是 `publish.file`。

给出能力 `content`，写作插件用它：

| 名字 | 作用 |
|---|---|
| `on` | 填了仓库没有 |
| `queued` | 总是真，写的内容要排队 |
| `all(db, 文件夹)` | `{位置: 内容}`，还没发出去的改动也算在内 |
| `read(db, 位置)` | 一个文件，没有是 `None` |
| `write(db, 文件, 改之前的版本, 说明, 哪篇="")` | 排一个提交。版本是内容 sha256 的前 16 位，新文件写空；对不上抛 409，一个都不写 |

发出的事件：不发了时 `publish.returned(db, 哪篇, {位置: (内容, 改之前的版本)})`。提交后还会给自己发 `publish.queued`，马上去发一次。

往公共位置 `monitor.checks` 放了哪些一直发不出去，由告警插件来问。

会连 `publish_api`，也就是 GitHub 的接口。另外用 cryptography。

## 设置

| 键 | 名字 | 默认 | 说明 |
|---|---|---|---|
| `publish_repo` | 网站仓库 | 空 | 写成 `名字/仓库`，空着就不发 |
| `publish_branch` | 提交到哪个分支 | 空 | 必须写明 |
| `publish_app` | GitHub App 的编号 | 空 | |
| `publish_key` | GitHub App 的私钥 | 空 | 站点要当成秘密保存，不要显示出来 |
| `publish_author` | 提交的作者 | 空 | 写成 `名字 <邮箱>`，空着就是 App 自己 |
| `publish_paths` | 要读哪些文件 | `content/posts/*.md, data/*.yml` | 逗号隔开，星号不跨文件夹，要包含写作用到的 |
| `publish_api` | GitHub 的接口地址 | `https://api.github.com` | 一般不用改 |

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `publish:manage` | 看和处理发布队列 | 站长 |

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /admin/publishing` | `publish:manage` | 还没发出去的 |
| `GET /admin/publishing/{jid}` | `publish:manage` | 和仓库里现在的差别 |
| `POST /admin/publishing/{jid}/again` | `publish:manage` | 马上再试一次 |
| `POST /admin/publishing/{jid}/force` | `publish:manage` | 看过差别以后，覆盖仓库里的 |
| `POST /admin/publishing/{jid}/drop` | `publish:manage` | 不发了，文章放回草稿 |

## 数据表

表名是还没拆成插件时定的，沿用。

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `writing_copy` | 沿用，仓库里文章和资料的副本 | 只有站长写的文章，加密 |
| `writing_jobs` | 沿用，等着发的提交 | 没有，只有文章标题 |
| `writing_job_files` | 沿用，每个提交里的文件 | 只有站长写的文章，加密 |

## 停用和移除

没发出去的留在表里，重新装上会接着发。不再要了，先等队列发完，再删这三张表，仓库里的文章不受影响。

## 升级记录

### 0.1.0

第一版，没有升级步骤。原来就有这三张表的站点直接接着用，`vault` 的钥匙没换就能读出排着队的。
