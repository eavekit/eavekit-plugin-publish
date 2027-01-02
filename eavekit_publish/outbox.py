"""发布到 GitHub。点发布先排进数据库里的队，后台再提交，连不上就过一会儿再试。

仓库里的文章和资料在数据库里留一份加密的副本，GitHub 打不开时照样能写。读的时候把还没发出去的
改动盖在副本上，所以点完发布马上看到的就是新的。
"""
import base64
import logging
import re
import threading
from collections.abc import Generator, Iterable
from contextlib import contextmanager, suppress
from hashlib import sha256

from eavekit import Refuse, sql
from sqlalchemy import bindparam, delete, insert, select, update
from sqlalchemy.orm import Session

from .github import GitHub, Trouble, blob_id
from .store import Copy, File, Job, JobFile, Sent, now_ms
from .text import T, again, told

log = logging.getLogger("eavekit.publish")
RETRY = [1, 5, 30]  # 第几次没成，等几分钟再试；之后一直隔 30 分钟
MANY = 4  # 试了这么多次还不行就提醒
KEEP = 200  # 发出去的记录留几条
YEAR = 366 * 86_400_000
GIT = "git:"  # 图片这类没留副本的，版本用 git 的内容编号
HEAD = ""  # 副本是仓库的哪一版，记在路径为空的那一行


def version(content: bytes | None) -> str:
    return "" if content is None else sha256(content).hexdigest()[:16]


def short(blob: str) -> str:
    return GIT + blob[:12]


def clock(at: int | None) -> int | None:
    """定的时间行不行。"""
    if at is not None and not now_ms() < at <= now_ms() + YEAR:
        raise Refuse(T("when"), 422)
    return at


def why(text: str) -> dict:
    """没发出去的原因：存的是中文，其他语言放在旁边。"""
    return {"error": text[:200], "said": told(text)}


def words(content: bytes | None) -> str:
    """给人看的，不是 UTF-8 的字符换成问号。"""
    return (content or b"").decode("utf-8", "replace")


class NotReady(Refuse):
    def __init__(self):
        super().__init__(T("wait"), 503)


class Changed(Refuse):
    def __init__(self):
        super().__init__(T("changed"), 409)


class Broken(Refuse):
    def __init__(self):
        super().__init__(T("broken"), 500)


class Door:
    """能力 github：别的插件用同一个 App 读这个仓库。每次现取设置，没填好就抛 Trouble。"""
    def __init__(self, outbox):
        self._outbox = outbox

    @property
    def repo(self) -> str:
        return self._outbox.set("repo")

    @property
    def branch(self) -> str:
        return self._outbox.set("branch")

    @property
    def api(self) -> str:
        return self._outbox.set("api").rstrip("/")

    def token(self) -> str:
        return self._outbox.github.token()

    def call(self, method: str, path: str, body: dict | None = None) -> dict | list:
        return self._outbox.github.call(method, path, body)


class Outbox:
    """能力 content，另外多出队列的几个动作。"""

    queued = True
    timed = True  # write 认得 at

    def __init__(self, kit):
        self.kit, self.busy, self._hub = kit, 0, (None, None)
        self.stopped, self._one = False, threading.Lock()
        self._bell: threading.Event | None = None  # 自己的线程等着它响
        self._worker: threading.Thread | None = None
        self.unread, self.why = 0, ""  # 连着几次没读到仓库，为什么
        self.sound = False  # 副本都解得开。刚启动和碰到坏的以后，同步时会挨个查一遍

    # ---------- 自己的线程 ----------
    def start(self) -> None:
        """点了发布马上发，放在自己的线程里：连 GitHub 可能很久，不能挡着别的插件。"""
        self.stopped, self._bell = False, threading.Event()
        self._worker = threading.Thread(target=self._wait, args=(self._bell,), name="eavekit-publish", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        """正在发的那件发完就停，剩下的留在队列里。最多等 5 秒：发到一半断了也不要紧，下次会先查成了没有。"""
        self.stopped, bell, self._bell = True, self._bell, None
        if bell:
            bell.set()
            self._worker.join(5)

    def wake(self) -> None:
        """叫醒它就回来。没有启动时等每分钟的任务。"""
        if bell := self._bell:
            bell.set()

    def _wait(self, bell: threading.Event) -> None:
        while bell.wait() and bell is self._bell:
            bell.clear()
            try:
                self.run(wait=True)
            except Exception:  # 线程不能死，每分钟的任务会再来
                log.exception("发布出错")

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
                raise Trouble(T("unset"))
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

    def _queued(self, rows) -> dict[str, bytes | None]:
        """队列里的文件，后来的盖住先来的，None 是要删掉。解不开的先不算，队列那边会提示撤掉它。"""
        out = {}
        for path, sealed in rows:
            with suppress(Broken):
                out[path] = self._open(sealed) if sealed else None
        return out

    @property
    def _scope(self) -> str:
        """按哪些位置读的，和副本里有什么。对不上就重读一遍，没变的不会再下载。"""
        return f"{self.set('paths')}\n文件名"  # i18n: 存下来的值

    # ---------- 给写作用的 ----------
    def all(self, db: Session, folder: str) -> dict[str, bytes]:
        if not db.get(Copy, HEAD):
            raise NotReady
        copies = select(Copy.path, Copy.sealed).where(Copy.path.startswith(f"{folder}/", autoescape=True))
        out = {path: self._kept(sealed) for path, sealed in db.execute(copies)} | self._queued(db.execute(self._under(folder)))
        return {path: content for path, content in sorted(out.items()) if content is not None}

    @staticmethod
    def _under(folder: str):
        return select(JobFile.path, JobFile.sealed).where(JobFile.path.startswith(f"{folder}/", autoescape=True)).order_by(JobFile.job_id)

    def listing(self, db: Session, folder: str) -> dict[str, dict]:
        """文件夹里有哪些文件，连同更里面的，不读内容。version 拿去给 write 的 expect 用。"""
        if db.scalar(select(Copy.sealed).where(Copy.path == HEAD)) != self._scope:
            raise NotReady
        kept = select(File).where(File.path.startswith(f"{folder}/", autoescape=True))
        out = {f.path: {"size": f.size, "version": short(f.blob), "waiting": False} for f in db.scalars(kept)}
        for path, content in self._queued(db.execute(self._under(folder))).items():
            out.pop(path, None)
            if content is not None:
                out[path] = {"size": len(content), "version": short(blob_id(content)), "waiting": True}
        return dict(sorted(out.items()))

    def read(self, db: Session, path: str) -> bytes | None:
        if not db.get(Copy, HEAD):
            raise NotReady
        queued = self._queued(self._waiting_for(db, path))
        return queued[path] if queued else self._now(db, path)

    @staticmethod
    def _waiting_for(db: Session, path: str):
        return db.execute(select(JobFile.path, JobFile.sealed).where(JobFile.path == path).order_by(JobFile.job_id))

    def _there(self, db: Session, path: str, like: str) -> str:
        """仓库里现在的版本，写法跟着 like。"""
        if like.startswith(GIT):
            return short(db.scalar(select(File.blob).where(File.path == path)) or "")
        return version(self._now(db, path))

    def _latest(self, db: Session, path: str, like: str) -> str:
        """算上还没发出去的。"""
        if like.startswith(GIT):
            queued = self._queued(self._waiting_for(db, path))
            return self._there(db, path, like) if not queued else short("" if queued[path] is None else blob_id(queued[path]))
        return version(self.read(db, path))

    def write(self, db: Session, files: dict[str, bytes | None], expect: dict[str, str], message: str, post: str = "", at: int | None = None) -> None:
        """排一个提交。内容是 None 就删掉这个文件，at 是定好什么时候发。"""
        sql.lock(db, "writing outbox")  # 排着队写，编号的先后才等于提交的先后
        for path, old in expect.items():
            if self._latest(db, path, old) != old:
                raise Changed
        job = Job(title=message[:300], named=told(message), post=post, at=clock(at), after=at or 0)
        db.add(job)
        db.flush()
        db.add_all(JobFile(job_id=job.id, path=path, base=expect.get(path), sealed="" if content is None else self._seal(content))
                   for path, content in files.items())
        db.flush()
        self.kit.after(db, "publish.queued")  # 提交以后马上发一次，不用等下一分钟

    # ---------- 队列 ----------
    def waiting(self, db: Session) -> list[dict]:
        """state：wait 在排，later 定的时间还没到，going 正在发，clash 等人决定。behind 是前面有同一个文件没发完的那件。"""
        paths, last, out = {}, {}, []
        for jid, path in db.execute(select(JobFile.job_id, JobFile.path)):
            paths.setdefault(jid, []).append(path)
        for j in db.scalars(select(Job).order_by(Job.id)):
            state = "going" if j.id == self.busy else "later" if j.state == "wait" and not j.tries and (j.at or 0) > now_ms() else j.state
            mine = paths.get(j.id, [])
            out.append({"id": j.id, "title": again(j.title, j.named), "post": j.post, "state": state, "error": again(j.error, j.said), "after": j.after, "at": j.at,
                        "behind": max((last[p] for p in mine if p in last), default=None)})
            last |= dict.fromkeys(mine, j.id)
        return out

    def sent(self, db: Session) -> list[dict]:
        """最近发出去的，新的在前。GitHub 上能点开看的带链接。"""
        web = f"https://github.com/{self.set('repo')}/commit/" if self.set("api").rstrip("/") == "https://api.github.com" else ""
        return [{"id": s.id, "title": again(s.title, s.named), "post": s.post, "commit": s.commit, "at": s.at, "url": web and web + s.commit}
                for s in db.scalars(select(Sent).order_by(Sent.id.desc()).limit(50))]

    def check(self) -> dict:
        """现在就连一次仓库。不写东西，也不看能不能写。"""
        if not self.on:
            raise Refuse(T("norepo"), 422)
        try:
            head = self.github.head()
            count = sum(map(self._mine, self.github.files(head)))
        except Trouble as e:
            raise Refuse(e.args[0], 502) from None
        return {"head": head, "files": count}

    def _held(self, db: Session, jid: int) -> Job | None:
        """拿来改的，正在发的不给。"""
        job = db.get(Job, jid, with_for_update=True, populate_existing=True)
        return job if job and self.busy != jid else None

    def again(self, db: Session, jid: int) -> bool:
        job = self._held(db, jid)
        if job:
            job.after, job.at = 0, None
            self.kit.after(db, "publish.queued")
        return bool(job)

    def when(self, db: Session, jid: int, at: int | None) -> bool:
        """改什么时候发，None 就是现在。"""
        job = self._held(db, jid)
        if not job or job.state != "wait":
            return False
        job.at, job.after, job.tries, job.error, job.said = clock(at), at or 0, 0, "", None
        self.kit.after(db, "publish.queued")
        return True

    def compare(self, db: Session, jid: int) -> tuple[list[tuple[str, str, str]], str]:
        """仓库里现在的和要发的。第二个值是仓库内容的指纹，覆盖时带回来，保证覆盖的就是看过的。"""
        out, seen = [], sha256()
        for f in db.scalars(select(JobFile).where(JobFile.job_id == jid, JobFile.base.is_not(None)).order_by(JobFile.id)):
            seen.update(self._there(db, f.path, f.base).encode())
            new = self._open(f.sealed) if f.sealed else None
            if f.base.startswith(GIT):  # 图片，只说大小
                size = db.scalar(select(File.size).where(File.path == f.path))
                out.append((f.path, "" if size is None else T("bytes", n=size), "" if new is None else T("bytes", n=len(new))))
            else:
                out.append((f.path, words(self._now(db, f.path)), words(new)))
        return out, seen.hexdigest()[:16]

    def force(self, db: Session, jid: int, seen: str) -> bool:
        job = self._held(db, jid)
        if not job:
            return False
        if self.compare(db, jid)[1] != seen:
            raise Changed
        for f in db.scalars(select(JobFile).where(JobFile.job_id == jid, JobFile.base.is_not(None))):
            f.base = self._there(db, f.path, f.base)
        job.state, job.after, job.at, job.error, job.said = "wait", 0, None, "", None
        self.kit.after(db, "publish.queued")
        return True

    def drop(self, db: Session, jid: int) -> tuple[str, dict[str, tuple[bytes | None, str | None]]] | None:
        """不发了。返回是哪篇文章，和里面的文件，好放回草稿。"""
        job = self._held(db, jid)
        if not job:
            return None
        try:
            files = {f.path: (self._open(f.sealed) if f.sealed else None, f.base) for f in db.scalars(select(JobFile).where(JobFile.job_id == jid))}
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
        found = {"publish read": T("check.read", why=self.why)} if self.unread >= MANY else {}
        stuck = select(Job).where((Job.state == "clash") | (Job.tries >= MANY))
        return found | {f"publish {j.id}": T("check.job", title=again(j.title, j.named), why=again(j.error, j.said)) for j in db.scalars(stuck)}

    # ---------- 后台每分钟做的 ----------
    def run(self, wait: bool = False) -> None:
        """连 GitHub 的时候不占数据库连接。别处正在发时，每分钟的任务不等，自己的线程等它发完再看一遍。"""
        if self.on and self._one.acquire(blocking=wait):
            try:
                self._run()
            finally:
                self._one.release()

    def _run(self) -> None:
        while not self.stopped and (job := self._take()):
            try:
                self._send(job)
            except Broken:
                self._mark(job, **why(T("broken")))
            except Trouble as e:
                log.warning("没发到 GitHub，第 %s 次：%s", job.tries, e)
                self._mark(job, **why(e.args[0]))
            finally:
                self.busy = 0
        if self.stopped:
            return
        try:
            self._sync(self.github.head())
            self.unread, self.why = 0, ""
        except Trouble as e:
            self.unread, self.why = self.unread + 1, e.args[0]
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
            rows = [(f.path, f.base, self._open(f.sealed) if f.sealed else None)
                    for f in db.scalars(select(JobFile).where(JobFile.job_id == job.id).order_by(JobFile.id))]
        for _ in range(3):
            head = self.github.head()
            self._sync(head)
            if job.commit and self.github.landed(job.commit, head):  # 上次其实成了，只是没收到回应
                return self._done(job)
            try:
                with self._db() as db:
                    same = all(self._there(db, path, base) == base for path, base, _ in rows if base is not None)
                    there = set(db.scalars(select(File.path).where(File.path.in_([path for path, _, _ in rows]))))
            except NotReady:  # 副本坏了，重取一遍再比
                continue
            if not same:
                return self._mark(job, state="clash", **why(T("clash")))
            files = {path: content for path, _, content in rows if content is not None or path in there}
            if not files:  # 要删的都已经不在了
                job.commit = head
                return self._done(job)
            job.commit = self.github.commit(head, files, job.title)
            self._mark(job, commit=job.commit)
            if self.github.move(job.commit):
                return self._done(job, files)
        raise Trouble(T("busy"))

    def _done(self, job: Job, files: dict[str, bytes | None] | None = None) -> None:
        with self._db() as db:
            if files:
                new = {path: content for path, content in files.items() if content is not None}
                self._names(db, files.keys() - new.keys(), {path: (blob_id(content), len(content)) for path, content in new.items()})
                db.execute(delete(Copy).where(Copy.path.in_(files.keys() - new.keys())))
                self._keep(db, {path: content for path, content in new.items() if self._mine(path)}, job.commit)
            self._gone(db, job.id)
            db.add(Sent(title=job.title, named=job.named, post=job.post, commit=job.commit))
            db.flush()
            last = db.scalar(select(Sent.id).order_by(Sent.id.desc()).offset(KEEP).limit(1))
            db.execute(delete(Sent).where(Sent.id <= (last or 0)))

    def _keep(self, db: Session, files: dict[str, bytes], head: str) -> None:
        for path, content in files.items():
            db.merge(Copy(path=path, blob=blob_id(content), sealed=self._seal(content)))
        db.merge(Copy(path=HEAD, blob=head, sealed=self._scope))

    @staticmethod
    def _names(db: Session, gone: Iterable[str], new: dict[str, tuple[str, int]]) -> None:
        """记下仓库里多了、少了哪些文件。"""
        if old := [{"old": path} for path in {*gone, *new}]:
            db.execute(delete(File.__table__).where(File.__table__.c.path == bindparam("old")), old)
        if new:
            db.execute(insert(File), [{"path": path, "blob": blob, "size": size} for path, (blob, size) in new.items()])

    def _sync(self, head: str) -> None:
        """仓库有新的提交，就把变了的文件读回来。"""
        with self._db() as db:
            have = dict(db.execute(select(Copy.path, Copy.blob)).all())
            every = () if self.sound else db.execute(select(Copy.path, Copy.sealed).where(Copy.path != HEAD))
            paths = db.scalar(select(Copy.sealed).where(Copy.path == HEAD))
            names = {f.path: (f.blob, f.size) for f in db.scalars(select(File))} if have.get(HEAD) != head or paths != self._scope else {}
            bad = {path for path, sealed in every if not self._fine(sealed)}
        if have.pop(HEAD, None) == head and paths == self._scope and not bad:
            self.sound = True
            return
        every = self.github.files(head)
        want = {path: blob for path, (blob, _) in every.items() if self._mine(path)}
        ask = {path: blob for path, blob in want.items() if have.get(path) != blob or path in bad}
        got = self.github.blobs(set(ask.values()))
        fresh = {path: got[blob] for path, blob in ask.items()}
        with self._db() as db:
            db.execute(delete(Copy).where(Copy.path.in_(have.keys() - want.keys())))
            self._names(db, names.keys() - every.keys(), {path: f for path, f in every.items() if names.get(path) != f})
            self._keep(db, fresh, head)
        self.sound = True
