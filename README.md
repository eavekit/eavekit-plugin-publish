<img src="docs/banner.svg" width="100%" alt="发布：断线了也不怕，接着送">

# 发布

将发布的内容提交到 GitHub，失败时自动重试。重试不会丢失内容，也不会重复提交。

## 做什么

- 点发布马上排好队，断线了隔 1、5、30 分钟再试。
- 能定时：到点才发，之前能看、能改时间、能取消。最多晚一分钟。
- 一次发布是一个提交，文章和图片一起进去。从不强推。
- 同一个文件在仓库里也改过，就停下来等你看过再决定：覆盖，或者放回草稿。
- GitHub 打不开时照样能写，仓库里的文章在数据库里留着一份加密的副本。
- 发出去的留最近 200 条记录，点一下就到那次提交。

不做的：网站的生成和上线、拉取请求、GitHub 以外的地方。

## 安装和开关

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Writing(), Publish()])
```

1. 在 GitHub 上建一个 App，只要内容读写（Contents）这一项权限，只装在网站仓库上。
2. 填 `publish_repo`、`publish_branch`、`publish_app`、`publish_key`，四样缺一样都不发，填好马上生效。
3. 在后台试连一次，哪里不对会直说。

页面用现成的：`import publish from 'eavekit-publish-web/page.js'`，把 `publish(host)` 放进 `createKit` 的 `plugins`。装了插件管理的站点，在后台装上就有。

要协议 0.1，SQLite、PostgreSQL、MySQL、MariaDB 都行，不用参数。

`publish_repo` 空着就是关掉，写作改用本机文件夹。换仓库之前先等队列发完，不然排着的会发到新仓库去。

不要它：先等队列发完，从清单里去掉，重启。

## 依赖

- 要一起装：[安全防护](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x。站点自己给 `vault` 的，在 `site.toml` 里写明替代，不然启动时报错，报错里有写法：

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- 必须有的：能力 `vault`，由站点或别的插件提供。`seal(用途, 文字)` 封起来，`open(用途, 密文)` 打开，打不开抛 `ValueError`。用途是 `publish.file`。
- 给别人用的：能力 `content`，写作插件用它。

| 名字 | 作用 |
|---|---|
| `on` | 填了仓库没有 |
| `queued` | 总是真，写的内容要排队 |
| `timed` | 总是真，`write` 认得 `at` |
| `all(db, 文件夹)` | `{位置: 内容}`，还没发出去的改动也算在内 |
| `read(db, 位置)` | 一个文件，没有是 `None` |
| `listing(db, 文件夹)` | `{位置: {size, version, waiting}}`，连同更里面的文件，不读内容。`waiting` 是还没发出去 |
| `write(db, 文件, 改之前的版本, 说明, 哪篇="", at=None)` | 排一个提交，`at` 是定好的毫秒时间。内容给 `None` 就删掉那个文件。版本用 `listing` 给的，或者内容 sha256 的前 16 位；新文件写空；对不上抛 409，一个都不写 |

- 给别人用的：能力 `github`，别的插件要读这个仓库时用它，不用再填一遍 App。没填好或者连不上抛 `Trouble`，文字能直接给人看，`status` 是 GitHub 回的状态码，没有就是 0。

| 名字 | 作用 |
|---|---|
| `repo`、`branch`、`api` | 现在填的仓库、分支、接口地址 |
| `token()` | 至少还能用 5 分钟的令牌，**只能读**这个仓库的内容，不要写进日志 |
| `call(方法, 路径, body=None)` | 路径从仓库后面写起，例如 `/releases?per_page=10`，返回解好的 JSON。也只能读，要写用 `content` |

- 发出的事件：不发了时 `publish.returned(db, 哪篇, {位置: (内容, 改之前的版本)})`，要删的文件内容是 `None`。提交后还会发 `publish.queued`，叫醒自己的线程马上去发，每分钟的任务兜底。
- 往公共位置 `monitor.checks` 放了哪些一直发不出去，由告警插件来问。
- 会连 `publish_api`，也就是 GitHub 的接口。

## 设置

| 键 | 名字 | 默认 | 说明 |
|---|---|---|---|
| `publish_repo` | 网站仓库 | 空 | 写成 `名字/仓库`，空着就不发 |
| `publish_branch` | 提交分支 | 空 | 必填 |
| `publish_app` | GitHub App ID | 空 | |
| `publish_key` | GitHub App 的私钥 | 空 | 加密保存，不会显示 |
| `publish_author` | 提交作者 | 空 | 格式为 `名称 <邮箱>`；留空则使用 GitHub App |
| `publish_paths` | 读取的文件 | `content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*` | 多个用逗号分隔，星号不匹配子文件夹，要包含写作用到的。最后一样是收款码这类表单里的图，换之前要对照旧的 |
| `publish_api` | GitHub 的接口地址 | `https://api.github.com` | 通常无需修改 |

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `publish:manage` | 管理发布队列 | 站长 |

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /admin/publishing` | `publish:manage` | 还没发出去的，带定的时间，和在等哪一件 |
| `GET /admin/publishing/sent` | `publish:manage` | 最近发出去的 50 条，带提交的链接 |
| `POST /admin/publishing/check` | `publish:manage` | 连一次仓库试试，返回最新的提交和读得到几个文件，没成回 502 和原因 |
| `GET /admin/publishing/{jid}` | `publish:manage` | 和仓库里现在的差别 |
| `POST /admin/publishing/{jid}/again` | `publish:manage` | 马上再试一次 |
| `POST /admin/publishing/{jid}/when` | `publish:manage` | 改什么时候发，`at` 写 `null` 就是现在 |
| `POST /admin/publishing/{jid}/force` | `publish:manage` | 看过差别以后，覆盖仓库里的 |
| `POST /admin/publishing/{jid}/drop` | `publish:manage` | 不发了，文章放回草稿 |

## 数据表

表名是还没拆成插件时定的，沿用。

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `writing_copy` | 沿用，仓库里文章和资料的副本 | 只有站长写的文章，加密 |
| `writing_jobs` | 沿用，等着发的提交 | 没有，只有文章标题 |
| `writing_job_files` | 沿用，每个提交里的文件 | 只有站长写的文章，加密 |
| `publish_files` | 仓库里有哪些文件，只有名字和大小 | 没有 |
| `publish_sent` | 发出去的记录，留 200 条 | 没有，只有文章标题 |

## 停用和移除

没发出去的留在表里，重新装上会接着发。不再要了，先等队列发完，再删这五张表，仓库里的文章不受影响。

## 升级记录

### 0.2.9

后台的按钮、提示、报错和设置名换成软件里通行的说法，例如“看差别”改成“查看差异”。设置的键、存着的值和接口都没有变，不用重新填。

最低要求没有变，没有升级步骤，能直接退回 0.2.8。

### 0.2.8

MySQL、MariaDB 也能用了，在那上面提交也排着队写，先后不会乱。别的没有变。

要框架 0.1.25。没有升级步骤，能直接退回 0.2.7。

### 0.2.7

前端的写法换成 `blocks`，`publishPlugin({ menus })` 改成 `publishPlugin({ blocks })`，页面和地址不变。写明了库里哪几列是加密的，换主密钥前站点能自己核对，不用另外记。看排着队的改动时，引号里换了行的密码、折成几行的键名、用 `&a`、`*a` 引到别处的，也一样盖住。带上两张截图，插件管理 0.5.0 起在市场里看得到。页面上的时间按站点设的时区写（`host.zone`），站点没说就按设备的。

要框架 0.1.23，它不再认老写法。没有升级步骤。要退回 0.2.6，框架一起退到 0.1.22。

### 0.2.6

看排着队的改动时，密码换了写法（`Password`、全角、加引号的键）、写成好几行、写在花括号里、注释掉了，也一样盖住。正文里提到 `password:` 的不再盖。没有升级步骤，能直接退回 0.2.5。

### 0.2.5

写上了标签，简介换成好懂的一句，插件管理 0.3.2 起看得到。功能没变，没有升级步骤，能直接退回 0.2.4。

### 0.2.4

默认多读 `public/assets/image/posts/form/` 里的图，写作 0.2.8 换收款码时才能把旧的摆出来对照。自己写过 `publish_paths` 的，加上 `public/assets/image/posts/form/*`。升级后会重读一遍仓库，没变的不再下载。没有升级步骤，能直接退回 0.2.3。

### 0.2.3

后台有现成的发布页，装了插件管理的站点，装上就有。要框架 0.1.10。自己给 `vault` 的站点，升级时在 `site.toml` 加上“依赖”里写的替代。没有升级步骤，能直接退回 0.2.2。

### 0.2.2

后台能按名字找到它来安装。能力 `github` 的 `call` 也只能读了，要写用 `content`。改仓库、分支、App 和接口地址，要重新验证身份。要框架 0.1.5。没有升级步骤，能直接退回 0.2.1。

### 0.2.1

能力 `github` 的 `token()` 改成只给能读的令牌，要写走 `call`。没有升级步骤，能直接退回 0.2.0。

### 0.2.0

点发布以后在自己的线程里发，GitHub 很慢时不再挡住别的插件，关闭服务最多等 5 秒。能看发出去的记录，能试连接。多给一个能力 `github`。第一次读仓库改成六个一起读。能定时发布，图片能换能删，多读单页。多两张表 `publish_sent`、`publish_files`，`writing_jobs` 多一列 `at`，由 `kit.prepare()` 自己建。自己写过 `publish_paths` 的，加上 `content/pages/*.md`。能直接退回 0.1.0，先等队列发完：旧版不认得删除。

### 0.1.0

第一版，没有升级步骤。原来就有这三张表的站点直接接着用，`vault` 的钥匙没换就能读出排着队的。

## 动手改

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[怎么测](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [怎么发版](https://github.com/eavekit/eavekit/blob/main/docs/release.md)

许可证：[Apache-2.0](LICENSE)。
