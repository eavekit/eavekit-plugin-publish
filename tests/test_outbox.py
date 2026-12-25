"""发布到 GitHub 的队列。对面是假的 GitHub，断线、丢回应、别人抢先提交都演一遍。"""
import base64

import pytest
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric import ec
from eavekit import Refuse
from fakehub import KEY, FakeHub
from sqlalchemy import select, update

from eavekit_publish.outbox import version
from eavekit_publish.store import Copy, Job, JobFile

POST, LINKS = "content/posts/建站公告.md", "data/links.yml"
OPEN = "---\ntitle: 建站公告\n---\n正文\n".encode()


@pytest.fixture
def hub():
    with FakeHub({POST: OPEN, LINKS: b"- name: a\n", "public/big.bin": b"\xff\xfe", "content/about.md": b"x"}) as it:
        yield it
        it.shutdown()


class Desk:
    """像写作那样用能力 content，再加几个看结果的动作。"""

    def __init__(self, kit, site, client, hub):
        self.kit, self.site, self.client, self.hub = kit, site, client, hub
        self.box = kit.service("content")
        client.headers["x-can"] = "publish:manage"

    def read(self, path=POST):
        with self.site.session() as db:
            return self.box.read(db, path)

    def write(self, text, path=POST, message="改了", expect=None, post="p1", more=None):
        with self.site.session() as db:
            old = version(self.box.read(db, path)) if expect is None else expect
            self.box.write(db, {path: text.encode(), **(more or {})}, {path: old}, message, post)
            db.commit()

    def queue(self):
        return self.client.get("/admin/publishing").json()["items"]

    def later(self):
        """假装过了很久，再发一轮。"""
        with self.site.session() as db:
            db.execute(update(Job).values(after=0))
            db.commit()
        self.box.run()

    def said(self):
        return [c["message"] for c in self.hub.history()]


@pytest.fixture
def fresh(kit, site, client, hub):
    site.stored |= hub.settings()
    kit.plugins[1].after = {}  # 提交后不自动发，由测试决定什么时候发
    return Desk(kit, site, client, hub)


@pytest.fixture
def desk(fresh):
    fresh.box.run()
    return fresh


def test_not_ready_until_first_read(fresh):
    fresh.hub.down = True
    fresh.box.run()
    with pytest.raises(Refuse, match="还没从 GitHub 读到"):
        fresh.read()
    fresh.hub.down = False
    fresh.box.run()
    with fresh.site.session() as db:
        assert fresh.box.all(db, "content/posts") == {POST: OPEN}


def test_goes_through_the_queue(desk):
    desk.write("新的")
    assert desk.hub.file(POST) == OPEN and desk.queue()[0]["state"] == "wait"
    assert desk.read() == "新的".encode()  # 还没发出去，读到的已经是新的
    desk.box.run()
    assert desk.hub.file(POST) == "新的".encode() == desk.read() and desk.queue() == []
    top = desk.hub.history()[0]
    assert top["message"] == "改了" and top["author"] == {"name": "作者", "email": "me@example.com"}
    calls = len(desk.hub.calls)
    desk.box.run()
    assert len(desk.hub.calls) == calls + 1  # 没有新东西就只问一句


def test_sent_right_after_commit(kit, site, client, hub):
    site.stored |= hub.settings()
    desk = Desk(kit, site, client, hub)
    desk.box.run()
    desk.write("马上")
    kit.settle()
    assert hub.file(POST) == "马上".encode() and desk.queue() == []


def test_many_files_in_one_commit(desk):
    desk.write("带图", more={"public/a.png": b"\x89PNG\xff"})
    desk.box.run()
    assert desk.hub.file("public/a.png") == b"\x89PNG\xff" and desk.hub.file("public/big.bin") == b"\xff\xfe" and len(desk.said()) == 2
    with desk.site.session() as db:
        assert set(db.scalars(select(Copy.path))) == {"", POST, LINKS}  # 副本里只留文章和资料


def test_offline_keeps_working_and_retries(desk):
    desk.hub.down = True
    desk.write("一", message="一")
    desk.box.run()
    job = desk.queue()[0]
    assert job["state"] == "wait" and job["error"] == "连不上 GitHub"
    desk.write("二", message="二")  # 断着网接着改、接着发
    desk.hub.down = False
    desk.box.run()  # 第一件还没到再试的时间，后面同一个文件的不能抢到前面
    assert desk.said() == ["开头"]
    desk.later()
    assert desk.said() == ["二", "一", "开头"] and desk.queue() == []


def test_lost_reply_does_not_publish_twice(desk):
    desk.hub.lose = 1
    desk.write("只发一遍", message="只发一遍")
    desk.box.run()
    assert len(desk.said()) == 2 and len(desk.queue()) == 1
    desk.hub.push({"README.md": b"x"})  # 中间别人又提交了，也认得出来
    desk.later()
    assert desk.said() == ["电脑上改的", "只发一遍", "开头"] and desk.queue() == []


def test_other_push_in_between(desk):
    desk.hub.push_before_move = {"README.md": b"new"}
    desk.write("赶巧")
    desk.box.run()
    assert desk.hub.file("README.md") == b"new" and desk.hub.file(POST) == "赶巧".encode() and desk.queue() == []


def clash(desk):
    desk.hub.push_before_move = {POST: OPEN + "电脑上改的\n".encode()}
    desk.write("我改的\n")
    desk.box.run()
    job = desk.queue()[0]
    assert job["state"] == "clash" and "电脑上改的" in desk.hub.file(POST).decode()
    return f"/admin/publishing/{job['id']}"


def test_same_file_changed_then_overwrite(desk):
    url = clash(desk)
    desk.later()
    assert "电脑上改的" in desk.hub.file(POST).decode()  # 不会自己覆盖
    with desk.site.session() as db:
        found = dict(desk.kit.slot("monitor.checks", db))["publish"]
    assert "仓库里的也改过了" in next(iter(found.values()))
    got = desk.client.get(url).json()
    assert ["d", "电脑上改的"] in got["parts"][0]["lines"]
    assert desk.client.post(f"{url}/force", json={"seen": "旧的"}).status_code == 409
    assert desk.client.post(f"{url}/force", json={"seen": got["seen"]}).status_code == 200
    desk.box.run()
    assert desk.hub.file(POST) == "我改的\n".encode() and desk.queue() == [] and [a for a, _ in desk.site.log] == ["publish.force"]


def test_drop_tells_the_writer(desk):
    returned = []
    desk.kit.plugins[0].on = {"publish.returned": lambda db, post, files: returned.append((post, files))}
    url = clash(desk)
    assert desk.client.post(f"{url}/drop").json() == {"post": "p1"}
    assert returned == [("p1", {POST: ("我改的\n".encode(), version(OPEN))})] and desk.queue() == []
    assert "电脑上改的" in desk.read().decode() and desk.client.post(f"{url}/drop").status_code == 409
    with desk.site.session() as db:
        assert db.scalars(select(JobFile)).all() == []


def test_old_version_is_refused(desk):
    with pytest.raises(Refuse, match="别处改过"):
        desk.write("x", expect="旧的")
    with pytest.raises(Refuse, match="别处改过"):
        desk.write("x", expect="")  # 以为是新文件，其实有了


def test_cannot_touch_the_one_being_sent(desk):
    desk.write("在路上")
    jid = desk.queue()[0]["id"]
    desk.box.busy = jid
    assert desk.queue()[0]["state"] == "going"
    assert desk.client.post(f"/admin/publishing/{jid}/drop").status_code == 409


def test_remote_changes_come_back(desk):
    desk.hub.push({LINKS: b"- name: b\n", POST: None, "content/posts/新.md": b"\xff"})
    desk.box.run()
    with desk.site.session() as db:
        assert desk.box.all(db, "content/posts") == {"content/posts/新.md": b"\xff"}
    assert desk.read(LINKS) == b"- name: b\n" and desk.read() is None


def test_sealed_in_the_database(desk):
    desk.write("不能外传的正文")
    with desk.site.session() as db:
        raw = str(db.execute(select(JobFile.__table__)).all()) + str(db.execute(select(Copy.__table__)).all())
    assert "不能外传" not in raw and base64.b64encode("不能外传".encode()).decode()[:8] not in raw


def test_unreadable_copy_is_fetched_again(desk):
    with desk.site.session() as db:
        db.get(Copy, POST).sealed = "坏了"
        db.commit()
    with pytest.raises(Refuse):
        desk.read()
    desk.box.run()
    assert desk.read() == OPEN


def test_settings_half_filled(desk):
    desk.site.stored["publish_branch"] = ""
    desk.write("等着")
    desk.box.run()
    assert "都填上" in desk.queue()[0]["error"]
    desk.site.stored["publish_branch"] = desk.hub.settings()["publish_branch"]  # 填好马上能用，不用重启
    desk.later()
    assert desk.queue() == []


def test_off_without_a_repo(desk):
    desk.site.stored["publish_repo"] = ""
    calls = len(desk.hub.calls)
    desk.box.run()
    assert not desk.box.on and len(desk.hub.calls) == calls


@pytest.mark.parametrize("key,lock", [(KEY, pem.BestAvailableEncryption(b"x")), (ec.generate_private_key(ec.SECP256R1()), pem.NoEncryption())])
def test_wrong_kind_of_key_is_told(desk, key, lock):
    """带密码的、不是 RSA 的私钥，要说清楚，不能一声不吭。"""
    desk.site.stored["publish_key"] = key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8, lock).decode()
    for _ in range(4):
        desk.box.run()
    with desk.site.session() as db:
        assert "私钥" in dict(desk.kit.slot("monitor.checks", db))["publish"]["publish read"]


def test_new_paths_count_at_once(desk):
    """改了要读哪些文件，下一轮就按新的来，不用等仓库有新提交。"""
    desk.site.stored["publish_paths"] = "content/*.md"
    desk.box.run()
    assert desk.read("content/about.md") == b"x" and desk.read(POST) is None
