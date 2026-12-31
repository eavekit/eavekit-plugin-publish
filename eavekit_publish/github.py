"""和 GitHub 说话。用只装在网站仓库上的 GitHub App，每次换一个 1 小时的令牌，只要“内容读写”这一项权限。"""
import base64
import hashlib
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import parseaddr
from urllib.parse import quote

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


class Trouble(Exception):
    """没成。信息给站长看，不含令牌和地址。"""

    def __init__(self, text: str, status: int = 0):
        super().__init__(text)
        self.status = status


SAYS = {401: "GitHub App 密钥无效", 403: "GitHub 拒绝了此操作，请检查 App 权限和分支保护规则", 404: "找不到仓库或分支，请检查是否已安装 GitHub App", 429: "GitHub 请求过于频繁"}


AT_ONCE = 6  # 几个一起读


def blob_id(content: bytes) -> str:
    """git 给文件内容编的号，在本地就能算。"""
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class GitHub:
    def __init__(self, repo: str, branch: str, app_id: str, key: str, api: str = "https://api.github.com", author: str = ""):
        self.repo, self.branch, self.app_id, self.api = repo, branch, app_id, api.rstrip("/")
        try:
            self.key = serialization.load_pem_private_key(key.strip().encode(), None)
        except (ValueError, TypeError):  # 带密码的抛 TypeError
            raise Trouble("GitHub App 私钥无法读取") from None
        if not isinstance(self.key, rsa.RSAPrivateKey):
            raise Trouble("GitHub App 私钥格式错误，应为 RSA 私钥")
        name, mail = parseaddr(author)
        self.author = {"author": {"name": name, "email": mail}} if name and mail else {}
        self._kept: dict[str, tuple[str, float]] = {}  # 能写的和只能读的各一个：{权限: (令牌, 到什么时候)}

    # ---------- 连接和令牌 ----------
    def _call(self, method: str, path: str, body: dict | None = None, bearer: str = "") -> dict:
        head = {"Authorization": f"Bearer {bearer or self._token()}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "eavekit-publish", "Content-Type": "application/json"}
        ask = urllib.request.Request(self.api + path, None if body is None else json.dumps(body).encode(), method=method, headers=head)
        try:
            with urllib.request.urlopen(ask, timeout=20) as got:
                return json.load(got)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 401:
                self._kept.clear()
            raise Trouble(SAYS.get(e.code, f"GitHub 返回错误 {e.code}"), e.code) from None
        except (OSError, ValueError) as e:  # 连不上、超时、回到一半断了
            raise Trouble("无法连接 GitHub") from e

    def _token(self, may: str = "write") -> str:
        kept, until = self._kept.get(may, ("", 0))
        if until < time.time() + 300:
            now = int(time.time())
            head = ".".join(_b64(json.dumps(x).encode()) for x in ({"alg": "RS256", "typ": "JWT"}, {"iat": now - 60, "exp": now + 540, "iss": self.app_id}))
            me = f"{head}.{_b64(self.key.sign(head.encode(), padding.PKCS1v15(), hashes.SHA256()))}"
            place = self._call("GET", f"/repos/{self.repo}/installation", bearer=me)["id"]
            only = {"repositories": [self.repo.split("/")[1]], "permissions": {"contents": may}}
            kept = self._call("POST", f"/app/installations/{place}/access_tokens", only, me)["token"]
            self._kept[may] = kept, now + 3600
        return kept

    def _repo(self, method: str, path: str, body: dict | None = None, may: str = "write") -> dict:
        return self._call(method, f"/repos/{self.repo}{path}", body, self._token(may))

    # ---------- 读 ----------
    def head(self) -> str:
        return self._repo("GET", f"/git/ref/heads/{quote(self.branch)}")["object"]["sha"]

    def files(self, commit: str) -> dict[str, tuple[str, int]]:
        """这一版里所有文件的位置，和内容的编号、大小。"""
        got = self._repo("GET", f"/git/trees/{commit}?recursive=1")
        if got.get("truncated"):
            raise Trouble("仓库文件过多，GitHub 未返回完整列表")
        return {f["path"]: (f["sha"], f.get("size", 0)) for f in got["tree"] if f["type"] == "blob"}

    def blob(self, sha: str) -> bytes:
        return base64.b64decode(self._repo("GET", f"/git/blobs/{sha}")["content"])

    def blobs(self, shas: set[str]) -> dict[str, bytes]:
        """几个一起取，第一次要读整个网站时快很多。"""
        with ThreadPoolExecutor(AT_ONCE) as pool:
            return dict(zip(shas, pool.map(self.blob, shas), strict=True))

    def landed(self, commit: str, head: str) -> bool:
        """这个提交在不在分支上。"""
        try:
            return self._repo("GET", f"/compare/{commit}...{head}?per_page=1")["status"] in ("identical", "ahead")
        except Trouble as e:
            if e.status == 404:
                return False
            raise

    def call(self, method: str, path: str, body: dict | None = None) -> dict | list:
        """给别的插件用的，只能读。要写用能力 content，有队列，也留记录。"""
        return self._repo(method, path, body, "read")

    def token(self) -> str:
        """给别的插件用的，只能读，至少还能用 5 分钟。"""
        return self._token("read")

    # ---------- 写 ----------
    def commit(self, parent: str, files: dict[str, bytes | None], message: str) -> str:
        """做好一个提交，但还没放到分支上，这时候网站看不到。内容是 None 的删掉。"""
        base = self._repo("GET", f"/git/commits/{parent}")["tree"]["sha"]
        blobs = {path: self._repo("POST", "/git/blobs", {"content": base64.b64encode(content).decode(), "encoding": "base64"})["sha"]
                 for path, content in files.items() if content is not None}
        tree = [{"path": path, "mode": "100644", "type": "blob", "sha": blobs.get(path)} for path in files]
        tree = self._repo("POST", "/git/trees", {"base_tree": base, "tree": tree})["sha"]
        return self._repo("POST", "/git/commits", {"message": message, "tree": tree, "parents": [parent], **self.author})["sha"]

    def move(self, commit: str) -> bool:
        """把分支移到这个提交，不强推。期间有别的提交进来就返回 False。"""
        try:
            self._repo("PATCH", f"/git/refs/heads/{quote(self.branch)}", {"sha": commit, "force": False})
            return True
        except Trouble as e:
            if e.status in (409, 422):
                return False
            raise
