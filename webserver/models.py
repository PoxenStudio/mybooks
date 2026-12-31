#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import hashlib
import hmac
import logging
import secrets

import re
import json
import os
import uuid
import zlib
from webserver import site_time
from webserver.i18n import _

from social_sqlalchemy.storage import JSONType, SQLAlchemyMixin
from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, inspect, or_, text
from sqlalchemy.ext.mutable import Mutable
from sqlalchemy.orm import object_session, relationship, declarative_base
from webserver.constants import (
    BOOK_TYPE_EBOOK,
    NEW_USER_PERMISSION_ITEMS,
    NEW_USER_PERMISSION_KEYS,
)
from webserver.base.auth_security import hash_password, verify_password


# 阅读状态常量
READ_STATE_UNREAD = 0  # 未读
READ_STATE_READING = 1  # 在读
READ_STATE_FINISHED = 2  # 已读完

Base = declarative_base()


def bind_session(session):
    def _session(self):
        return session

    Base._session = classmethod(_session)
    SQLAlchemyMixin._session = classmethod(_session)
    logging.info("Bind modles._session()")


def to_dict(self):
    return {c.name: getattr(self, c.name, None) for c in self.__table__.columns}


Base.to_dict = to_dict


class MutableDict(Mutable, dict):
    @classmethod
    def coerce(cls, key, value):
        "Convert plain dictionaries to MutableDict."
        if isinstance(value, MutableDict):
            return value
        if isinstance(value, dict):
            return MutableDict(value)
        return Mutable.coerce(key, value)

    def __setitem__(self, key, value):
        "Detect dictionary set events and emit change events."
        dict.__setitem__(self, key, value)
        self.changed()

    def __delitem__(self, key):
        "Detect dictionary del events and emit change events."
        dict.__delitem__(self, key)
        self.changed()

    def __getitem__(self, key):
        if not dict.__contains__(self, key):
            return ""
        return dict.__getitem__(self, key)


class Reader(Base, SQLAlchemyMixin):
    # 新注册用户的逐项默认权限：权限码 -> (CONF 键, 旧版粗粒度开关)。
    # 权限串里小写=允许、大写=禁止；逐项键没配置过时回退到旧开关，
    # 保证升级前已关闭的书籍管理/推送权限不会被默认值重新放开。
    SIGNUP_PERMISSION_ITEMS = NEW_USER_PERMISSION_ITEMS
    SIGNUP_PERMISSION_KEYS = NEW_USER_PERMISSION_KEYS

    OVERSIZE_SHRINK_RATE = 0.8
    SQLITE_MAX_LENGTH = 32 * 1024.0

    RE_EMAIL = r"[^@]{1,64}@[^@]{1,187}\.[^@]{1,63}"
    RE_USERNAME = r"[a-z][a-z0-9_]*"
    RE_PASSWORD = r'[a-zA-Z0-9!@#$%^&*()_+\-=[\]{};\':",./<>?\|]*'

    __tablename__ = "readers"
    id = Column(Integer, primary_key=True)
    username = Column(String(200))
    password = Column(String(200), default="")
    salt = Column(String(200))
    guid = Column(String(64), default=lambda: secrets.token_hex(32), nullable=False, server_default="")
    name = Column(String(100))
    email = Column(String(200))
    avatar = Column(String(200))
    admin = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    permission = Column(String(100), default="")
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    access_time = Column(DateTime)
    extra = Column(MutableDict.as_mutable(JSONType), default={})
    vipquota = Column(Integer, default=0)  # VIP用户的下载配额
    vipexpire = Column(DateTime)  # VIP用户的到期时间
    read_limit = Column(Integer, default=0)
    limit_categories = Column(String(512), default="")
    limit_tags = Column(String(512), default="")
    podcast_token = Column(String(128), default="")
    total_reading_seconds = Column(Integer, default=0, nullable=False)  # 累计阅读时长（秒），来自 Reading(action=read) 心跳累加
    download_count = Column(Integer, default=0, nullable=False)  # 累计下载次数，仅 action=download 事件
    push_count = Column(Integer, default=0, nullable=False)  # 累计推送次数，仅 action=push 事件；不回填历史数据，从功能上线时刻起累计
    allow_statistic = Column(Boolean, default=True, nullable=False)  # 是否采集该用户的阅读/下载统计，默认采集（opt-out）
    show_home_recommendations = Column(Boolean, default=True, nullable=False)  # 首页展示其他用户推荐，见 plan/Social_Reading_Plan.md
    allow_review = Column(Boolean, default=True, nullable=False)  # 是否允许发表评论（管理员可禁止）
    auth_version = Column(Integer, default=0, nullable=False, server_default="0")
    reset_token_hash = Column(String(64), default="", nullable=False, server_default="")
    reset_expires_at = Column(DateTime)
    reset_used_at = Column(DateTime)
    reset_requested_at = Column(DateTime)

    __table_args__ = (
        Index("ix_readers_reset_token_hash", "reset_token_hash"),
    )

    def __str__(self):
        return "<id=%d, username=%s, email=%s, admin:%d>" % (
            self.id,
            self.username,
            self.email,
            self.admin,
        )

    def shrink_column_extra(self):
        # Clear the unused item in the extra
        self.extra["upload_history"] = []
        self.extra["download_history"] = []
        # check whether the length of `extra` column is out of limit 32KB
        text = json.dumps(self.extra)
        shrink = min(self.OVERSIZE_SHRINK_RATE, self.SQLITE_MAX_LENGTH / len(text))
        if len(text) > self.SQLITE_MAX_LENGTH:
            for k, v in self.extra.items():
                if k.endswith("_history") and isinstance(v, list):
                    new_length = int(len(v) * shrink)
                    self.extra[k] = v[:new_length]

    @staticmethod
    def generate_guid() -> str:
        return secrets.token_hex(32)

    def ensure_guid(self) -> str:
        if not str(self.guid or "").strip():
            self.guid = self.generate_guid()
            logging.info("[READER] guid generated reader_id=%s", self.id)
        return self.guid

    def save(self):
        self.shrink_column_extra()
        self.ensure_guid()
        result = super().save()
        from webserver.services.reader_cache import ReaderStatsCache
        ReaderStatsCache().set_allow_statistic(self.id, self.allow_statistic)
        return result

    def init_default_user(self):
        class DefaultUserInfo:
            extra_data = {"username": _("默认用户")}
            provider = ""
            uid = 123456789

        self.init(DefaultUserInfo())

    def init(self, social_user):
        if not self.username:
            self.username = self.get_social_username(social_user)
            self.ensure_unique_username()
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.access_time = datetime.datetime.now()
        self.extra = {"kindle_email": "", "allow_sending_mail": True}
        self.init_avatar(social_user)

    def apply_default_read_range(self, conf):
        default_range = conf.get("DEFAULT_READ_RANGE") or {}
        self.read_limit = default_range.get("mode", 0) or 0
        self.limit_categories = default_range.get("categories", "") or ""
        self.limit_tags = default_range.get("tags", "") or ""

    @classmethod
    def signup_default_permission(cls, conf):
        """按逐项开关计算新用户默认权限串（大写字母表示禁用）。"""
        disabled = []
        for code, key, legacy_key in cls.SIGNUP_PERMISSION_ITEMS:
            allowed = conf.get(key)
            if allowed is None and legacy_key:
                allowed = conf.get(legacy_key, True)
            if allowed is None:
                allowed = True
            if not allowed:
                disabled.append(code.upper())
        return "".join(sorted(disabled))

    def apply_signup_defaults(self, conf):
        self.permission = self.signup_default_permission(conf)
        self.active = conf.get("ENABLE_AUTO_NEW_USER_APPROVAL", False)
        self.apply_default_read_range(conf)

    def username_available(self, username):
        if not username:
            return False
        session = object_session(self)
        if session is None:
            return True
        query = session.query(Reader).filter(
            func.lower(Reader.username) == username.lower()
        )
        if self.id:
            query = query.filter(Reader.id != self.id)
        return query.first() is None

    def ensure_unique_username(self):
        name = (self.username or "").strip()
        if not name or self.username_available(name):
            return
        base = name[:180]
        while not self.username_available(name):
            name = "%s%s" % (base, uuid.uuid4().hex[:8])
        self.username = name

    def verify_password(self, raw_password):
        return verify_password(raw_password or "", self.password or "", self.salt or "")

    def get_secure_password(self, raw_password):
        return self.password if self.verify_password(raw_password).ok else ""

    def set_secure_password(self, raw_password, revoke_sessions=True):
        self.password = hash_password(raw_password)
        self.salt = "__bcrypt__"
        if revoke_sessions and self.id:
            self.auth_version = (self.auth_version or 0) + 1

    def upgrade_password(self, raw_password):
        self.password = hash_password(raw_password)
        self.salt = "__bcrypt__"
        try:
            self.save()
            logging.info("AUTH_PASSWORD_UPGRADED user_id=%s username=%s", self.id, self.username)
            return True
        except Exception:
            logging.warning("Failed to upgrade password hash for user %s", self.id, exc_info=True)
            session = object_session(self)
            if session is not None:
                session.rollback()
            return False

    def increment_auth_version(self):
        self.auth_version = (self.auth_version or 0) + 1

    @staticmethod
    def hash_reset_token(raw_token):
        return hashlib.sha256((raw_token or "").encode("UTF-8")).hexdigest()

    @classmethod
    def get_by_reset_token(cls, raw_token):
        token_hash = cls.hash_reset_token(raw_token)
        if not raw_token:
            return None
        return cls._session().query(cls).filter(cls.reset_token_hash == token_hash).first()

    def password_reset_valid(self, raw_token):
        if not raw_token or not self.reset_token_hash or self.reset_used_at:
            return False
        if not hmac.compare_digest(self.reset_token_hash, self.hash_reset_token(raw_token)):
            return False
        return bool(self.reset_expires_at and self.reset_expires_at > datetime.datetime.now())

    def password_reset_retry_after(self, interval=60):
        if not self.reset_requested_at:
            return 0
        elapsed = (datetime.datetime.now() - self.reset_requested_at).total_seconds()
        return max(0, int(interval - elapsed))

    def issue_password_reset(self, ttl_minutes=30):
        raw_token = secrets.token_urlsafe(32)
        now = datetime.datetime.now()
        self.reset_token_hash = self.hash_reset_token(raw_token)
        self.reset_expires_at = now + datetime.timedelta(minutes=ttl_minutes)
        self.reset_used_at = None
        self.reset_requested_at = now
        self.save()
        return raw_token

    def revoke_password_reset(self, mark_used=True, expected_hash=None):
        if expected_hash is not None and not hmac.compare_digest(self.reset_token_hash or "", expected_hash):
            return False
        self.reset_token_hash = ""
        self.reset_expires_at = None
        self.reset_used_at = datetime.datetime.now() if mark_used else None
        self.reset_requested_at = None
        self.save()
        return True

    def complete_password_reset(self, raw_token, new_password):
        if not self.password_reset_valid(raw_token):
            return False
        now = datetime.datetime.now()
        session = object_session(self) or self._session()
        values = {
            "password": hash_password(new_password),
            "salt": "__bcrypt__",
            "auth_version": Reader.auth_version + 1,
            "reset_token_hash": "",
            "reset_used_at": now,
            "reset_expires_at": None,
        }
        try:
            updated = session.query(Reader).filter(
                Reader.id == self.id,
                Reader.reset_token_hash == self.hash_reset_token(raw_token),
                Reader.reset_used_at.is_(None),
                Reader.reset_expires_at > now,
            ).update(values, synchronize_session=False)
            session.commit()
            return updated == 1
        except Exception:
            session.rollback()
            logging.warning("Failed to complete password reset for user %s", self.id, exc_info=True)
            return False

    def init_avatar(self, social_user):
        anyone = "http://tva1.sinaimg.cn/default/images/default_avatar_male_50.gif"
        url = social_user.extra_data.get("profile_image_url", anyone)
        self.avatar = url.replace("http://q.qlogo.cn", "//q.qlogo.cn")

        if social_user.provider == "github":
            self.avatar = (
                "https://avatars.githubusercontent.com/u/%s"
                % social_user.extra_data["id"]
            )

    def get_active_code(self):
        p1 = hashlib.sha256(
            self.create_time.strftime("%Y-%m-%d %H:%M:%S").encode("UTF-8")
        ).hexdigest()
        secret = self.salt if self.salt != "__bcrypt__" else self.password
        return hashlib.sha256((secret + p1).encode("UTF-8")).hexdigest()

    def get_social_username(self, si):
        for k in ["username", "login"]:
            if k in si.extra_data:
                return si.extra_data[k]
        return "%s_%s" % (si.provider, si.uid)

    def check_and_update(self, social_user):
        name = self.get_social_username(social_user)
        if self.username == name or not self.username_available(name):
            return
        logging.info("userid[%s] username needs update to [%s]" % (self.id, name))
        self.username = name

    def set_permission(self, operations):
        ALL = "delprsuv"
        if not isinstance(operations, str):
            raise "bug"
        v = list(self.permission)
        for p in operations:
            if p.lower() not in ALL:
                continue
            r = p.upper() if p.islower() else p.lower()
            try:
                v.remove(r)
            except:
                pass
            v.append(p)
        self.permission = "".join(sorted(v))

    def has_permission(self, operation, default=True):
        if operation.lower() in self.permission:
            return True
        if operation.upper() in self.permission:
            return False
        return default

    def can_delete(self):
        return self.has_permission("d")

    def can_edit(self):
        return self.has_permission("e")

    def can_login(self):
        return self.has_permission("l")

    def can_push(self):
        return self.has_permission("p")

    def can_read(self):
        return self.has_permission("r")

    def can_save(self):
        return self.has_permission("s")

    def can_upload(self):
        return self.has_permission("u")

    def can_view(self):
        return self.has_permission("v")

    def is_active(self):
        return self.active

    def is_admin(self):
        return self.admin


class ReaderLog(Base, SQLAlchemyMixin):
    ACTION_LOGIN = 1
    ACTION_DISABLE = 2
    ACTION_ENABLE = 3
    ACTION_UPDATE_EXPIRE = 10
    ACTION_UPDATE_QUOTA = 11
    ACTION_COLLECTION_DOWNLOAD = 20
    ACTION_COLLECTION_DOWNLOAD_START = 21
    ACTION_COLLECTION_DOWNLOAD_FINISHED = 22
    ACTION_PURCHASE = 30

    __tablename__ = "readerlogs"
    id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id"))
    action = Column(Integer, default=0)
    create_time = Column(DateTime)
    extra = Column(MutableDict.as_mutable(JSONType), default={})
    revision = Column(String(100), default=0)
    operator_id = Column(Integer, ForeignKey("readers.id"), default=0)

    def __init__(self, reader_id, action, operator_id=0, revision=""):
        super(ReaderLog, self).__init__()
        self.reader_id = reader_id
        self.action = action
        self.operator_id = operator_id
        self.revision = revision
        self.create_time = datetime.datetime.now()

    def set_extra(self, key, value):
        if not self.extra:
            self.extra = {}
        self.extra[key] = value

    def get_extra(self, key, default=None):
        if not self.extra:
            self.extra = {}
        return self.extra.get(key, default)


###
# 存放一些业务相关的Key
# 像下载业务，在下载链接后面加上一个key，防止盗链
###
class BizKey(Base, SQLAlchemyMixin):
    TYPE_DOWNLOAD = 1

    __tablename__ = "biz_key"
    id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id"))
    key = Column(String(100))
    expire = Column(DateTime)
    create_time = Column(DateTime)
    type = Column(Integer)

    def __init__(self, reader_id, key, expire, type=0):
        super(BizKey, self).__init__()
        self.reader_id = reader_id
        self.key = key
        self.expire = expire
        self.create_time = datetime.datetime.now()
        self.type = type


class Message(Base, SQLAlchemyMixin):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_reader_unread_id", "reader_id", "unread", "id"),
        Index("ix_messages_reader_id", "reader_id", "id"),
    )
    MAX_PER_USER = 200

    id = Column(Integer, primary_key=True)
    title = Column(String(200))
    status = Column(String(100))
    unread = Column(Boolean, default=True)
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    data = Column(MutableDict.as_mutable(JSONType), default={})
    content_hash = Column(String(40))

    reader_id = Column(Integer, ForeignKey("readers.id"))
    reader = relationship(Reader, backref="messages")

    def __init__(self, user_id, status, msg):
        super(Message, self).__init__()
        self.reader_id = user_id
        self.status = status
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.data = {"message": msg}
        self.content_hash = self.hash_content(msg)

    @staticmethod
    def hash_content(msg):
        return hashlib.sha1(str(msg).encode("utf-8")).hexdigest()

    def to_brief(self):
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "create_time": self.create_time.strftime("%Y-%m-%d %H:%M:%S"),
            "data": self.data,
        }

    @classmethod
    def unread_page(cls, session, reader_id, after_id=0, limit=50):
        query = session.query(cls).filter(cls.reader_id == reader_id, cls.unread.is_(True))
        total = query.count()
        if after_id > 0:
            query = query.filter(cls.id > after_id)
        return query.order_by(cls.id.desc()).limit(limit).all(), total

    @classmethod
    def cleanup_messages(cls, reader_id, msg_content, days=31):
        """清理指定用户内容相同的消息、过期消息，并把总量限制在 MAX_PER_USER 以内"""
        session = cls._session()
        cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
        removed_count = session.query(cls).filter(
            cls.reader_id == reader_id,
            or_(cls.content_hash == cls.hash_content(msg_content), cls.update_time < cutoff),
        ).delete(synchronize_session=False)
        edge = session.query(cls.id).filter(cls.reader_id == reader_id).order_by(cls.id.desc()).offset(cls.MAX_PER_USER - 1).limit(1).scalar()
        if edge is not None:
            removed_count += session.query(cls).filter(cls.reader_id == reader_id, cls.id <= edge).delete(synchronize_session=False)
        if removed_count > 0:
            session.commit()
        return removed_count

    @classmethod
    def cleanup_old_messages(cls, days=31):
        """清理指定天数以前的消息"""
        session = cls._session()
        cutoff_date = datetime.datetime.now() - datetime.timedelta(days=days)
        removed_count = session.query(cls).filter(cls.create_time < cutoff_date).delete(synchronize_session=False)
        if removed_count > 0:
            session.commit()
            logging.info(f"Cleaned up {removed_count} messages older than {days} days")
        return removed_count


class Item(Base, SQLAlchemyMixin):
    # 图书信息
    __tablename__ = "items"

    book_id = Column(Integer, default=0, primary_key=True)
    count_guest = Column(Integer, default=0, nullable=False)
    count_visit = Column(Integer, default=0, nullable=False)  # 首次阅读次数：某用户首次产生该书的 Reading(action=read) 记录时 +1，由 ReadingWriteBuffer.flush() 维护
    count_download = Column(Integer, default=0, nullable=False)  # 下载+推送次数：每新增一条 Reading(action=download/push) 记录 +1，由 ReadingWriteBuffer.flush() 维护
    website = Column(String(255), default="", nullable=False)

    collector_id = Column(Integer, ForeignKey("readers.id"))
    collector = relationship(Reader, backref="items")
    sole = Column(Boolean, default=False, nullable=False)
    book_type = Column(Integer, default=0, nullable=False)
    book_count = Column(Integer, default=1, nullable=False)
    create_time = Column(DateTime)
    src_path = Column(String(4096), default="", nullable=False)
    bottles = Column(Text, nullable=True)

    def __init__(self):
        super(Item, self).__init__()
        self.count_guest = 0
        self.count_visit = 0
        self.count_download = 0
        self.collector_id = 1
        self.sole = False
        self.book_type = BOOK_TYPE_EBOOK  # 0:电子书, 1:实体书
        self.book_count = 1
        self.create_time = datetime.datetime.now()
        self.src_path = ""


class ScanFile(Base, SQLAlchemyMixin):
    __tablename__ = "scanfiles"
    id = Column(Integer, primary_key=True)
    scan_id = Column(Integer, default=0)
    import_id = Column(Integer, default=0)
    import_type = Column(Integer, default=0)

    name = Column(String(512))
    path = Column(String(1024))
    hash = Column(String(512))
    status = Column(String(24))

    title = Column(String(100))
    author = Column(String(100))
    publisher = Column(String(100))
    tags = Column(String(100))

    create_time = Column(DateTime)
    update_time = Column(DateTime)
    book_id = Column(Integer, default=0)
    data = Column(MutableDict.as_mutable(JSONType), default={})

    # STATUS
    NEW = "new"
    DROP = "drop"
    READY = "ready"
    EXIST = "exist"
    IMPORTED = "imported"
    INVALID = "invalid"
    MISSED = "missed"
    PERMISSION = "permission"

    def __init__(self, path, hash_value, import_id):
        super(ScanFile, self).__init__()
        self.name = os.path.basename(path)
        self.path = path
        self.hash = hash_value
        self.import_id = import_id
        self.status = self.NEW
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()


class ScanDirSnapshot(Base, SQLAlchemyMixin):
    """扫描目录快照：增量扫描的水位线（mtime 方案）。

    每行记录一次成功整轮扫描见到的目录状态。目录自身 mtime 只反映直接子项
    变化，因此剪枝必须自顶向下逐目录比对，不能只看顶层：
    - mtime_ns + entry_count 双等才算“未变”（scandir 原始条目数，剪枝前口径，
      防隐藏目录过滤等规则漂移导致定义不一致）；
    - 任一不等/无快照/异常 → 按“变了”处理（偏安全方向，多干活不漏活）。
    随 _NEW_TABLES_AUTO_ENSURE 自动建表，纯派生数据，可随时整表重建。

    主键用目录路径的 sha256（dir_hash）而非路径本身：路径列长可能远超 MySQL/InnoDB
    索引键上限（utf8mb4 VARCHAR(2048) = 8192 字节 > 3072），直接拿长路径当主键会让
    该库 create_all 失败并 sys.exit(1)。快照表很小且总是整表读，路径无需索引。
    """
    __tablename__ = "scan_dir_snapshots"
    dir_hash = Column(String(64), primary_key=True)
    dir = Column(String(2048))
    mtime_ns = Column(BigInteger, default=0)
    entry_count = Column(Integer, default=0)
    update_time = Column(DateTime)

    @staticmethod
    def hash_for(dir_path):
        # surrogateescape：挂载点/病态文件名可能带不可编码字节，直接 encode 会让
        # 整个快照提交事务 rollback、增量剪枝永久失效；写读同函数，键自洽
        return hashlib.sha256(dir_path.encode("utf-8", "surrogateescape")).hexdigest()

    def __init__(self, dir_path, mtime_ns, entry_count):
        super(ScanDirSnapshot, self).__init__()
        self.dir_hash = ScanDirSnapshot.hash_for(dir_path)
        self.dir = dir_path
        self.mtime_ns = mtime_ns
        self.entry_count = entry_count
        self.update_time = datetime.datetime.now()


class ReaderPaidBook(Base, SQLAlchemyMixin):
    __tablename__ = "reader_paid_books"

    id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id"))
    book_id = Column(Integer)
    order_id = Column(String(100))
    create_time = Column(DateTime)
    price = Column(Integer, default=0)  # 价格
    reader = relationship(Reader, backref="paid_books")

    def __init__(self, reader_id, book_id, order_id=None, price=1):
        super(ReaderPaidBook, self).__init__()
        self.reader_id = reader_id
        self.book_id = book_id
        self.order_id = order_id
        self.price = price
        self.create_time = datetime.datetime.now()


# 用户对某本书的阅读状态
class ReadingState(Base, SQLAlchemyMixin):
    __tablename__ = "reading_state"

    book_id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), primary_key=True)
    favorite = Column(Integer, default=0)  # 0:为未收藏,1:已收藏
    favorite_date = Column(DateTime)
    wants = Column(Integer, default=0)  # 0:未标记为待读,1:标记为待读
    wants_date = Column(DateTime)
    read_state = Column(Integer, default=0, nullable=False)  # 0:未读, 1:在读, 2:已读完
    read_date = Column(DateTime)
    online_read = Column(Integer, default=0)  # 0:未在线阅读, 1:已在线阅读
    download = Column(Integer, default=0)  # 0:未下载,1:已下载

    # 建立关系
    reader = relationship(Reader, backref="reading_states")

    def __init__(self, book_id, reader_id):
        super(ReadingState, self).__init__()
        self.book_id = book_id
        self.reader_id = reader_id
        self.favorite = 0
        self.wants = 0
        self.read_state = 0

    def set_favorite(self, favorite_status):
        """设置收藏状态"""
        self.favorite = 1 if favorite_status else 0
        self.favorite_date = datetime.datetime.now()

    def is_favorite(self):
        """检查是否已收藏"""
        return self.favorite == 1

    def set_wants(self, wants_status):
        """设置待读状态"""
        self.wants = 1 if wants_status else 0
        self.wants_date = datetime.datetime.now()

    def is_wants(self):
        """检查是否标记为待读"""
        return self.wants == 1

    def set_read_state(self, read_state):
        """设置阅读状态 0:未读, 1:在读, 2:已读完"""
        if read_state in [0, 1, 2]:
            self.read_state = read_state
            self.read_date = datetime.datetime.now()
        if read_state > READ_STATE_UNREAD:
            self.wants = 0

    def get_read_state(self):
        """获取当前阅读状态"""
        return self.read_state

    def set_online_read(self, online_read_status):
        """设置在线阅读状态"""
        self.online_read = 1 if online_read_status else 0

    def set_download(self, download_status):
        """设置下载状态"""
        self.download = 1 if download_status else 0


# 用户对某本书的阅读/下载/推送行为记录（详见 document/Reading_Stats_Design.md）
# action=read: 每个 (reader_id, book_id, date) 只保留一行（date 是 UTC 日期，不含时间，
#              用于按天统计阅读时长），duration 是当天累计时长，start_time 是当天"最近一次
#              阅读会话"的开始时间；由 ux_readings_read 部分唯一索引 + upsert 维护（见 async_service.py）
# action=download/push: 事件制，每次都新插入一行；date 取事件发生当天，不参与唯一性约束
class Reading(Base, SQLAlchemyMixin):
    __tablename__ = "readings"

    ACTION_READ = "read"
    ACTION_DOWNLOAD = "download"
    ACTION_PUSH = "push"

    PROTOCOL_WEB = "web"          # action=read | download
    PROTOCOL_APP = "app"          # action=read（MyReader）
    PROTOCOL_OPDS = "opds"        # action=download
    PROTOCOL_WEBDAV = "webdav"    # action=download
    PROTOCOL_DEVICE = "device"    # action=push
    PROTOCOL_EMAIL = "email"      # action=push
    PROTOCOL_KOREADER = "koreader"  # action=read | download

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    book_id = Column(Integer, nullable=False)
    book_title = Column(String(512), default="")  # 保留字段，本轮不填充
    action = Column(String(16), nullable=False)    # read | download | push
    protocol = Column(String(16), nullable=False)  # 见 PROTOCOL_* 常量，按 action 区分含义
    date = Column(Date, nullable=False)  # 站点时区（site_timezone）下的日期，见 webserver/site_time.py；action=read 时是唯一键的一部分
    start_time = Column(DateTime, nullable=False)  # UTC；read=当天最近一次阅读会话开始时间，download/push=事件发生时间
    duration = Column(Integer, default=0, nullable=False)  # 秒；仅 action=read 有意义，download/push 恒为 0
    update_time = Column(DateTime, nullable=False)  # UTC；read=最后一次心跳时间，download/push=事件发生时间

    reader = relationship(Reader, backref="readings")

    def __init__(self, reader_id, book_id, action, protocol, start_time, duration=0, update_time=None, date=None):
        super(Reading, self).__init__()
        self.reader_id = reader_id
        self.book_id = book_id
        self.action = action
        self.protocol = protocol
        self.start_time = start_time
        self.duration = duration
        self.update_time = update_time or start_time
        # 分桶日期按站点时区切天，而不是直接取 UTC 时刻的日期：UTC+8 的读者在
        # 00:00~08:00 的阅读，UTC 日还停在前一天
        self.date = date or site_time.site_date(self.update_time)


# 单本书 · 分格式的阅读时长/进度统计
# 与 Reading 表（全局、按天分桶、不分格式）是两条并行的统计线：这张表关心"这一遍完整地
# 读了多久、从哪天开始、哪天读完"，(reader_id, book_id, format) 唯一，一行代表"当前/最近一轮"。
class BookReadingStats(Base, SQLAlchemyMixin):
    __tablename__ = "book_reading_stats"

    STATE_READING = 0
    STATE_FINISHED = 1

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    book_id = Column(Integer, nullable=False)
    format = Column(String(16), nullable=False)  # epub/pdf/mobi/azw3/txt 等，统一小写

    state = Column(Integer, default=STATE_READING, nullable=False)  # 0=在读 1=已完成
    total_seconds = Column(Integer, default=0, nullable=False)      # 这个格式的累计阅读时长（秒），跨轮次累加

    progress_current = Column(Integer)  # 来自 sync progress=[current,total] 的 current
    progress_total = Column(Integer)    # 来自 sync progress=[current,total] 的 total
    progress_percent = Column(Float)    # 0~100，两位小数；与 current/total 一起存，避免查询时现算

    start_time = Column(DateTime)   # UTC；当前/最近一轮的开始时间
    finish_time = Column(DateTime)  # UTC；当前/最近一轮的完成时间；重新开始阅读时清空
    start_count = Column(Integer, default=0, nullable=False)  # 开始阅读的次数（含首次）

    create_time = Column(DateTime, nullable=False)  # 这一行第一次创建的时间，不随轮次变化
    update_time = Column(DateTime, nullable=False)  # 最后一次写入时间（心跳或手动更新）

    reader = relationship(Reader)

    __table_args__ = (
        UniqueConstraint("reader_id", "book_id", "format", name="ux_book_reading_stats"),
        Index("ix_book_reading_stats_reader_book", "reader_id", "book_id"),
    )

    def format_dict(self):
        return {
            "format": self.format,
            "state": self.state,
            "total_seconds": self.total_seconds or 0,
            "progress_current": self.progress_current,
            "progress_total": self.progress_total,
            "progress_percent": 100.0 if self.state == self.STATE_FINISHED else self.progress_percent,
            # start_time/finish_time/update_time 存的是 UTC naive datetime（见类注释），
            # isoformat() 后补一个 "Z" 后缀，避免前端 `new Date(...)` 把它当成本地时间解析
            "start_time": self.start_time.isoformat() + "Z" if self.start_time else None,
            "finish_time": self.finish_time.isoformat() + "Z" if self.finish_time else None,
            "start_count": self.start_count or 0,
            "update_time": self.update_time.isoformat() + "Z" if self.update_time else None,
        }


# 管理菜单"阅读时间补录"：每 (reader_id, book_id, date) 一行，记录当前生效的补录时长。
# 再次编辑同一天是更新这一行而不是追加流水，保留 duration_seconds 是为了编辑/删除时能
# 算出与上一次的差值，增量同步到 Reading.duration / BookReadingStats.total_seconds /
# Reader.total_reading_seconds，避免统计翻倍或对不上。
class ManualReadingLog(Base, SQLAlchemyMixin):
    __tablename__ = "manual_reading_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    book_id = Column(Integer, nullable=False)
    format = Column(String(16), nullable=False)
    date = Column(Date, nullable=False)
    start_time = Column(String(5))
    end_time = Column(String(5))
    duration_seconds = Column(Integer, default=0, nullable=False)
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)

    reader = relationship(Reader)

    __table_args__ = (
        UniqueConstraint("reader_id", "book_id", "date", name="ux_manual_reading_logs"),
        Index("ix_manual_reading_logs_reader_book", "reader_id", "book_id"),
    )

    def format_dict(self):
        return {
            "date": self.date.strftime("%Y-%m-%d"),
            "format": self.format,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_seconds": self.duration_seconds or 0,
        }


# MyBooks 云端书籍的 book_hash 形如 "cloud-8502-epub"，8502 是 Calibre book_id；
# 与 webserver/services/reading_stats_service.py::_CLOUD_BOOK_HASH_RE 保持一致（含义相同，
# 避免相互 import 造成循环依赖，两处各自维护一份同样的正则）。
_CLOUD_BOOK_HASH_RE = re.compile(r"^cloud-(\d+)-[a-zA-Z0-9]+$")


def parse_book_id_from_reading_record_hash(book_hash):
    """把 `book_hash` 换算成 ReadingRecord.book_id：

    - 云端书籍（`cloud-<id>-<fmt>`）：返回真实的正整数 Calibre book_id。
    - 本地/无法识别的 book_hash：返回一个稳定的负数占位值（同一 book_hash 每次算出来的
      结果一致），保证：① 恒为负数，天然不会撞上真实 book_id（恒为正）；② 跨用户共读查询
      只需加 `book_id > 0` 条件即可自动排除所有本地书籍，不需要额外的"是否本地书籍"标记列。
      见 document/../plan/Social_Reading_Plan.md §5.2。
    """
    if book_hash:
        m = _CLOUD_BOOK_HASH_RE.match(book_hash)
        if m:
            return int(m.group(1))
    return -(zlib.crc32((book_hash or "").encode("utf-8")) & 0x7FFFFFFF) or -1


# 用户阅读器数据同步记录（books/configs/notes 三类），替代原先按
# <MYREADER_SYNC_PATH>/<uid>/<book_hash>/{kind}.json 的文件存储方案。
# 详见 plan/Social_Reading_Plan.md §5.2、§7，以及 webserver/services/sync_service.py。
class WereadConnection(Base, SQLAlchemyMixin):
    __tablename__ = "weread_connections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, unique=True)
    key_ciphertext = Column(Text, nullable=False)
    key_mask = Column(String(64), nullable=False, default="")
    last_error_code = Column(String(32), nullable=True, default="")
    connected_at = Column(DateTime, nullable=False, default=datetime.datetime.now)
    last_verified_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.datetime.now)
    update_time = Column(DateTime, nullable=False, default=datetime.datetime.now)

    reader = relationship(Reader)


class WereadBookBinding(Base, SQLAlchemyMixin):
    __tablename__ = "weread_book_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    weread_book_id = Column(String(64), nullable=False)
    book_id = Column(Integer, nullable=False)
    method = Column(String(32), nullable=False, default="manual")
    weread_title = Column(String(256), nullable=True, default="")
    create_time = Column(DateTime, nullable=False, default=datetime.datetime.now)
    update_time = Column(DateTime, nullable=False, default=datetime.datetime.now)

    reader = relationship(Reader)

    __table_args__ = (
        UniqueConstraint("reader_id", "weread_book_id", name="ux_weread_binding"),
        Index("ix_weread_binding_reader", "reader_id"),
    )


class ReadingRecord(Base, SQLAlchemyMixin):
    __tablename__ = "reading_records"

    KIND_BOOKS = "books"
    KIND_CONFIGS = "configs"
    KIND_NOTES = "notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    book_hash = Column(String(64), nullable=False)      # 原始 book_hash，记录身份仍以它为准
    book_id = Column(Integer, nullable=False)           # 从 book_hash 提取的整型 id，供跨用户查询走整型索引
    kind = Column(String(16), nullable=False)           # books | configs | notes
    record_id = Column(String(64), nullable=False)      # books/configs: 固定用 book_hash 占位；notes: 记录自带的 id
    uid = Column(Integer, nullable=False)                # 冗余存一份 reader_id，同时也是要求写入 payload 内的 "uid"
    payload = Column(MutableDict.as_mutable(JSONType), nullable=False, default={})  # 记录原始 JSON 内容
    updated_at = Column(BigInteger, nullable=False)      # 毫秒时间戳，来自 payload.updated_at，冗余出来做索引/排序
    deleted_at = Column(BigInteger, nullable=True)       # 同上，冗余自 payload.deleted_at

    reader = relationship(Reader)

    __table_args__ = (
        UniqueConstraint("reader_id", "book_hash", "kind", "record_id", name="ux_reading_record"),
        Index("ix_reading_record_lookup", "reader_id", "kind", "updated_at"),
        Index("ix_reading_record_book_kind", "book_id", "kind", "updated_at"),
    )


# KOReader 插件上报的阅读位置，与 /api/sync 的 configs.location 分开存，避免互相覆盖。
class KoreaderPosition(Base, SQLAlchemyMixin):
    __tablename__ = "koreader_position"

    reader_id = Column(Integer, ForeignKey("readers.id"), primary_key=True)
    book_id = Column(Integer, primary_key=True)
    format = Column(String(16), primary_key=True)
    xpointer = Column(Text)
    percent = Column(Float)
    client_updated_at = Column(Integer)
    device_id = Column(String(64))
    device_name = Column(String(64))
    update_time = Column(DateTime)

    reader = relationship(Reader)

    def format_dict(self):
        return {
            "xpointer": self.xpointer,
            "percent": self.percent,
            "client_updated_at": self.client_updated_at,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "update_time": self.update_time.isoformat() + "Z" if self.update_time else None,
        }


# 用户对某本书的评分 + 评论（"共读"里的评价 = 推荐，见 plan/Social_Reading_Plan.md §5.1）。
# 每个用户对每本书最多一条（唯一约束），自行删除是软删除（deleted_at），管理员屏蔽是把
# status 置为 hidden（prev_status 记录屏蔽前的状态，供"恢复"用），两者语义不同、互不覆盖。
class BookReview(Base, SQLAlchemyMixin):
    __tablename__ = "book_reviews"

    STATUS_PENDING = "pending"    # 未审核
    STATUS_APPROVED = "approved"  # 通过
    STATUS_HIDDEN = "hidden"      # 管理员屏蔽

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    book_id = Column(Integer, nullable=False)
    rating = Column(Integer, nullable=False)             # 沿用 book.rating 刻度（0-10）
    comment = Column(Text, default="")                    # 允许为空
    status = Column(String(16), nullable=False, default=STATUS_APPROVED)
    prev_status = Column(String(16), nullable=True)       # 进入 hidden 前的状态快照，供"恢复"使用
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)
    deleted_at = Column(DateTime, nullable=True)           # 用户自行删除（软删除）

    reader = relationship(Reader)

    __table_args__ = (
        UniqueConstraint("reader_id", "book_id", name="ux_book_review"),
        Index("ix_book_review_book", "book_id", "status", "update_time"),
    )


class BookExploreIndexMeta(Base, SQLAlchemyMixin):
    __tablename__ = "book_explore_index_meta"

    book_id = Column(Integer, primary_key=True)
    content_stamp = Column(String(40), nullable=False, default="")
    source_modified = Column(String(64), nullable=False, default="")
    indexed_at = Column(String(32), nullable=False, default="")


class Device(Base, SQLAlchemyMixin):
    """用户阅读设备"""

    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    name = Column(String(64), nullable=False, default="")
    device_type = Column(String(32), nullable=False, default="duokan")
    ip = Column(String(128), default="")
    port = Column(Integer, default=12121)
    schema = Column(String(8), default="http")
    mailbox = Column(String(2048), default="")
    create_time = Column(DateTime, default=datetime.datetime.now)
    update_time = Column(DateTime, default=datetime.datetime.now)

    reader = relationship(Reader, backref="devices")

    def __init__(
        self,
        reader_id,
        name,
        device_type="duokan",
        ip="",
        port=12121,
        schema="http",
        mailbox="",
    ):
        super(Device, self).__init__()
        self.reader_id = reader_id
        self.name = name
        self.device_type = device_type
        self.ip = ip
        self.port = port
        self.schema = schema
        self.mailbox = mailbox
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()

    def to_dict(self):
        result = {
            "name": self.name,
            "type": self.device_type,
            "ip": self.ip,
            "port": self.port,
            "schema": self.schema,
            "mailbox": self.mailbox,
        }
        if self.device_type == "ftp":
            try:
                extra = json.loads(self.mailbox or "{}")
            except Exception:
                extra = {}
            result["ftp_username"] = extra.get("username", "")
            result["ftp_password"] = extra.get("password", "")
            result["ftp_path"] = extra.get("path", "")
            result["mailbox"] = ""
        return result


class Authors(Base, SQLAlchemyMixin):
    """作者信息, author_id为后台返回的id"""

    __tablename__ = "authors"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), nullable=False, unique=True)
    author_id = Column(Integer, nullable=True, default=0)
    sort = Column(String(128), nullable=True, default="")
    bio = Column(String(4096), nullable=True, default="")
    region = Column(String(128), nullable=True, default="")
    avatar = Column(String(512), nullable=True, default="")
    create_time = Column(DateTime, default=datetime.datetime.now)

    def __init__(self, name, sort, bio="", region="", avatar=""):
        super(Authors, self).__init__()
        self.name = name
        self.sort = sort
        self.bio = bio
        self.region = region
        self.avatar = avatar
        self.create_time = datetime.datetime.now()


class StickyItem(Base, SQLAlchemyMixin):
    """置顶项目 - 用于置顶作者或标签"""

    __tablename__ = "sticky_item"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    item_type = Column(Integer, nullable=False)  # 0:作者, 1:Tag
    value = Column(String(256), nullable=False)  # 存储具体的作者或Tag名称
    create_time = Column(DateTime, default=datetime.datetime.now)

    # 建立关系
    reader = relationship(Reader, backref="sticky_items")

    def __init__(self, reader_id, item_type, value):
        super(StickyItem, self).__init__()
        self.reader_id = reader_id
        self.item_type = item_type
        self.value = value
        self.create_time = datetime.datetime.now()


class ExpectedItem(Base, SQLAlchemyMixin):
    """缺书登记项目"""

    __tablename__ = "expected_item"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    title = Column(String(256), nullable=False)  # 书籍标题
    author = Column(String(128), nullable=True, default="")  # 书籍作者
    publisher = Column(String(256), nullable=True, default="")  # 出版社
    create_time = Column(DateTime, default=datetime.datetime.now)

    # 建立关系
    reader = relationship(Reader, backref="expected_items")

    def __init__(self, reader_id, title, author="", publisher=""):
        super(ExpectedItem, self).__init__()
        self.reader_id = reader_id
        self.title = title
        self.author = author
        self.publisher = publisher
        self.create_time = datetime.datetime.now()


class Memo(Base, SQLAlchemyMixin):
    """网站留言"""

    MEMO_TYPE_SUGGESTION = 0  # 建议
    MEMO_TYPE_BOOK_REQUEST = 1  # 求书
    MEMO_TYPE_HELP = 2  # 求助

    STAGE_NEW = "new"
    STAGE_SUSPEND = "suspend"
    STAGE_DONE = "done"

    __tablename__ = "memo"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, default=0)
    memo = Column(String(2048), nullable=False, default="")
    reply = Column(String(2048), nullable=False, default="")
    memo_type = Column(Integer, nullable=False, default=0)
    stage = Column(String(10), nullable=False, default="new")
    create_date = Column(DateTime, default=datetime.datetime.now)
    update_date = Column(DateTime, default=datetime.datetime.now)

    # 建立关系
    reader = relationship(Reader, backref="memos")

    def __init__(self, reader_id, memo, memo_type=0, stage="new"):
        super(Memo, self).__init__()
        self.reader_id = reader_id
        self.memo = memo
        self.memo_type = memo_type
        self.stage = stage
        self.reply = None
        self.create_date = datetime.datetime.now()
        self.update_date = datetime.datetime.now()


class InstalledTool(Base, SQLAlchemyMixin):
    """Toolbox 工具安装记录：内置工具 + 外部工具统一记录在这张表里，
    见 document/Toolbox_Dynamic_Design.md 3.3.2 节。

    MyBooks 里统一用"工具"（tool）指代 Toolbox 的功能单元，不用"插件"（plugin）这个词——
    type 只有 builtin（内置）/ tool（通过 zip 安装的非内置工具）两种。"""
    __tablename__ = "installed_tools"

    TYPE_BUILTIN = "builtin"
    TYPE_TOOL = "tool"

    SOURCE_BUNDLED = "bundled"  # 随仓库自带（仅 builtin）
    SOURCE_STORE = "store"      # 通过 mybooks.top 商店安装/更新（工具商店始终开启）
    SOURCE_DEV = "dev"          # 开发者模式本地 zip 上传安装/更新

    tool_id = Column(String(128), primary_key=True)
    type = Column(String(16), nullable=False)  # builtin | tool，写入后不再改变
    installed_revision = Column(String(32), default="", nullable=False)
    source = Column(String(16), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)  # 仅对 type=tool 有意义，builtin 恒为 True
    install_time = Column(DateTime)
    update_time = Column(DateTime)
    installed_by = Column(Integer, ForeignKey("readers.id"), nullable=True)

    def __init__(self, tool_id, type_, source, installed_revision="", enabled=True, installed_by=None):
        super(InstalledTool, self).__init__()
        self.tool_id = tool_id
        self.type = type_
        self.source = source
        self.installed_revision = installed_revision
        self.enabled = enabled
        now = datetime.datetime.now()
        self.install_time = now
        self.update_time = now
        self.installed_by = installed_by

    @classmethod
    def get(cls, tool_id):
        return cls._query().filter_by(tool_id=tool_id).first()

    @classmethod
    def all(cls):
        return cls._query().all()

    def delete(self):
        session = self._session()
        session.delete(self)
        session.commit()

    def to_dict(self):
        return {
            "tool_id": self.tool_id,
            "type": self.type,
            "source": self.source,
            "installed_revision": self.installed_revision,
            "enabled": self.enabled,
            "install_time": self.install_time.isoformat() if self.install_time else None,
            "update_time": self.update_time.isoformat() if self.update_time else None,
            "installed_by": self.installed_by,
        }


class BookList(Base, SQLAlchemyMixin):
    """用户自建书单，见 document/BookList_Design.md。删除为物理硬删除（非关键数据，不做软删除），
    关联的 BookListBook / BookListLike 记录在 service 层同一事务里一并删除。"""

    __tablename__ = "booklists"

    COLORS = ("marine", "velvet", "night_blue", "green", "yellow", "red", "purple", "orange")
    DEFAULT_COLOR = "marine"
    MAX_PER_USER = 20

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(String(500), default="", nullable=False)
    color = Column(String(16), nullable=False, default=DEFAULT_COLOR)
    is_public = Column(Boolean, nullable=False, default=False)
    is_sticky = Column(Boolean, nullable=False, default=False)
    sticky_order = Column(Integer, nullable=True)
    guest_read = Column(Boolean, nullable=False, default=False)
    view_count = Column(Integer, nullable=False, default=0)
    like_count = Column(Integer, nullable=False, default=0)
    book_count = Column(Integer, nullable=False, default=0)
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)

    reader = relationship(Reader)

    __table_args__ = (
        Index("ix_booklist_reader", "reader_id", "update_time"),
        Index("ix_booklist_public", "is_public", "is_sticky", "update_time"),
    )

    def __init__(self, reader_id, name, description="", color=None, is_public=False):
        super(BookList, self).__init__()
        self.reader_id = reader_id
        self.name = name
        self.description = description or ""
        self.color = color if color in self.COLORS else self.DEFAULT_COLOR
        self.is_public = is_public
        self.is_sticky = False
        self.guest_read = False
        self.view_count = 0
        self.like_count = 0
        self.book_count = 0
        now = datetime.datetime.now()
        self.create_time = now
        self.update_time = now


class BookListBook(Base, SQLAlchemyMixin):
    """书单-书籍关联表。book_id 不建跨库外键（Calibre 库独立管理，同 Item.book_id 的做法），
    书籍被删除后本表记录成为悬空引用，展示层需要跳过/兼容。"""

    __tablename__ = "booklist_books"

    id = Column(Integer, primary_key=True, autoincrement=True)
    booklist_id = Column(Integer, ForeignKey("booklists.id"), nullable=False)
    book_id = Column(Integer, nullable=False)
    update_time = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("booklist_id", "book_id", name="ux_booklist_book"),
        Index("ix_booklist_books_booklist", "booklist_id", "update_time"),
    )

    def __init__(self, booklist_id, book_id):
        super(BookListBook, self).__init__()
        self.booklist_id = booklist_id
        self.book_id = book_id
        self.update_time = datetime.datetime.now()


class BookListLike(Base, SQLAlchemyMixin):
    """书单点赞/收藏关系表。侧边栏"收藏书单" = 当前用户在本表中的所有记录对应的书单。"""

    __tablename__ = "booklist_likes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    booklist_id = Column(Integer, ForeignKey("booklists.id"), nullable=False)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    create_time = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("booklist_id", "reader_id", name="ux_booklist_like"),
        Index("ix_booklist_likes_reader", "reader_id", "create_time"),
    )

    def __init__(self, booklist_id, reader_id):
        super(BookListLike, self).__init__()
        self.booklist_id = booklist_id
        self.reader_id = reader_id
        self.create_time = datetime.datetime.now()


class BookVisit(Base, SQLAlchemyMixin):
    """用户最近浏览过的书籍（详情页），见 document/Share_Visits_GuestBooklist_Design.md。
    (reader_id, book_id) 为主键，重复访问只刷新 visit_time；每个用户最多保留 MAX_PER_USER 条。"""

    __tablename__ = "book_visits"

    MAX_PER_USER = 100

    reader_id = Column(Integer, ForeignKey("readers.id"), primary_key=True)
    book_id = Column(Integer, primary_key=True)
    visit_time = Column(DateTime, nullable=False)

    __table_args__ = (Index("ix_book_visits_reader_time", "reader_id", "visit_time"), )

    def __init__(self, reader_id, book_id, visit_time=None):
        super(BookVisit, self).__init__()
        self.reader_id = reader_id
        self.book_id = book_id
        self.visit_time = visit_time or datetime.datetime.now()


class GuestDownloadDaily(Base, SQLAlchemyMixin):
    """未登录访客按 IP 的每日下载去重记录，见 webserver/services/guest_download_quota_service.py。
    同一 IP、同一站点日、同一本书只存一行，重复下载/换格式/续传不会重复消耗额度。"""

    __tablename__ = "guest_download_daily"

    ip = Column(String(45), primary_key=True)
    day = Column(Date, primary_key=True)
    book_id = Column(Integer, primary_key=True)
    create_time = Column(DateTime, nullable=False)

    __table_args__ = (Index("ix_guest_download_daily_day", "day"), )

    def __init__(self, ip, day, book_id, create_time=None):
        super(GuestDownloadDaily, self).__init__()
        self.ip = ip
        self.day = day
        self.book_id = book_id
        self.create_time = create_time or datetime.datetime.now()


class BookShare(Base, SQLAlchemyMixin):
    """管理员创建的匿名分享链接，每本书至多一条。取消为 status=0，删除为物理删除。"""

    __tablename__ = "book_shares"

    STATUS_ACTIVE = 1
    STATUS_CANCELLED = 0

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, unique=True)
    token = Column(String(64), nullable=False, unique=True)
    password = Column(String(32), nullable=False, default="")
    allow_read = Column(Boolean, nullable=False, default=True)
    allow_download = Column(Boolean, nullable=False, default=False)
    expire_time = Column(DateTime, nullable=True)
    max_views = Column(Integer, nullable=False, default=0)
    view_count = Column(Integer, nullable=False, default=0)
    status = Column(Integer, nullable=False, default=STATUS_ACTIVE)
    creator_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)

    __table_args__ = (Index("ix_book_shares_status", "status", "update_time"), )

    def __init__(self, book_id, token, creator_id, password="", allow_read=True, allow_download=False, expire_time=None, max_views=0):
        super(BookShare, self).__init__()
        self.book_id = book_id
        self.token = token
        self.creator_id = creator_id
        self.password = password or ""
        self.allow_read = allow_read
        self.allow_download = allow_download
        self.expire_time = expire_time
        self.max_views = max_views or 0
        self.view_count = 0
        self.status = self.STATUS_ACTIVE
        now = datetime.datetime.now()
        self.create_time = now
        self.update_time = now

    def is_expired(self, now=None):
        return self.expire_time is not None and self.expire_time <= (now or datetime.datetime.now())

    def is_exhausted(self):
        return self.max_views > 0 and self.view_count >= self.max_views

    def is_valid(self, now=None):
        return self.status == self.STATUS_ACTIVE and not self.is_expired(now) and not self.is_exhausted()


class BookAssociation(Base, SQLAlchemyMixin):
    __tablename__ = "book_associations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    link_id = Column(BigInteger, nullable=False)
    book_id = Column(Integer, nullable=False)
    related_book_id = Column(Integer, nullable=False)
    category = Column(String(16), nullable=False)
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("book_id", "related_book_id", name="uq_book_associations_pair"),
        Index("ix_book_associations_link", "link_id"),
        Index("ix_book_associations_related", "related_book_id"),
    )

    def __init__(self, link_id, book_id, related_book_id, category, create_time=None):
        super(BookAssociation, self).__init__()
        self.link_id = link_id
        self.book_id = book_id
        self.related_book_id = related_book_id
        self.category = category
        now = create_time or datetime.datetime.now()
        self.create_time = now
        self.update_time = now


class MyNexusBookAnalysis(Base, SQLAlchemyMixin):
    __tablename__ = "mynexus_book_analyses"

    book_id = Column(Integer, primary_key=True)
    remote_book_id = Column(String(64), nullable=False, default="")
    status = Column(String(32), nullable=False, default="pending")
    progress = Column(Integer, nullable=False, default=0)
    error_msg = Column(Text, nullable=False, default="")
    reading_guide = Column(Text, nullable=False, default="")
    response_json = Column(Text, nullable=False, default="{}")
    update_time = Column(DateTime, nullable=False)

    def __init__(self, book_id, status="pending"):
        self.book_id = book_id
        self.status = status
        self.progress = 0
        self.error_msg = ""
        self.reading_guide = ""
        self.response_json = "{}"
        self.update_time = datetime.datetime.now()


class MyNexusChatSession(Base, SQLAlchemyMixin):
    __tablename__ = "mynexus_chat_sessions"

    reader_id = Column(Integer, ForeignKey("readers.id"), primary_key=True)
    book_id = Column(Integer, primary_key=True)
    remote_session_id = Column(String(64), nullable=False)
    update_time = Column(DateTime, nullable=False)

    __table_args__ = (Index("ix_mynexus_chat_sessions_book", "book_id", "reader_id"), )

    def __init__(self, reader_id, book_id, remote_session_id):
        self.reader_id = reader_id
        self.book_id = book_id
        self.remote_session_id = remote_session_id
        self.update_time = datetime.datetime.now()


class EmailImportState(Base, SQLAlchemyMixin):
    """邮箱收书：每个 IMAP 文件夹的 UID 拉取游标。"""

    __tablename__ = "email_import_state"

    mailbox = Column(String(512), primary_key=True)
    uidvalidity = Column(BigInteger, nullable=False, default=0)
    last_uid = Column(BigInteger, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False)

    def __init__(self, mailbox, uidvalidity=0, last_uid=0):
        self.mailbox = mailbox
        self.uidvalidity = int(uidvalidity or 0)
        self.last_uid = int(last_uid or 0)
        self.updated_at = datetime.datetime.now()


class EmailImportItem(Base, SQLAlchemyMixin):
    """邮箱收书：每个附件一条待审核/导入记录。

    收信阶段只落文件与元数据，不解析附件内容；管理员 approve 后才进入
    ScanService 导入。attachment_hash 用完整文件 sha256，作为同一封信
    重复投递/重复拉取的幂等键。
    """

    __tablename__ = "email_import_items"

    id = Column(Integer, primary_key=True)
    mailbox = Column(String(512), nullable=False, default="")
    uid = Column(BigInteger, nullable=False, default=0)
    uidvalidity = Column(BigInteger, nullable=False, default=0)
    message_id = Column(String(512), nullable=False, default="")
    sender = Column(String(512), nullable=False, default="")
    subject = Column(String(1024), nullable=False, default="")
    received_at = Column(DateTime)
    attachment_name = Column(String(512), nullable=False, default="")
    attachment_hash = Column(String(128), nullable=False, default="")
    size = Column(BigInteger, nullable=False, default=0)
    format = Column(String(32), nullable=False, default="")
    quarantine_path = Column(String(1024), nullable=False, default="")
    status = Column(String(24), nullable=False, default="pending")
    import_id = Column(BigInteger, nullable=False, default=0)
    book_id = Column(Integer, nullable=False, default=0)
    attempts = Column(Integer, nullable=False, default=0)
    reason = Column(String(1024), nullable=False, default="")
    # 管理员本次批准是否按私藏入库；逐条保存，避免批量审批时混用同一个全局开关。
    sole = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_IMPORTING = "importing"
    STATUS_IMPORTED = "imported"
    STATUS_EXIST = "exist"
    STATUS_INVALID = "invalid"
    STATUS_REJECTED = "rejected"
    STATUS_EXPIRED = "expired"
    STATUS_ERROR = "error"

    ALL_STATUSES = (
        STATUS_PENDING, STATUS_APPROVED, STATUS_IMPORTING, STATUS_IMPORTED,
        STATUS_EXIST, STATUS_INVALID, STATUS_REJECTED, STATUS_EXPIRED, STATUS_ERROR,
    )
    # 仍占用隔离区文件、需要参与容量统计的状态
    ACTIVE_STATUSES = (
        STATUS_PENDING, STATUS_APPROVED, STATUS_IMPORTING, STATUS_INVALID, STATUS_ERROR,
    )
    # 管理员可以拒绝的状态（importing 不允许，避免删掉正在导入的源文件）
    REJECTABLE_STATUSES = (
        STATUS_PENDING, STATUS_APPROVED, STATUS_INVALID, STATUS_ERROR,
    )
    # 可以删除记录的终态；进行中/待处理的行仍依赖队列与隔离文件，不对其开放删除
    DELETABLE_STATUSES = (
        STATUS_IMPORTED, STATUS_EXIST, STATUS_INVALID, STATUS_REJECTED,
        STATUS_EXPIRED, STATUS_ERROR,
    )

    __table_args__ = (
        UniqueConstraint(
            "mailbox", "uidvalidity", "uid", "attachment_hash",
            name="uq_email_import_item_uid",
        ),
        Index("ix_email_import_items_status", "status", "created_at"),
        Index("ix_email_import_items_import_id", "import_id"),
        Index("ix_email_import_items_hash", "attachment_hash"),
    )

    def __init__(self, mailbox, uid, uidvalidity, attachment_hash="", status=STATUS_PENDING):
        now = datetime.datetime.now()
        self.mailbox = mailbox or ""
        self.uid = int(uid or 0)
        self.uidvalidity = int(uidvalidity or 0)
        self.attachment_hash = attachment_hash or ""
        self.status = status
        self.message_id = ""
        self.sender = ""
        self.subject = ""
        self.received_at = None
        self.attachment_name = ""
        self.size = 0
        self.format = ""
        self.quarantine_path = ""
        self.import_id = 0
        self.book_id = 0
        self.attempts = 0
        self.reason = ""
        self.sole = False
        self.created_at = now
        self.updated_at = now


def user_syncdb(engine):
    Base.metadata.create_all(engine)


# 表结构随功能迭代新增的表，不希望依赖运维方手动重新执行 `--syncdb` 才能用上
# （`docker/start.sh` 每次启动都会跑 --syncdb，但手工部署/测试环境不一定会），
# 在正常的 make_app() 启动路径里也顺带补建一次，checkfirst=True 天然幂等。
_NEW_TABLES_AUTO_ENSURE = (
    WereadConnection,
    WereadBookBinding,
    ReadingRecord,
    BookReview,
    InstalledTool,
    BookReadingStats,
    BookList,
    BookListBook,
    BookListLike,
    ManualReadingLog,
    BookVisit,
    GuestDownloadDaily,
    BookShare,
    BookAssociation,
    ScanDirSnapshot,
    MyNexusBookAnalysis,
    MyNexusChatSession,
    KoreaderPosition,
    EmailImportState,
    EmailImportItem,
    BookExploreIndexMeta,
)


def ensure_new_tables(engine):
    Base.metadata.create_all(engine, tables=[m.__table__ for m in _NEW_TABLES_AUTO_ENSURE], checkfirst=True)
    _ensure_reader_auth_columns(engine)
    _ensure_item_bottles_column(engine)
    try:
        inspector = inspect(engine)
        if "email_import_items" not in inspector.get_table_names():
            return
        columns = {col["name"] for col in inspector.get_columns("email_import_items")}
        if "sole" not in columns:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE email_import_items ADD COLUMN sole BOOLEAN NOT NULL DEFAULT 0"
                ))
    except Exception as err:
        logging.warning("Failed to ensure email_import_items.sole column: %s", err)


def _ensure_item_bottles_column(engine):
    try:
        inspector = inspect(engine)
        if Item.__tablename__ not in inspector.get_table_names():
            return
        columns = {col["name"] for col in inspector.get_columns(Item.__tablename__)}
        if "bottles" in columns:
            return
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE items ADD COLUMN bottles TEXT"))
        logging.info("Added items.bottles column")
    except Exception as err:
        logging.warning("Failed to ensure items.bottles column: %s", err)


def _ensure_reader_auth_columns(engine):
    definitions = {
        "auth_version": "INTEGER NOT NULL DEFAULT 0",
        "reset_token_hash": "VARCHAR(64) NOT NULL DEFAULT ''",
        "reset_expires_at": "DATETIME",
        "reset_used_at": "DATETIME",
        "reset_requested_at": "DATETIME",
        "guid": "VARCHAR(64) NOT NULL DEFAULT ''",
    }
    try:
        inspector = inspect(engine)
        if Reader.__tablename__ not in inspector.get_table_names():
            return
        columns = {col["name"] for col in inspector.get_columns(Reader.__tablename__)}
        with engine.begin() as conn:
            for name, definition in definitions.items():
                if name not in columns:
                    logging.info("Adding readers.%s column for auth hardening", name)
                    conn.execute(text("ALTER TABLE readers ADD COLUMN %s %s" % (name, definition)))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_readers_reset_token_hash ON readers (reset_token_hash)"
            ))
    except Exception as err:
        logging.warning("Failed to ensure readers auth columns: %s", err)
