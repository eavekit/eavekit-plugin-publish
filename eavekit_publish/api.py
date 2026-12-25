from typing import Annotated, Any

from eavekit import Refuse
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .diff import diff
from .outbox import Outbox


class Seen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seen: str = Field(max_length=16)


def build(kit, outbox: Outbox) -> APIRouter:
    api, host = APIRouter(), kit.host
    Db = Annotated[Session, host.db()]
    Me = Annotated[Any, host.user("publish:manage")]

    def found(ok) -> None:
        if not ok:
            raise Refuse("正在发或者已经发完了，刷新看看", 409)

    @api.get("/admin/publishing")
    def publishing(me: Me, db: Db):
        """还没发出去的"""
        return {"items": outbox.waiting(db)}

    @api.get("/admin/publishing/{jid}")
    def one_job(jid: int, me: Me, db: Db):
        """和仓库里现在的差别"""
        parts, seen = outbox.compare(db, jid)
        found(parts)
        return {"seen": seen, "parts": [{"path": path, "lines": diff(old, new)} for path, old, new in parts]}

    @api.post("/admin/publishing/{jid}/again")
    def try_again(jid: int, me: Me, db: Db):
        """马上再试一次"""
        found(outbox.again(db, jid))
        db.commit()
        return {"ok": True}

    @api.post("/admin/publishing/{jid}/force")
    def force(jid: int, body: Seen, me: Me, db: Db):
        """看过差别以后，覆盖仓库里的"""
        found(outbox.force(db, jid, body.seen))
        host.audit(db, me, "publish.force", str(jid))
        db.commit()
        return {"ok": True}

    @api.post("/admin/publishing/{jid}/drop")
    def drop(jid: int, me: Me, db: Db):
        """不发了，文章放回草稿"""
        got = outbox.drop(db, jid)
        found(got)
        pid, files = got
        if pid:
            kit.emit("publish.returned", db, pid, files)  # 写作听到后放回草稿
        host.audit(db, me, "publish.drop", pid)
        db.commit()
        return {"post": pid}

    return api
