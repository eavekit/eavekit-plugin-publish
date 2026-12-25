"""假的 GitHub，只在本机听。照官方接口的规矩存文件、做提交、移分支，也会核对 App 的签名。"""
import base64
import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

KEY = rsa.generate_private_key(65537, 2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()).decode()
REPO, BRANCH, APP = "me/site", "try/后台", "12345"


def sha(kind: str, data: bytes) -> str:
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data).hexdigest()


class FakeHub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, files: dict[str, bytes], port: int = 0):
        super().__init__(("127.0.0.1", port), Talk)
        self.blobs, self.trees, self.commits, self.refs = {}, {}, {}, {}
        self.down = False  # 整个打不开
        self.lose = 0  # 移分支成功了，但回应丢了，丢几次
        self.push_before_move = None  # 移分支之前，别人先推了一次
        self.calls: list[str] = []
        self.push(files, "开头")
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def api(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def settings(self):
        return {"publish_repo": REPO, "publish_branch": BRANCH, "publish_app": APP, "publish_key": PEM, "publish_api": self.api, "publish_author": "作者 <me@example.com>"}

    # ---------- 仓库 ----------
    def blob(self, content: bytes) -> str:
        self.blobs[sha("blob", content)] = content
        return sha("blob", content)

    def tree(self, files: dict[str, str]) -> str:
        key = sha("tree", json.dumps(files, sort_keys=True).encode())
        self.trees[key] = files
        return key

    def commit(self, tree: str, parents: list[str], **more) -> str:
        what = {"tree": tree, "parents": parents, **more}
        key = sha("commit", json.dumps([what, len(self.commits)]).encode())
        self.commits[key] = what
        return key

    def push(self, changes: dict[str, bytes | None], message: str = "电脑上改的") -> None:
        head = self.refs.get(BRANCH)
        files = dict(self.trees[self.commits[head]["tree"]]) if head else {}
        for path, content in changes.items():
            files.pop(path, None)
            if content is not None:
                files[path] = self.blob(content)
        self.refs[BRANCH] = self.commit(self.tree(files), [head] if head else [], message=message)

    def history(self) -> list[dict]:
        out, at = [], self.refs[BRANCH]
        while at:
            out.append(self.commits[at])
            at = next(iter(out[-1]["parents"]), None)
        return out

    def ancestors(self, commit: str) -> set[str]:
        seen = set()
        while commit:
            seen.add(commit)
            commit = next(iter(self.commits[commit]["parents"]), None)
        return seen

    def file(self, path: str) -> bytes | None:
        return self.blobs.get(self.trees[self.commits[self.refs[BRANCH]]["tree"]].get(path))


class Talk(BaseHTTPRequestHandler):
    def log_message(self, *_): ...

    def say(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def answer(self):
        hub, body = self.server, json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"null")
        path = self.path.split("?")[0]
        hub.calls.append(f"{self.command} {path}")
        if hub.down:
            return self.connection.close()
        bearer = self.headers["authorization"].removeprefix("Bearer ")
        if path in (f"/repos/{REPO}/installation", "/app/installations/7/access_tokens"):
            head, _, sign = bearer.rpartition(".")
            pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
            KEY.public_key().verify(pad(sign), head.encode(), padding.PKCS1v15(), hashes.SHA256())
            who = json.loads(pad(head.split(".")[1]))
            assert who["iss"] == APP and who["iat"] <= time.time() < who["exp"] <= time.time() + 600
            if self.command == "GET":
                return self.say(200, {"id": 7})
            may = body["permissions"]["contents"]
            assert body == {"repositories": ["site"], "permissions": {"contents": may}}
            return self.say(201, {"token": f"ghs_{may}"})
        if bearer not in ("ghs_write", "ghs_read"):
            return self.say(401, {})
        if self.command != "GET" and bearer != "ghs_write":
            return self.say(403, {})
        from urllib.parse import unquote
        what = unquote(path).removeprefix(f"/repos/{REPO}")
        if self.command == "GET" and what == f"/git/ref/heads/{BRANCH}":
            return self.say(200, {"object": {"sha": hub.refs[BRANCH]}})
        if self.command == "GET" and (hit := re.fullmatch(r"/git/(trees|blobs|commits)/(\w+)", what)):
            kind, key = hit.groups()
            if kind == "trees":
                files = [{"path": p, "type": "blob", "sha": s, "size": len(hub.blobs[s])} for p, s in hub.trees[hub.commits[key]["tree"]].items()]
                return self.say(200, {"truncated": False, "tree": [{"path": "content", "type": "tree", "sha": "x"}, *files]})
            if kind == "blobs":
                return self.say(200, {"content": base64.encodebytes(hub.blobs[key]).decode()})
            return self.say(200, {"tree": {"sha": hub.commits[key]["tree"]}})
        if self.command == "GET" and (hit := re.fullmatch(r"/compare/(\w+)\.\.\.(\w+)", what)):
            a, b = hit.groups()
            if a not in hub.commits:
                return self.say(404, {})
            return self.say(200, {"status": "identical" if a == b else "ahead" if a in hub.ancestors(b) else "diverged"})
        if self.command == "POST" and what == "/git/blobs":
            return self.say(201, {"sha": hub.blob(base64.b64decode(body["content"]))})
        if self.command == "POST" and what == "/git/trees":
            assert all(t["mode"] == "100644" and t["type"] == "blob" and (t["sha"] is None or t["sha"] in hub.blobs) for t in body["tree"])
            files = {**hub.trees[body["base_tree"]], **{t["path"]: t["sha"] for t in body["tree"]}}
            if any(t["sha"] is None and t["path"] not in hub.trees[body["base_tree"]] for t in body["tree"]):  # 删没有的文件，GitHub 不收
                return self.say(422, {})
            return self.say(201, {"sha": hub.tree({p: s for p, s in files.items() if s})})
        if self.command == "POST" and what == "/git/commits":
            return self.say(201, {"sha": hub.commit(body["tree"], body["parents"], message=body["message"], author=body.get("author"))})
        if self.command == "PATCH" and what == f"/git/refs/heads/{BRANCH}":
            assert body["force"] is False
            if hub.push_before_move:
                hub.push(hub.push_before_move)
                hub.push_before_move = None
            if hub.refs[BRANCH] not in hub.ancestors(body["sha"]):
                return self.say(422, {"message": "Update is not a fast forward"})
            hub.refs[BRANCH] = body["sha"]
            if hub.lose:
                hub.lose -= 1
                return self.connection.close()
            return self.say(200, {"object": {"sha": body["sha"]}})
        self.say(404, {})

    do_GET = do_POST = do_PATCH = answer
