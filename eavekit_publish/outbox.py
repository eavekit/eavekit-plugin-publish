"""发布到 GitHub。点发布先排进数据库里的队，后台再提交，连不上就过一会儿再试。

仓库里的文章和资料在数据库里留一份加密的副本，GitHub 打不开时照样能写。读的时候把还没发出去的
改动盖在副本上，所以点完发布马上看到的就是新的。
"""
import base64
import logging
import re
import threading
from collections.abc import Generator
from contextlib import contextmanager
from hashlib import sha256

from eavekit import Refuse
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .github import GitHub, Trouble, blob_id
from .store import Copy, Job, JobFile, now_ms

log = logging.getLogger("eavekit.publish")
RETRY = [1, 5, 30]  # 第几次没成，等几分钟再试；之后一直隔 30 分钟
MANY = 4  # 试了这么多次还不行就提醒
HEAD = ""  # 副本是仓库的哪一版，记在路径为空的那一行


def version(content: bytes | None) -> str:
    return "" if content is None else sha256(content).hexdigest()[:16]


def words(content: bytes | None) -> str:
    """给人看的，不是 UTF-8 的字符换成问号。"""
    return (content or b"").decode("utf-8", "replace")


class NotReady(Refuse):
    def __init__(self):
        super().__init__("还没从 GitHub 读到文章，过一分钟再来", 503)


class Changed(Refuse):
    def __init__(self):
        super().__init__("这份内容在别处改过了，先看看新的再存", 409)


class Broken(Refuse):
    def __init__(self):
        super().__init__("存着的内容解不开，撤掉它再重新发布", 500)


class Outbox:
    """能力 content，另外多出队列的几个动作。"""

    queued = True

    def __init__(self, kit):
        self.kit, self.busy, self._hub = kit, 0, (None, None)
        self.stopped, self._one = False, threading.Lock()
        self.unread, self.why = 0, ""  # 连着几次没读到仓库，为什么
        self.sound = False  # 副本都解得开。刚启动和碰到坏的以后，同步时会挨个查一遍

    def set(self, key: str):
        return self.kit.host.setting(f"publish_{key}")

    @property
    def on(self) -> bool:
        return bool(self.set("repo"))

    @property
    def vault(self):
        return self.kit.service("vault")

    @property
    def github(self) -> GitHub:
        """设置改了就重新连。"""
        now = tuple(self.set(k) for k in ("repo", "branch", "app", "key", "api", "author"))
        if self._hub[0] != now:
            if not all(now[:4]):
                raise Trouble("仓库、分支、App 编号和私钥要都填上")
            self._hub = now, GitHub(*now)
        return self._hub[1]

    def _mine(self, path: str) -> bool:
        """副本里只留文章和资料。星号不跨文件夹。"""
        return any(re.fullmatch(re.escape(p.strip()).replace(r"\*", "[^/]+"), path) for p in self.set("paths").split(","))

    @contextmanager
    def _db(self) -> Generator[Session]:
        """后台用的：顺利做完就提交，出错就丢掉。"""
        with self.kit.host.background() as db:
            yield db
            db.commit()

    def _seal(self, content: bytes) -> str:
        return self.vault.seal("publish.file", base64.b64encode(content).decode())

    def _open(self, sealed: str) -> bytes:
        try:
            return base64.b64decode(self.vault.open("publish.file", sealed))
        except ValueError:
            raise Broken from None

    def _kept(self, sealed: str) -> bytes:
        """仓库副本里的一个文件。解不开就当还没读到，下次同步会重取。"""
        try:
            return self._open(sealed)
        except Broken:
            self.sound = False
            raise NotReady from None

    def _now(self, db: Session, path: str) -> bytes | None:
        """副本里现在的，没有这个文件是 None。"""
        sealed = db.scalar(select(Copy.sealed).where(Copy.path == path))
        return None if sealed is None else self._kept(sealed)

    def _fine(self, sealed: str) -> bool:
        """只看解不解得开。"""
        try:
            self._open(sealed)
        except Broken:
            return False
        return True

    def _queued(self, sealed: str) -> bytes | None:
        """队列里的一个文件。解不开就先用副本里的，队列那边会提示撤掉它。"""
        try:
            return self._open(sealed)
        except Broken:
            return None

    # ---------- 给写作用的 ----------
    def all(self, db: Session, folder: str) -> dict[str, bytes]:
        if not db.get(Copy, HEAD):
            raise NotReady
        copies = select(Copy.path, Copy.sealed).where(Copy.path.startswith(f"{folder}/", autoescape=True))
        queued = select(JobFile.path, JobFile.sealed).where(JobFile.path.startswith(f"{folder}/", autoescape=True)).order_by(JobFile.job_id)
        out = {path: self._kept(sealed) for path, sealed in db.execute(copies)}
        for path, sealed in db.execute(queued):
            if (content := self._queued(sealed)) is not None:
                out[path] = content
        return dict(sorted(out.items()))

    def read(self, db: Session, path: str) -> bytes | None:
        if not db.get(Copy, HEAD):
            raise NotReady
        for sealed in db.scalars(select(JobFile.sealed).where(JobFile.path == path).order_by(JobFile.job_id.desc())):
            if (content := self._queued(sealed)) is not None:
                return content
        return self._now(db, path)

    def write(self, db: Session, files: dict[str, bytes], expect: dict[str, str], message: str, post: str = "") -> None:
        if db.get_bind().dialect.name == "postgresql":  # 排着队写，编号的先后才等于提交的先后
            db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("writing outbox", 0))))
        for path, old in expect.items():
            if version(self.read(db, path)) != old:
                raise Changed
        job = Job(title=message[:300], post=post)
        db.add(job)
        db.flush()
        db.add_all(JobFile(job_id=job.id, path=path, base=expect.get(path), sealed=self._seal(content)) for path, content in files.items())
        db.flush()
        self.kit.after(db, "publish.queued")  # 提交以后马上发一次，不用等下一分钟

    # ---------- 队列 ----------
    def waiting(self, db: Session) -> list[dict]:
        return [{"id": j.id, "title": j.title, "post": j.post, "state": "going" if j.id == self.busy else j.state, "error": j.error, "after": j.after}
                for j in db.scalars(select(Job).order_by(Job.id))]

    def _held(self, db: Session, jid: int) -> Job | None:
        """拿来改的，正在发的不给。"""
        job = db.get(Job, jid, with_for_update=True, populate_existing=True)
        return job if job and self.busy != jid else None

    def again(self, db: Session, jid: int) -> bool:
        job = self._held(db, jid)
        if job:
            job.after = 0
            self.kit.after(db, "publish.queued")
        return bool(job)

    def compare(self, db: Session, jid: int) -> tuple[list[tuple[str, str, str]], str]:
        """仓库里现在的和要发的。第二个值是仓库内容的指纹，覆盖时带回来，保证覆盖的就是看过的。"""
        out, seen = [], sha256()
        for f in db.scalars(select(JobFile).where(JobFile.job_id == jid, JobFile.base.is_not(None)).order_by(JobFile.id)):
            now = self._now(db, f.path)
            seen.update(version(now).encode())
            out.append((f.path, words(now), words(self._open(f.sealed))))
        return out, seen.hexdigest()[:16]

    def force(self, db: Session, jid: int, seen: str) -> bool:
        job = self._held(db, jid)
        if not job:
            return False
        if self.compare(db, jid)[1] != seen:
            raise Changed
        for f in db.scalars(select(JobFile).where(JobFile.job_id == jid, JobFile.base.is_not(None))):
            f.base = version(self._now(db, f.path))
        job.state, job.after, job.error = "wait", 0, ""
        self.kit.after(db, "publish.queued")
        return True

    def drop(self, db: Session, jid: int) -> tuple[str, dict[str, tuple[bytes, str | None]]] | None:
        """不发了。返回是哪篇文章，和里面的文件，好放回草稿。"""
        job = self._held(db, jid)
        if not job:
            return None
        try:
            files = {f.path: (self._open(f.sealed), f.base) for f in db.scalars(select(JobFile).where(JobFile.job_id == jid))}
        except Broken:  # 放不回草稿，但要能撤掉，不然一直堵着
            files = {}
        post = job.post
        self._gone(db, jid)
        return post, files

    @staticmethod
    def _gone(db: Session, jid: int) -> None:
        db.execute(delete(JobFile).where(JobFile.job_id == jid))  # SQLite 默认不管外键，自己来
        db.execute(delete(Job).where(Job.id == jid))

    def troubles(self, db: Session) -> dict[str, str]:
        found = {"publish read": f"读不到网站仓库：{self.why}"} if self.unread >= MANY else {}
        stuck = select(Job).where((Job.state == "clash") | (Job.tries >= MANY))
        return found | {f"publish {j.id}": f"“{j.title}”没发出去：{j.error}" for j in db.scalars(stuck)}

    # ---------- 后台每分钟做的 ----------
    def run(self) -> None:
        """连 GitHub 的时候不占数据库连接。停了马上又开时，上一轮可能还没完，等下一分钟再来。"""
        if self.on and self._one.acquire(blocking=False):
            try:
                self._run()
            finally:
                self._one.release()

    def _run(self) -> None:
        while not self.stopped and (job := self._take()):
            try:
                self._send(job)
            except Broken:
                self._mark(job, error="存着的内容解不开，撤掉它再重新发布")
            except Trouble as e:
                log.warning("没发到 GitHub，第 %s 次：%s", job.tries, e)
                self._mark(job, error=str(e))
            finally:
                self.busy = 0
        if self.stopped:
            return
        try:
            self._sync(self.github.head())
            self.unread, self.why = 0, ""
        except Trouble as e:
            self.unread, self.why = self.unread + 1, str(e)
            log.warning("没读到仓库：%s", e)

    def _take(self) -> Job | None:
        """取最早的一件。同一个文件前面还有没发完的就先等着，不能抢到前面去。"""
        with self._db() as db:
            ahead: set[str] = set()
            for job in db.scalars(select(Job).order_by(Job.id).with_for_update()):
                paths = set(db.scalars(select(JobFile.path).where(JobFile.job_id == job.id)))
                if job.state == "wait" and job.after <= now_ms() and not paths & ahead:
                    job.after = now_ms() + RETRY[min(job.tries, len(RETRY) - 1)] * 60_000
                    job.tries += 1
                    self.busy = job.id
                    db.flush()
                    db.expunge(job)  # 会话关了还要用
                    return job
                ahead |= paths

    def _mark(self, job: Job, **values) -> None:
        with self._db() as db:
            db.execute(update(Job).where(Job.id == job.id).values(**values))

    def _send(self, job: Job) -> None:
        with self._db() as db:
            rows = [(f.path, f.base, self._open(f.sealed)) for f in db.scalars(select(JobFile).where(JobFile.job_id == job.id).order_by(JobFile.id))]
        files = {path: content for path, _, content in rows}
        for _ in range(3):
            head = self.github.head()
            self._sync(head)
            if job.commit and self.github.landed(job.commit, head):  # 上次其实成了，只是没收到回应
                return self._done(job)
            try:
                with self._db() as db:
                    same = all(version(self._now(db, path)) == base for path, base, _ in rows if base is not None)
            except NotReady:  # 副本坏了，重取一遍再比
                continue
            if not same:
                return self._mark(job, state="clash", error="仓库里的也改过了")
            job.commit = self.github.commit(head, files, job.title)
            self._mark(job, commit=job.commit)
            if self.github.move(job.commit):
                return self._done(job, files)
        raise Trouble("仓库一直有新的提交进来")

    def _done(self, job: Job, files: dict[str, bytes] | None = None) -> None:
        with self._db() as db:
            if files:
                self._keep(db, {path: content for path, content in files.items() if self._mine(path)}, job.commit)
            self._gone(db, job.id)

    def _keep(self, db: Session, files: dict[str, bytes], head: str) -> None:
        for path, content in files.items():
            db.merge(Copy(path=path, blob=blob_id(content), sealed=self._seal(content)))
        db.merge(Copy(path=HEAD, blob=head, sealed=self.set("paths")))  # 按哪些位置读的也记着，改了要重读

    def _sync(self, head: str) -> None:
        """仓库有新的提交，就把变了的文件读回来。"""
        with self._db() as db:
            have = dict(db.execute(select(Copy.path, Copy.blob)).all())
            every = () if self.sound else db.execute(select(Copy.path, Copy.sealed).where(Copy.path != HEAD))
            paths = db.scalar(select(Copy.sealed).where(Copy.path == HEAD))
            bad = {path for path, sealed in every if not self._fine(sealed)}
        if have.pop(HEAD, None) == head and paths == self.set("paths") and not bad:
            self.sound = True
            return
        want = {path: blob for path, blob in self.github.files(head).items() if self._mine(path)}
        fresh = {path: self.github.blob(blob) for path, blob in want.items() if have.get(path) != blob or path in bad}
        with self._db() as db:
            db.execute(delete(Copy).where(Copy.path.in_(have.keys() - want.keys())))
            self._keep(db, fresh, head)
        self.sound = True
