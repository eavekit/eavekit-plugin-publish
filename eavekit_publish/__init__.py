"""发布：点发布先排队，后台再提交到 GitHub。提供能力 content 和 github。声明和接线放这里。"""

from eavekit import Permission, Plugin, Setting, Task

from .api import build
from .outbox import Door, Outbox
from .store import Base
from .text import T


class Publish(Plugin):
    name = "publish"
    title = "发布"
    tags = ("内容", "网站")
    protocol = "0.1"
    version = "0.2.10"
    project = "eavekit/eavekit-plugin-publish"
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault",)
    provides = ("content", "github")
    metadata = Base.metadata
    sealed = (("writing_copy", "sealed", "publish.file"), ("writing_job_files", "sealed", "publish.file"))  # writing_copy 里 path 是空的那一行存的是管哪些文件，没有加密
    permissions = (Permission("publish:manage", T("perm.manage"), T("group")),)
    settings = (
        Setting("publish_repo", T("set.repo"), "", T("set.repo.help"), careful=True),
        Setting("publish_branch", T("set.branch"), "", T("set.branch.help"), careful=True),
        Setting("publish_app", T("set.app"), "", careful=True),
        Setting("publish_key", T("set.key"), "", T("set.key.help"), secret=True, careful=True),
        Setting("publish_author", T("set.author"), "", T("set.author.help")),
        Setting("publish_paths", T("set.paths"), "content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*", T("set.paths.help")),
        Setting("publish_api", T("set.api"), "https://api.github.com", T("set.api.help"), careful=True),
    )
    tasks = (Task("发布到 GitHub", "send", 1, title=T("task.send")),)
    emits = ("publish.returned", "publish.queued")
    slots = {"monitor.checks": "troubles"}
    after = {"publish.queued": "wake"}

    def setup(self, kit):
        self.kit, self.outbox = kit, Outbox(kit)
        kit.provide("content", self.outbox)
        kit.provide("github", Door(self.outbox))

    def start(self):
        self.outbox.start()

    def stop(self):
        self.outbox.stop()

    def wake(self, db):
        self.outbox.wake()

    def send(self, db):
        self.kit.host.release(db)  # 连 GitHub 可能很慢，先把数据库连接还掉
        self.outbox.run()

    def troubles(self, db):
        return self.outbox.troubles(db)

    def routers(self):
        return [build(self.kit, self.outbox)]
