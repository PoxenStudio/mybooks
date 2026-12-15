# -*- coding: utf-8 -*-
"""shim 读门面冒烟：对夹具书库（library76 副本）跑关键读路径。

环境门槛（缺则 skip）：
- SPIKE_LIB_DIR 指向夹具库（默认 _spike-lib/library76 存在即跑）
- 本机有 calibre bin（SHIM_CALIBRE_BIN 或 C:/Program Files/Calibre2）
"""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# calibre 子进程配置/缓存必须可写（受限环境下会自动回退，但测试固定落工作区）
_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")
os.environ.setdefault("SHIM_CALIBRE_CONFIG_DIR",
                      os.path.join(_SPIKE, "shim-test-config"))
os.environ.setdefault("SHIM_CALIBRE_CACHE_DIR",
                      os.path.join(_SPIKE, "shim-test-cache"))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre.db.legacy import LibraryDatabase  # noqa: E402

_LIB = os.environ.get(
    "SPIKE_LIB_DIR",
    os.path.join(os.path.dirname(REPO), "_spike-lib", "library76"),
)
pytestmark = pytest.mark.skipif(
    not os.path.exists(os.path.join(_LIB, "metadata.db")),
    reason=f"夹具书库不存在：{_LIB}",
)


@pytest.fixture(scope="module")
def db():
    db = LibraryDatabase(_LIB)
    yield db
    db.channel.stop_server()
    db.close()


def test_gdad_shape(db):
    books = db.get_data_as_dict()
    assert len(books) >= 6
    b = books[0]
    for key in ("id", "title", "authors", "tags", "rating", "timestamp",
                "available_formats", "cover", "size"):
        assert key in b, key
    # 自定义列以 colnum int 为键且全部出现
    colnums = [k for k in b if isinstance(k, int)]
    assert len(colnums) == 9
    # sort 顺序默认行序（id 升）
    ids = [x["id"] for x in books]
    assert ids == sorted(ids)


def test_custom_column_seed(db):
    books = db.get_data_as_dict(ids=[1])
    b = books[0]
    assert b[1] == "测试分类甲"  # #category colnum=1
    assert b[3] == 3  # #book_count colnum=3
    assert b[4] == 1  # #book_type colnum=4
    assert b[8] == "译甲&译乙"  # #translators colnum=8


def test_search_passthrough(db):
    db.channel.ensure_server()
    assert 1 in db.search_getting_ids('#category:"=测试分类甲"', "")
    assert db.search_getting_ids("foo:::bar", "") == []  # 非法=空 list 不报错


def test_sort_stable_desc(db):
    db.sort(field="timestamp", ascending=False)
    ids = [b["id"] for b in db.get_data_as_dict()]
    # 真值锚点（recorder76.json，6 本夹具）：同秒入库组内稳定回退行序
    assert ids == [3, 4, 5, 1, 2, 6]
    db.sort(field="timestamp", ascending=True)


def test_get_custom_and_formats(db):
    assert db.get_custom(1, label="category", index_is_id=True) == "测试分类甲"
    assert db.formats(1, index_is_id=True) == "EPUB"
    path = db.format_abspath(1, "EPUB", index_is_id=True)
    assert path and os.path.exists(path)


def test_field_metadata(db):
    fm = db.field_metadata
    assert "#category" in fm
    assert fm["#category"]["colnum"] == 1
    assert len(fm.sortable_field_keys()) == 35


def test_books_with_same_title(db):
    mi = db.get_metadata(1, index_is_id=True)
    same = db.books_with_same_title(mi)
    assert 1 in same


def test_all_field_names(db):
    api = db.new_api
    tags = api.all_field_names("tags")
    assert isinstance(tags, frozenset) and tags
    authors = api.all_field_names("authors")
    assert isinstance(authors, frozenset) and authors
    assert "EPUB" in api.all_field_names("formats")


def test_get_item_id_languages_uses_code(db):
    rows = db.channel.sql("SELECT id, lang_code FROM languages")
    if not rows:
        pytest.skip("夹具库无 languages")
    item_id, code = rows[0]
    assert db.new_api.get_item_id("languages", code) == item_id
    # 显示名（Chinese）真值不匹配
    assert db.new_api.get_item_id("languages", "Chinese") is None


def test_index_and_cache_get_metadata_signature(db):
    rows = db.get_data_as_dict()
    first_id = rows[0]["id"]
    mi = db.get_metadata(0, index_is_id=False)
    assert mi.id == first_id
    # Cache.get_metadata 第二位置参是 get_cover（真值签名）
    assert db.new_api.get_metadata(1, False).id == 1
