"""发布：点发布先排队，后台再提交到 GitHub。提供能力 content 和 github。声明和接线放这里。"""

from eavekit import Permission, Plugin, Setting, Task

from .api import build
from .outbox import Door, Outbox
from .store import Base


class Publish(Plugin):
    name = "publish"
    title = "发布"
    tags = ("内容", "网站")
    protocol = "0.1"
    version = "0.2.9"
    project = "eavekit/eavekit-plugin-publish"
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault",)
    provides = ("content", "github")
    metadata = Base.metadata
    sealed = (("writing_copy", "sealed", "publish.file"), ("writing_job_files", "sealed", "publish.file"))  # writing_copy 里 path 是空的那一行存的是管哪些文件，没有加密
    permissions = (Permission("publish:manage", "管理发布队列", "写作"),)
    settings = (
        Setting("publish_repo", "网站仓库", "", "格式为“所有者/仓库”；留空则不发布", careful=True),
        Setting("publish_branch", "提交分支", "", "必填", careful=True),
        Setting("publish_app", "GitHub App ID", "", careful=True),
        Setting("publish_key", "GitHub App 的私钥", "", "加密保存，不会显示", secret=True, careful=True),
        Setting("publish_author", "提交作者", "", "格式为“名称 <邮箱>”；留空则使用 GitHub App"),
        Setting("publish_paths", "读取的文件", "content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*", "多个用逗号分隔，星号不匹配子文件夹"),
        Setting("publish_api", "GitHub 的接口地址", "https://api.github.com", "通常无需修改", careful=True),
    )
    tasks = (Task("发布到 GitHub", "send", 1),)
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
