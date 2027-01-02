"""发布到 GitHub 的队列。对面是假的 GitHub，断线、丢回应、别人抢先提交都演一遍。"""
import base64
import threading
import time

import pytest
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric import ec
from eavekit import Refuse
from fakehub import KEY, FakeHub
from sqlalchemy import select, update

from eavekit_publish.github import Trouble
from eavekit_publish.outbox import Changed, version
from eavekit_publish.store import Copy, Job, JobFile, Sent, now_ms
from eavekit_publish.text import T

POST, LINKS, PIC = "content/posts/建站公告.md", "data/links.yml", "public/assets/p1/a.png"
OPEN = "---\ntitle: 建站公告\n---\n正文\n".encode()


@pytest.fixture
def hub():
    with FakeHub({POST: OPEN, LINKS: b"- name: a\n", "public/big.bin": b"\xff\xfe", PIC: b"\x89PNG", "content/about.md": b"x"}) as it:
        yield it
        it.shutdown()


def soon(what):
    """等另一个线程做完，最多 10 秒。"""
    end = time.monotonic() + 10
    while not what():
        assert time.monotonic() < end, "一直没做完"
        time.sleep(.02)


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
    with pytest.raises(Refuse, match="正在从 GitHub 读取"):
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
    soon(lambda: desk.queue() == [])
    assert hub.file(POST) == "马上".encode()


def test_slow_github_does_not_hold_others(kit, site, client, hub):
    """GitHub 一直不回话，提交后的事件也马上做完，关闭服务也不用一直等。"""
    site.stored |= hub.settings()
    desk = Desk(kit, site, client, hub)
    desk.box.run()
    go, real = threading.Event(), desk.box.github.head
    desk.box.github.head = lambda: go.wait(30) and real()
    began = time.monotonic()
    desk.write("等着")
    kit.settle()
    assert time.monotonic() - began < 1 and desk.queue()[0]["state"] in ("wait", "going")
    threading.Timer(.2, go.set).start()
    kit.stop()
    assert time.monotonic() - began < 5
    kit.start()
    desk.later()
    soon(lambda: desk.queue() == [])
    assert desk.said() == ["改了", "开头"]


def test_stopped_and_started_again(kit, site, client, hub):
    """停了再开还会马上发，也不会多出线程。"""
    site.stored |= hub.settings()
    desk = Desk(kit, site, client, hub)
    desk.box.run()
    for _ in range(3):
        kit.stop()
        kit.start()
    desk.write("又开了")
    soon(lambda: desk.queue() == [])
    assert sum(t.name == "eavekit-publish" for t in threading.enumerate()) == 1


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
    assert job["state"] == "wait" and job["error"] == "无法连接 GitHub"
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
    assert "与仓库中的更改冲突" in next(iter(found.values()))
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
    with pytest.raises(Refuse, match="在别处更新"):
        desk.write("x", expect="旧的")
    with pytest.raises(Refuse, match="在别处更新"):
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
    assert "请填写" in desk.queue()[0]["error"]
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


def test_remembers_what_went_out(desk):
    desk.write("一", message="第一次")
    desk.write("二", message="第二次")
    desk.box.run()
    got = desk.client.get("/admin/publishing/sent").json()["items"]
    assert [x["title"] for x in got] == ["第二次", "第一次"] and got[0]["commit"] == desk.hub.refs[desk.hub.settings()["publish_branch"]]
    assert got[0]["post"] == "p1" and got[0]["url"] == ""  # 不是 github.com，没有能点开的页面
    desk.site.stored["publish_api"] = "https://api.github.com"
    assert desk.client.get("/admin/publishing/sent").json()["items"][0]["url"].startswith("https://github.com/me/site/commit/")


def test_old_records_go(desk, monkeypatch):
    monkeypatch.setattr("eavekit_publish.outbox.KEEP", 2)
    for i in range(4):
        desk.write(str(i), message=str(i))
        desk.box.run()
    with desk.site.session() as db:
        assert db.scalars(select(Sent.title).order_by(Sent.id)).all() == ["2", "3"]


def test_check_the_connection(desk):
    check = lambda: desk.client.post("/admin/publishing/check")
    assert check().json() == {"head": desk.hub.refs[desk.hub.settings()["publish_branch"]], "files": 2}
    desk.hub.down = True
    assert check().status_code == 502 and check().json()["detail"] == "无法连接 GitHub"
    desk.site.stored["publish_branch"] = ""
    assert "请填写" in check().json()["detail"]
    desk.site.stored["publish_repo"] = ""
    assert check().status_code == 422


@pytest.mark.parametrize("can,status", [(None, 401), ("", 403)])
def test_who_may(desk, can, status):
    del desk.client.headers["x-can"]
    head = {} if can is None else {"x-can": can}
    assert {desk.client.get(f"/admin/publishing{x}", headers=head).status_code for x in ("", "/sent", "/1")} == {status}
    assert desk.client.post("/admin/publishing/check", headers=head).status_code == status


def test_timed(desk):
    """没到点不发，能看能改能取消，到点自己发。"""
    def write(at):
        with desk.site.session() as db:
            desk.box.write(db, {POST: "定时".encode()}, {POST: version(desk.box.read(db, POST))}, "定时的", "p1", at=at)
            db.commit()
    for bad in (now_ms() - 1, now_ms() + 400 * 86_400_000):
        with pytest.raises(Refuse, match="一年以内"):
            write(bad)
    write(at := now_ms() + 3_600_000)
    desk.box.run()
    (job,) = desk.queue()
    assert job["state"] == "later" and job["at"] == at and desk.said() == ["开头"]
    desk.write("后写的")  # 同一篇，要等前面那件
    assert [j["behind"] for j in desk.queue()] == [None, job["id"]]
    assert desk.client.post(f"/admin/publishing/{desk.queue()[1]['id']}/drop").status_code == 200
    url = f"/admin/publishing/{job['id']}/when"
    assert desk.client.post(url, json={"at": 5}).status_code == 422
    assert desk.client.post(url, json={"at": at + 1000}).status_code == 200 and desk.queue()[0]["at"] == at + 1000
    with desk.site.session() as db:  # 时间到了
        db.execute(update(Job).values(at=now_ms() - 1, after=now_ms() - 1))
        db.commit()
    desk.box.run()
    assert desk.queue() == [] and desk.hub.file(POST) == "定时".encode()


def test_timed_now_or_clash(desk):
    def write():
        with desk.site.session() as db:
            desk.box.write(db, {POST: b"later"}, {POST: version(desk.box.read(db, POST))}, "定时的", "p1", at=now_ms() + 3_600_000)
            db.commit()
        return desk.queue()[0]["id"]
    assert desk.client.post(f"/admin/publishing/{write()}/when", json={"at": None}).status_code == 200
    desk.box.run()
    assert desk.hub.file(POST) == b"later"
    jid = write()
    desk.hub.push({POST: "电脑上改的".encode()})
    desk.later()
    assert desk.queue()[0]["state"] == "clash" and desk.hub.file(POST) == "电脑上改的".encode()
    assert desk.client.post(f"/admin/publishing/{jid}/when", json={"at": None}).status_code == 409


def listing(desk, folder="public/assets"):
    with desk.site.session() as db:
        return desk.box.listing(db, folder)


def swap(desk, content, seen=None):
    seen = seen or listing(desk)[PIC]["version"]
    with desk.site.session() as db:
        desk.box.write(db, {PIC: content}, {PIC: seen}, "换图")
        db.commit()


def test_pictures_without_reading_them(desk):
    old = listing(desk)[PIC]
    assert old["size"] == 4 and not old["waiting"] and not [c for c in desk.hub.calls if desk.hub.blob(b"\x89PNG") in c]
    swap(desk, b"new one")
    assert listing(desk)[PIC]["waiting"] and listing(desk)[PIC]["size"] == 7
    with pytest.raises(Changed):
        swap(desk, b"x", old["version"])
    swap(desk, None)  # 换了又删，都排着
    assert listing(desk) == {}
    assert [p["lines"] for p in desk.client.get(f"/admin/publishing/{desk.queue()[0]['id']}").json()["parts"]] == [[["d", "4 字节"], ["a", "7 字节"]]]
    desk.box.run()
    assert desk.queue() == [] and desk.hub.file(PIC) is None and listing(desk) == {} and desk.said()[:2] == ["换图", "换图"]


def test_picture_changed_or_gone_meanwhile(desk):
    swap(desk, b"mine")
    desk.hub.push({PIC: b"theirs"})
    desk.box.run()
    (job,) = desk.queue()
    assert job["state"] == "clash"
    seen = desk.client.get(f"/admin/publishing/{job['id']}").json()["seen"]
    assert desk.client.post(f"/admin/publishing/{job['id']}/force", json={"seen": seen}).status_code == 200
    desk.box.run()
    assert desk.hub.file(PIC) == b"mine" and listing(desk)[PIC]["size"] == 4
    swap(desk, None)
    desk.hub.push({PIC: None})  # 电脑上先删了
    desk.box.run()
    (job,) = desk.queue()
    seen = desk.client.get(f"/admin/publishing/{job['id']}").json()["seen"]
    desk.client.post(f"/admin/publishing/{job['id']}/force", json={"seen": seen})
    desk.box.run()
    assert desk.queue() == [] and desk.said()[0] == "电脑上改的"


def test_upgraded_copy_lists_files(desk):
    """从 0.1.0 升上来：副本是全的，但还没记过文件名，同步一次就有，文章不重新下载。"""
    with desk.site.session() as db:
        db.get(Copy, "").sealed = desk.site.setting("publish_paths", "content/posts/*.md, content/pages/*.md, data/*.yml, public/assets/image/posts/form/*")
        db.commit()
    with pytest.raises(Refuse, match="正在从"):
        listing(desk)
    desk.hub.calls.clear()
    desk.box.run()
    assert PIC in listing(desk) and not [c for c in desk.hub.calls if "/blobs/" in c]


def test_others_can_read_the_same_repo(desk):
    door = desk.kit.service("github")
    assert (door.repo, door.branch, door.api) == (desk.site.stored["publish_repo"], desk.site.stored["publish_branch"], desk.hub.api)
    assert door.token() == "ghs_read"  # 交出去的只能读，自己发布用的另有一个
    with pytest.raises(Trouble) as e:
        door.call("POST", "/git/blobs", {"content": ""})
    assert e.value.status == 403
    assert door.call("GET", f"/git/commits/{desk.hub.refs[door.branch]}")["tree"]
    with pytest.raises(Trouble) as e:
        door.call("GET", "/releases?per_page=10")
    assert e.value.status == 404
    desk.site.stored["publish_app"] = ""  # 改了马上算数
    with pytest.raises(Trouble, match="请填写"):
        door.token()


def test_in_english(desk):
    """报错、提交信息和差异里的文字能换成英文。库里和仓库里的还是中文。"""
    desk.site.languages = ("zh-CN", "en")
    en = {"accept-language": "en"}
    desk.hub.down = True
    desk.write("一", message=T("perm.manage"))
    desk.later()
    seen = [desk.client.get("/admin/publishing", headers={"accept-language": lang}).json()["items"][0] for lang in ("zh-CN", "en")]
    assert [(j["title"], j["error"]) for j in seen] == [("管理发布队列", "无法连接 GitHub"), ("Manage the publishing queue", "Couldn't connect to GitHub")]
    assert desk.client.post("/admin/publishing/check", headers=en).json()["detail"] == "Couldn't connect to GitHub"
    with desk.site.session() as db:
        db.execute(update(Job).values(tries=9))
        db.commit()
        assert [x.to("en") for x in desk.box.troubles(db).values()] == ["Couldn't publish “Manage the publishing queue”: Couldn't connect to GitHub"]
    desk.hub.down = False
    desk.later()
    sent = desk.client.get("/admin/publishing/sent", headers=en).json()["items"]
    assert sent[0]["title"] == "Manage the publishing queue" and desk.said() == ["管理发布队列", "开头"]
    gone = desk.client.post("/admin/publishing/99/again", headers=en)
    assert gone.json()["detail"] == "This is being published or already published. Refresh the page"
