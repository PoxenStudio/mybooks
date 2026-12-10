# -*- coding: utf-8 -*-
"""Phase 3 bridge：server 侧用户插件（UTF-8 路径命名 + stock 缺失的写命令）。

运行前提与 test_shim_write 相同（夹具库 + 本机 calibre bin）。测试顺序有意设计：
prefs 直写用例先跑（此时 server 未启动），随后的写操作启动 server，再验证
server 进程内的 bridge 命令（恢复/永久删除/db_only/force_id/prefs）。
"""
import os
import shutil
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")
# 夹具库可由 MYBOOKS_TEST_LIB 覆盖（CI 用 tools/make_test_fixture.py 现建 7.6 库）
_SRC = os.environ.get("MYBOOKS_TEST_LIB") or os.path.join(_SPIKE, "library76")
_LIB = os.path.join(_SPIKE, "bridge-test-lib")
_BOOKS = os.environ.get("MYBOOKS_TEST_BOOKS") or os.path.join(_SPIKE, "fixture-books")
os.environ.setdefault("SHIM_CALIBRE_CONFIG_DIR",
                      os.path.join(_SPIKE, "shim-test-config"))
os.environ.setdefault("SHIM_CALIBRE_CACHE_DIR",
                      os.path.join(_SPIKE, "shim-test-cache"))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre._shim import server_plugin  # noqa: E402
from calibre._shim.channel import ensure_bridge_plugin  # noqa: E402
from calibre.db.legacy import LibraryDatabase  # noqa: E402
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402

pytestmark = pytest.mark.skipif(
    not os.path.exists(os.path.join(_SRC, "metadata.db")),
    reason="夹具书库不存在：%s" % _SRC,
)

_EPUB1 = os.path.join(_BOOKS, "到灯塔去.epub")


class _Dummy:
    PATH_LIMIT = 40


# ---------- 插件路径命名（纯函数） ----------

def test_utf8_path_name_keeps_cjk():
    assert server_plugin._utf8_path_name(
        _Dummy(), 8, "中文测试书", "张三") == "张三/中文测试书 (8)"


def test_utf8_path_name_sanitizes_and_reserves():
    path = server_plugin._utf8_path_name(_Dummy(), 123, "  A/B:C  ", "CON")
    assert path == "CONw/A_B_C (123)"


def test_utf8_file_name_truncates_long_cjk():
    name = server_plugin._utf8_file_name(_Dummy(), 8, "书" * 30, "作" * 30, 4)
    assert name.count("书") <= 6 and name.count("作") <= 6 and " - " in name


def test_topdir_path_name(monkeypatch):
    monkeypatch.setattr(server_plugin, "_ORIG_PATH_NAME",
                        lambda self, b, t, a: "Au/Title (1)")
    assert server_plugin._topdir_path_name(None, 1, "", "") == "A/Au/Title (1)"


def test_bridge_plugin_registered():
    path = ensure_bridge_plugin()
    assert path and os.path.exists(path)
    import json
    cfg = os.path.join(os.environ["SHIM_CALIBRE_CONFIG_DIR"],
                       "customize.py.json")
    with open(cfg, encoding="utf-8") as f:
        plugins = json.load(f)["plugins"]
    assert plugins["mybooks_bridge"] == path


# ---------- 集成（server 子进程内执行） ----------

@pytest.fixture(scope="module")
def db():
    if os.path.isdir(_LIB):
        shutil.rmtree(_LIB)
    shutil.copytree(_SRC, _LIB)
    db = LibraryDatabase(_LIB)
    yield db
    db.channel.stop_server()
    db.close()


def _create(db, title, authors):
    return db.create_book_entry(Metadata(title, authors))


def test_prefs_direct_write_before_server(db):
    # 验证「server 未启动时直写 metadata.db」；模块级 fixture 被别的用例先
    # 启动过 server 时先停掉，避免与执行顺序耦合（-k/乱序也能跑）。
    if db.channel.is_server_running():
        db.channel.stop_server()
    assert not db.channel.is_server_running()
    db.prefs["expire_old_trash_after"] = 7 * 24 * 3600
    assert db.channel.load_prefs()["expire_old_trash_after"] == 7 * 24 * 3600


def test_utf8_path_on_add(db):
    bid = _create(db, "中文测试书", ["张三"])
    path = db.channel.sql("SELECT path FROM books WHERE id=?", (bid,))[0][0]
    assert path == "张三/中文测试书 (%d)" % bid
    assert os.path.isdir(os.path.join(_LIB, path.replace("/", os.sep)))


def test_trash_restore_roundtrip(db):
    bid = _create(db, "回收站测试", ["李四"])
    path = db.channel.sql("SELECT path FROM books WHERE id=?", (bid,))[0][0]
    db.delete_book(bid)
    assert not db.channel.sql("SELECT 1 FROM books WHERE id=?", (bid,))
    assert os.path.isdir(os.path.join(_LIB, ".caltrash", "b", str(bid)))
    db.new_api.move_book_from_trash(bid)
    row = db.channel.sql("SELECT title FROM books WHERE id=?", (bid,))
    assert row and row[0][0] == "回收站测试"
    assert os.path.isdir(os.path.join(_LIB, path.replace("/", os.sep)))


def test_permanent_delete_skips_trash(db):
    bid = _create(db, "永久删除测试", ["王五"])
    db.delete_book(bid, permanent=True)
    assert not db.channel.sql("SELECT 1 FROM books WHERE id=?", (bid,))
    assert not os.path.exists(os.path.join(_LIB, ".caltrash", "b", str(bid)))


def test_remove_formats_db_only_keeps_file(db):
    bid = _create(db, "只删记录测试", ["赵六"])
    db.add_format(bid, "EPUB", _EPUB1, index_is_id=True)
    fpath = db.format_abspath(bid, "EPUB", index_is_id=True)
    assert fpath and os.path.exists(fpath)
    removed = db.new_api.remove_formats({bid: ["EPUB"]}, db_only=True)
    assert removed == {}
    assert not db.channel.sql(
        "SELECT 1 FROM data WHERE book=? AND format='EPUB'", (bid,))
    assert os.path.exists(fpath)


def test_create_book_entry_force_id(db):
    bid = db.create_book_entry(Metadata("强制ID书", ["孙七"]), force_id=5001)
    assert bid == 5001
    row = db.channel.sql("SELECT title, path FROM books WHERE id=5001")
    assert row and row[0][0] == "强制ID书"
    assert row[0][1] == "孙七/强制ID书 (5001)"


def test_prefs_via_server_bridge(db):
    assert db.channel.is_server_running()
    ping = db.channel.cdb_cmd("mybooks_ping", [])
    assert ping["bridge_version"] >= 1
    db.prefs["fts_enabled"] = False
    assert db.channel.load_prefs().get("fts_enabled") is False


def test_book_names_format_setter_observed(db):
    """mybooks bind_utf8_book_names/bind_topdir_book_names 的赋值要能被观察。"""
    def utf8_construct_path_name(*a):
        pass

    def new_construct_path_name(*a):
        pass

    db.backend.construct_path_name = utf8_construct_path_name
    assert db.channel.book_names_format == "utf8"
    db.backend.construct_path_name = new_construct_path_name
    assert db.channel.book_names_format == "default"
    # 复原（fixture 内后续不再建书，避免影响其他用例）
    db.backend.construct_path_name = utf8_construct_path_name
