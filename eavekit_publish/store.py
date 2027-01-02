import time

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Number = BigInteger().with_variant(Integer, "sqlite")  # SQLite 只有 INTEGER 会自己编号


def now_ms() -> int:
    return int(time.time() * 1000)


class Base(DeclarativeBase):
    """表名是还没拆成插件时定的，沿用。"""

    type_annotation_map = {int: BigInteger}


class Copy(Base):
    """仓库里文章和资料的加密副本"""
    __tablename__ = "writing_copy"
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    blob: Mapped[str] = mapped_column(String(64))
    sealed: Mapped[str] = mapped_column(Text, default="")


class Job(Base):
    """等着发的提交"""
    __tablename__ = "writing_jobs"
    __table_args__ = {"sqlite_autoincrement": True}  # 编号不重复用，免得点到别的一件
    id: Mapped[int] = mapped_column(Number, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300))  # 也是提交信息
    named: Mapped[str | None] = mapped_column(Text)  # title 的其他语言，{语言: 文字} 的 JSON。旧版不看，下面两处一样
    post: Mapped[str] = mapped_column(String(80), default="")
    state: Mapped[str] = mapped_column(String(10), default="wait")  # wait 在排，clash 仓库里的也改过了，等站长决定
    commit: Mapped[str] = mapped_column(String(64), default="")  # 做好的提交。断线后先查它在不在分支上，免得发两遍
    error: Mapped[str] = mapped_column(String(200), default="")
    said: Mapped[str | None] = mapped_column(Text)  # error 的其他语言
    tries: Mapped[int] = mapped_column(default=0)
    after: Mapped[int] = mapped_column(default=0)
    created: Mapped[int] = mapped_column(default=now_ms)
    at: Mapped[int | None]  # 定好什么时候发，空着就是马上


class File(Base):
    """仓库里有哪些文件，只有名字和大小"""
    __tablename__ = "publish_files"
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    blob: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]


class Sent(Base):
    """发出去的记录，只留最近的"""
    __tablename__ = "publish_sent"
    id: Mapped[int] = mapped_column(Number, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300))
    named: Mapped[str | None] = mapped_column(Text)
    post: Mapped[str] = mapped_column(String(80), default="")
    commit: Mapped[str] = mapped_column(String(64))
    at: Mapped[int] = mapped_column(default=now_ms)


class JobFile(Base):
    """一次提交里的文件，内容加密"""
    __tablename__ = "writing_job_files"
    id: Mapped[int] = mapped_column(Number, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Number, ForeignKey("writing_jobs.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(500))
    base: Mapped[str | None] = mapped_column(String(16))  # 从哪一版改起，新图片不用管所以为空
    sealed: Mapped[str] = mapped_column(Text)  # 空的是要删掉这个文件
