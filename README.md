<img src="docs/banner.svg" width="100%" alt="发布：断线了也不怕，接着送">

# 发布

简体中文 | [English](README.en.md)

[![版本](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-publish?label=%E7%89%88%E6%9C%AC)](https://github.com/eavekit/eavekit-plugin-publish/releases/latest)
[![测试](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-publish/check.yml?event=pull_request&label=%E6%B5%8B%E8%AF%95)](https://github.com/eavekit/eavekit-plugin-publish/actions/workflows/check.yml)
[![框架](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-publish%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=%E6%A1%86%E6%9E%B6&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-publish%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![许可证](https://img.shields.io/github/license/eavekit/eavekit-plugin-publish?label=%E8%AE%B8%E5%8F%AF%E8%AF%81)](LICENSE)

将发布的内容提交到 GitHub，失败时自动重试。

## 做什么

- 点击发布后立即加入队列，网络中断时间隔 1、5、30 分钟重试。
- 支持定时发布，发布前可以查看、修改时间和取消，最多延迟一分钟。
- 每次发布为一个提交，文章和图片一起提交，不会强制推送。
- 同一个文件在仓库中也被修改时暂停发布，查看差异后选择覆盖或放回草稿。
- 无法连接 GitHub 时仍可写作，仓库中的文章在数据库中保留加密副本。
- 保留最近 200 条发布记录，点击可打开对应的提交。
- 界面支持简体中文和英文。

不支持：生成网站和上线、合并请求、GitHub 以外的平台。

## 安装和开关

需要协议 0.1、框架 0.1.32，支持 SQLite、PostgreSQL、MySQL 和 MariaDB，创建插件时无需参数。

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Writing(), Publish()])
```

1. 在 GitHub 上创建一个 App，只授予内容读写（Contents）权限，只安装到网站仓库。
2. 填写 `publish_repo`、`publish_branch`、`publish_app` 和 `publish_key`，缺少任何一项都不会发布，填写完整后立即生效。
3. 在后台测试连接，失败时显示原因。

安装了插件管理的站点，在后台安装后即可使用。自行接入页面时：

```js
import publish from 'eavekit-publish-web/page.js'
```

将 `publish(host)` 放进 `createKit` 的 `plugins`。

`publish_repo` 留空时停用发布，写作改用本机文件夹。更换仓库前需要等待队列发布完毕，否则队列中的内容会发布到新仓库。

停用：等待队列发布完毕，从清单中移除插件，然后重启。

## 依赖

- 要一起装：[安全防护](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x。站点自行提供 `vault` 时，在 `site.toml` 中写明替代，否则启动时报错，报错中有写法：

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- 必需：能力 `vault`，由站点或其他插件提供。`seal(用途, 文字)` 加密，`open(用途, 密文)` 解密，无法解密时抛出 `ValueError`。用途为 `publish.file`。
- 提供给其他插件：能力 `content`，由写作插件使用。

| 名称 | 作用 |
|---|---|
| `on` | 是否已填写仓库 |
| `queued` | 始终为真，写入的内容需要排队 |
| `timed` | 始终为真，`write` 支持 `at` |
| `all(db, 文件夹)` | 返回 `{位置: 内容}`，包含尚未发布的修改 |
| `read(db, 位置)` | 读取一个文件，不存在时返回 `None` |
| `listing(db, 文件夹)` | 返回 `{位置: {size, version, waiting}}`，包含子文件夹中的文件，不读取内容。`waiting` 表示尚未发布 |
| `write(db, 文件, 改之前的版本, 说明, 哪篇="", at=None)` | 将一个提交加入队列，`at` 为定时发布的毫秒时间。内容为 `None` 时删除该文件。版本使用 `listing` 返回的值，或内容 sha256 的前 16 位，新文件填写空字符串；版本不一致时抛出 409，不写入任何文件 |

- 提供给其他插件：能力 `github`，需要读取该仓库的插件可以使用，无需再次填写 App。未填写完整或无法连接时抛出 `Trouble`，其文字可以直接显示给用户，`status` 为 GitHub 返回的状态码，没有时为 0。

| 名称 | 作用 |
|---|---|
| `repo`、`branch`、`api` | 当前填写的仓库、分支和接口地址 |
| `token()` | 返回至少 5 分钟内有效的令牌，**只能读取**该仓库的内容，不要写入日志 |
| `call(方法, 路径, body=None)` | 路径从仓库之后写起，例如 `/releases?per_page=10`，返回解析后的 JSON。只能读取，写入请使用 `content` |

- 发送的事件：取消发布时发送 `publish.returned(db, 哪篇, {位置: (内容, 改之前的版本)})`，需要删除的文件内容为 `None`。提交后发送 `publish.queued`，唤醒发布线程立即处理，每分钟的定时任务作为补充。
- 提供给其他插件：持续发布失败时，在 `monitor.checks` 中报告，由告警插件读取。
- 外部连接：连接 `publish_api`，即 GitHub 的接口。

## 设置

| 键 | 名称 | 默认 | 说明 |
|---|---|---|---|
| `publish_repo` | 网站仓库 | 空 | 格式为 `名称/仓库`，留空则不发布 |
| `publish_branch` | 提交分支 | 空 | 必填 |
| `publish_app` | GitHub App ID | 空 | |
| `publish_key` | GitHub App 私钥 | 空 | 加密保存 |
| `publish_author` | 提交作者 | 空 | 格式为 `名称 <邮箱>`；留空则使用 GitHub App |
| `publish_paths` | 读取的文件 | `content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*` | 多个用逗号分隔，星号不匹配子文件夹，需要包含写作用到的文件。最后一项为收款码等表单中的图片，更换前需要与旧图对照 |
| `publish_api` | GitHub 的接口地址 | `https://api.github.com` | 通常无需修改 |

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `publish:manage` | 管理发布队列 | 站长 |

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /admin/publishing` | `publish:manage` | 列出尚未发布的提交、定时时间和正在等待的提交 |
| `GET /admin/publishing/sent` | `publish:manage` | 列出最近 50 条发布记录和提交链接 |
| `POST /admin/publishing/check` | `publish:manage` | 测试仓库连接，返回最新的提交和可读取的文件数，失败时返回 502 和原因 |
| `GET /admin/publishing/{jid}` | `publish:manage` | 查看与仓库当前内容的差异 |
| `POST /admin/publishing/{jid}/again` | `publish:manage` | 立即重试 |
| `POST /admin/publishing/{jid}/when` | `publish:manage` | 修改发布时间，`at` 为 `null` 时立即发布 |
| `POST /admin/publishing/{jid}/force` | `publish:manage` | 查看差异后覆盖仓库中的内容 |
| `POST /admin/publishing/{jid}/drop` | `publish:manage` | 取消发布，文章放回草稿 |

## 数据表

部分表名在拆分为插件之前确定，继续沿用。

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `writing_copy` | 沿用，仓库中文章和资料的副本 | 只有站长写的文章，已加密 |
| `writing_jobs` | 沿用，等待发布的提交 | 没有，只有文章标题 |
| `writing_job_files` | 沿用，每个提交中的文件 | 只有站长写的文章，已加密 |
| `publish_files` | 仓库中的文件列表，只有名称和大小 | 没有 |
| `publish_sent` | 发布记录，保留 200 条 | 没有，只有文章标题 |

## 停用和移除

停用后，未发布的内容保留在数据表中，重新安装后继续发布。不再使用时，先等待队列发布完毕，再删除这五张表，仓库中的文章不受影响。

## 升级记录

### 0.2.10

各版本的更新内容、升级方法和能否回退，见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[测试方法](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [发版方法](https://github.com/eavekit/eavekit/blob/main/docs/release.md)

## 许可证

[Apache-2.0](LICENSE)
