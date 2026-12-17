# -*- coding: utf-8 -*-
"""Phase 2 写路径 round-trip：fixture 副本上跑 Cache / LibraryDatabase 写面。

验证维度：写 → 新建 LibraryDatabase 读回（sqlite + gdad + get_metadata）
逐字段一致；目录改名的物理文件仍可访问。夹具库为 WSL 7.6 构建的 6 本库。
"""
import datetime
import io
import os
import shutil
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")
# 夹具库可由 MYBOOKS_TEST_LIB 覆盖（CI 用 tools/make_test_fixture.py 现建 7.6 库）
_SRC = os.environ.get("MYBOOKS_TEST_LIB") or os.path.join(_SPIKE, "library76")
_LIB = os.path.join(_SPIKE, "write-test-lib")
_BOOKS = os.environ.get("MYBOOKS_TEST_BOOKS") or os.path.join(_SPIKE, "fixture-books")
os.environ.setdefault("SHIM_CALIBRE_CONFIG_DIR",
                      os.path.join(_SPIKE, "shim-test-config"))
os.environ.setdefault("SHIM_CALIBRE_CACHE_DIR",
                      os.path.join(_SPIKE, "shim-test-cache"))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre.db.legacy import LibraryDatabase  # noqa: E402
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402

pytestmark = pytest.mark.skipif(
    not os.path.exists(os.path.join(_SRC, "metadata.db")),
    reason="夹具书库不存在：%s" % _SRC,
)

_EPUB1 = os.path.join(_BOOKS, "到灯塔去.epub")
_EPUB2 = os.path.join(_BOOKS, "吃吃白相相.epub")


def _jpeg():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 48), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def db():
    if os.path.isdir(_LIB):
        shutil.rmtree(_LIB)
    shutil.copytree(_SRC, _LIB)
    db = LibraryDatabase(_LIB)
    yield db
    db.channel.stop_server()
    db.close()


def fresh():
    """独立实例读取（不依赖被测对象缓存失效）。"""
    return LibraryDatabase(_LIB)


def test_set_field_standard(db):
    api = db.new_api
    assert api.set_field("title", {1: "Ph2 新标题"}) == {1}
    api.set_field("tags", {1: ["ph2tag", "第二标签"]})
    api.set_field("rating", {1: 8})
    api.set_field("comments", {1: "<p>ph2 comment</p>"})
    api.set_field("series", {1: "Ph2 Series"})
    api.set_field("series_index", {1: 2.5})
    api.set_field("#category", {1: "Ph2分类"})
    api.set_field("#book_count", {1: 3})

    db2 = fresh()
    mi = db2.get_metadata(1, index_is_id=True)
    assert mi.title == "Ph2 新标题"
    assert list(mi.tags) == ["ph2tag", "第二标签"]
    assert mi.rating == 8
    assert mi.comments == "<p>ph2 comment</p>"
    assert mi.series == "Ph2 Series"
    assert mi.series_index == 2.5
    assert mi.get("#category") == "Ph2分类"
    assert mi.get("#book_count") == 3

    g = db2.get_data_as_dict(ids=[1])[0]
    assert g["title"] == "Ph2 新标题"
    assert g["tags"] == ["ph2tag", "第二标签"]
    # title 改名触发目录改名（服务器 update_path），格式文件仍可读
    ap = db2.format_abspath(1, "EPUB", index_is_id=True)
    assert ap and os.path.exists(ap)
    assert mi.path != "Fu Ji Ni Ya _Wu Er Fu/Dao Deng Ta Qu (1)"
    db2.close()


def test_set_field_clear(db):
    api = db.new_api
    api.set_field("rating", {1: None})
    api.set_field("#category", {1: None})
    api.set_field("tags", {1: []})
    api.set_field("series", {1: None})

    db2 = fresh()
    mi = db2.get_metadata(1, index_is_id=True)
    assert mi.rating is None
    assert mi.get("#category") is None
    assert list(mi.tags) == []
    assert mi.series is None
    db2.close()


def test_series_string_with_index(db):
    db.new_api.set_field("series", {2: "Idx Series [4.5]"})
    db2 = fresh()
    mi = db2.get_metadata(2, index_is_id=True)
    assert mi.series == "Idx Series"
    assert mi.series_index == 4.5
    db2.close()


def test_set_metadata_force(db):
    mi = db.get_metadata(2, index_is_id=True)
    mi.title = "Ph2 元数据标题"
    mi.authors = ["新 作者", "Second Author"]
    mi.tags = ["meta_tag", "第二标签"]
    mi.rating = 6
    mi.publisher = "Ph2 Publisher"
    mi.comments = "<p>meta comment</p>"
    mi.series = "Meta Series"
    mi.series_index = 3.0
    mi.pubdate = datetime.datetime(2021, 5, 6, tzinfo=datetime.timezone.utc)
    mi.timestamp = datetime.datetime.now(datetime.timezone.utc)
    mi.set("isbn", "9780000000002")
    mi.set("#category", "MetaCat")
    mi.set("#book_count", 7)
    db.set_metadata(2, mi, force_changes=True)

    db2 = fresh()
    got = db2.get_metadata(2, index_is_id=True)
    assert got.title == "Ph2 元数据标题"
    assert got.authors == ["新 作者", "Second Author"]
    assert list(got.tags) == ["meta_tag", "第二标签"]
    assert got.rating == 6
    assert got.publisher == "Ph2 Publisher"
    assert got.comments == "<p>meta comment</p>"
    assert got.series == "Meta Series"
    assert got.series_index == 3.0
    assert got.pubdate.date() == datetime.date(2021, 5, 6)
    assert got.get_identifiers().get("isbn") == "9780000000002"
    assert got.get("#category") == "MetaCat"
    assert got.get("#book_count") == 7
    # get_metadata 真值面（Phase 2 补齐）
    assert got.id == 2
    assert got.application_id == 2
    assert "#category" in got.user_metadata
    db2.close()


def test_set_metadata_cover(db):
    data = _jpeg()
    mi = db.get_metadata(3, index_is_id=True)
    mi.cover_data = ("jpeg", data)
    db.set_metadata(3, mi)

    db2 = fresh()
    # 真值：get_cover 默认给 mi.cover 临时文件路径
    got = db2.get_metadata(3, index_is_id=True, get_cover=True)
    assert got.has_cover == "Yes"
    assert got.cover and os.path.exists(got.cover)
    try:
        os.remove(got.cover)  # 真值口径：临时文件由调用方清理
    except OSError:
        pass
    got_data = db2.get_metadata(3, index_is_id=True, get_cover=True,
                                cover_as_data=True)
    assert got_data.cover_data[0] == "jpeg"
    assert got_data.cover_data[1]
    path = os.path.join(_LIB, got.path, "cover.jpg")
    assert os.path.exists(path)
    assert db2.cover(3, index_is_id=True)
    db2.close()


def test_cache_set_cover(db):
    data = _jpeg()
    db.new_api.set_cover({4: data})
    db2 = fresh()
    assert db2.get_metadata(4, index_is_id=True).has_cover == "Yes"
    db2.close()
    db.new_api.set_cover({4: None})
    db2 = fresh()
    assert db2.get_metadata(4, index_is_id=True).has_cover == ""
    db2.close()


def test_create_import_add_remove_delete(db):
    mi = Metadata("Ph2 空书", ["空 作者"])
    mi.tags = ["empty_tag"]
    bid = db.create_book_entry(mi)
    assert bid
    db2 = fresh()
    got = db2.get_metadata(bid, index_is_id=True)
    assert got.title == "Ph2 空书"
    assert got.authors == ["空 作者"]
    assert list(got.tags) == ["empty_tag"]
    db2.close()

    # add_format（流对象、index_is_id=True 双形态）
    with open(_EPUB1, "rb") as f:
        assert db.add_format(bid, "EPUB", f, index_is_id=True) is True
    db2 = fresh()
    assert db2.new_api.formats(bid) == ("EPUB",)
    ap = db2.format_abspath(bid, "EPUB", index_is_id=True)
    assert ap and os.path.exists(ap)
    db2.close()

    # remove_formats（Cache 形态）：返回值只含实际删除的格式
    assert db.new_api.remove_formats({bid: ["EPUB"]}) == {bid: {"EPUB"}}
    db2 = fresh()
    assert db2.new_api.formats(bid) == ()
    assert not os.path.exists(ap)
    db2.close()

    # import_book：mi 元数据优先于文件内嵌元数据
    mi2 = Metadata("Ph2 导入书", ["导入 作者"])
    mi2.tags = ["import_tag"]
    bid2 = db.import_book(mi2, [_EPUB2])
    assert bid2 and bid2 != bid
    db2 = fresh()
    got = db2.get_metadata(bid2, index_is_id=True)
    assert got.title == "Ph2 导入书"
    assert got.authors == ["导入 作者"]
    assert db2.new_api.formats(bid2) == ("EPUB",)
    assert os.path.exists(db2.format_abspath(bid2, "EPUB", index_is_id=True))
    db2.close()

    # delete_book（垃圾桶删除）
    db.delete_book(bid2)
    db2 = fresh()
    assert db2.has_id(bid2) is False
    assert not db2.new_api.has_format(bid2, "EPUB")
    db2.close()


def test_set_tags_append(db):
    db.set_tags(5, ["x", "Y"])
    db.set_tags(5, ["y", "z"], append=True)
    db2 = fresh()
    got = db2.get_metadata(5, index_is_id=True)
    assert list(got.tags) == ["x", "Y", "z"]
    db2.close()


def test_rename_items(db):
    api = db.new_api
    api.set_field("#category", {6: "RenCat"})
    db2 = fresh()
    item_id = db2.new_api.get_item_id("#category", "RenCat")
    assert item_id
    db2.close()

    affected, id_map = db.new_api.rename_items("#category", {item_id: "RenCat2"})
    assert 6 in affected
    db2 = fresh()
    assert db2.get_metadata(6, index_is_id=True).get("#category") == "RenCat2"
    assert db2.new_api.get_item_id("#category", "RenCat2")
    db2.close()


def test_set_custom_legacy(db):
    # LibraryDatabase.set_custom(label 不带 #)
    db.set_custom(3, 9, label="book_count")
    db2 = fresh()
    assert db2.get_metadata(3, index_is_id=True).get("#book_count") == 9
    db2.close()


def test_ten_columns_and_custom_series():
    """P0 回归：10+ 自定义列（含 series 列）的 rec_index 布局必须来自 prefs。"""
    # calibredb 本地建列要求无 calibre-server 实例（singleinstance('db') 全局锁）
    from calibre._shim import channel as _channel

    for _ch in list(_channel._singletons.values()):
        _ch.stop_server()
    lib = os.path.join(_SPIKE, "write-test-10col")
    if os.path.isdir(lib):
        shutil.rmtree(lib)
    shutil.copytree(_SRC, lib)
    db = LibraryDatabase(lib)
    try:
        db.create_custom_column(label="word_count", name="Word Count",
                                datatype="int", is_multiple=False)
        db.create_custom_column(label="myseries", name="My Series",
                                datatype="series", is_multiple=False)
        db2 = LibraryDatabase(lib)
        try:
            fm = db2.field_metadata
            prefs = db2.channel.field_meta_all()
            # rec_index 必须来自 prefs 布局（不硬编码；7.6 与 9.x 基数不同）
            assert fm["#word_count"]["rec_index"] == \
                prefs["#word_count"]["rec_index"]
            assert fm["#myseries"]["rec_index"] == \
                prefs["#myseries"]["rec_index"]
            assert fm["#myseries_index"]["rec_index"] == \
                prefs["#myseries_index"]["rec_index"]
            # 尾部槽位 = 自定义列之后的连续 4 个，且不与任何自定义列相撞
            custom_recs = {m["rec_index"] for k, m in prefs.items()
                           if k.startswith("#") and m.get("rec_index") is not None}
            tail_recs = {fm[k]["rec_index"] for k in
                         ("ondevice", "marked", "series_sort", "in_tag_browser")}
            assert len(tail_recs) == 4
            assert not (custom_recs & tail_recs)
            assert max(tail_recs) == max(custom_recs) + 4
            expected_len = max(max(custom_recs), max(tail_recs)) + 1
            assert len(db2.new_api._ensure_rows()[0]) == expected_len
            db2.new_api.set_field("#word_count", {1: 4321})
            db2.new_api.set_field("#myseries", {1: "Probe Series [2.5]"})
        finally:
            db2.close()
        db3 = LibraryDatabase(lib)
        try:
            mi = db3.get_metadata(1, index_is_id=True)
            assert mi.get("#word_count") == 4321
            assert mi.get("#myseries") == "Probe Series"
            assert mi.get_extra("#myseries") == 2.5
            g = db3.get_data_as_dict(ids=[1])[0]
            assert g[10] == 4321            # colnum 10 = word_count
            assert g[11] == "Probe Series"  # colnum 11 = myseries
            # P2-2：自定义 series 列额外输出 "<colnum>_index" 键（链接表 extra）
            idx_key = "%d_index" % int(db3.field_metadata["#myseries"]["colnum"])
            assert g[idx_key] == 2.5
            # P2-5：series 的 index 槽 get_custom → field_for；get_custom_extra
            assert db3.get_custom(1, label="myseries_index",
                                  index_is_id=True) == 2.5
            assert db3.get_custom_extra(1, label="myseries",
                                        index_is_id=True) == 2.5
            assert db3.get_custom_and_extra(1, label="myseries",
                                            index_is_id=True) == \
                ("Probe Series", 2.5)
            assert db3.get_custom_extra(1, label="word_count",
                                        index_is_id=True) is None
        finally:
            db3.close()
    finally:
        db.channel.stop_server()
        db.close()


# ---------- Phase 2 review 回归（P0/P1） ----------

def test_space_library_import_and_search():
    """P0：书库目录名含空格时 library_id 必须 replace(' ','_')。

    calibre-server 的 library_id = basename.replace(' ', '_')
    （srv/library_broker.py library_id_from_path）；用原始 basename 会让
    /cdb/cmd/add（strict）404、/ajax/search 404 被吞成空集。
    """
    lib = os.path.join(_SPIKE, "write-test-space lib")
    if os.path.isdir(lib):
        shutil.rmtree(lib)
    shutil.copytree(_SRC, lib)
    db = LibraryDatabase(lib)
    try:
        bid = db.create_book_entry(Metadata("Space 标题", ["Space 作者"]))
        assert bid
        ids = db.search_getting_ids('title:"Space 标题"', "")
        assert bid in ids
        got = db.get_data_as_dict(ids=[bid])[0]
        assert got["title"] == "Space 标题"
    finally:
        db.channel.stop_server()
        db.close()


def test_set_metadata_empty_authors(db):
    """作者全清空 → Unknown（real cache.py:1843），且不能抛 NameError。"""
    mi = db.get_metadata(1, index_is_id=True)
    mi.authors = []
    db.set_metadata(1, mi, force_changes=True)
    db2 = fresh()
    assert list(db2.get_metadata(1, index_is_id=True).authors) == ["Unknown"]
    db2.close()


def test_tag_case_change_guard(db):
    """allow_case_change=False：不得改掉共享 item 的既有大小写。"""
    api = db.new_api
    api.set_field("tags", {2: ["CaseTag"]}, allow_case_change=False)
    api.set_field("tags", {3: ["casetag"]}, allow_case_change=False)
    db2 = fresh()
    assert list(db2.get_metadata(2, index_is_id=True).tags) == ["CaseTag"]
    assert list(db2.get_metadata(3, index_is_id=True).tags) == ["CaseTag"]
    db2.close()

    # allow_case_change=True 才与真值一致地改 item 名（影响所有共享书）
    api.set_field("tags", {3: ["casetag"]}, allow_case_change=True)
    db3 = fresh()
    assert list(db3.get_metadata(2, index_is_id=True).tags) == ["casetag"]
    db3.close()


def test_gif_cover_converted(db):
    """GIF/BMP 封面：服务器只收 jpeg/png，shim 需先转 JPEG（real 用 Qt 转）。"""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("P", (24, 32), 3).save(buf, "GIF")
    mi = db.get_metadata(4, index_is_id=True)
    mi.cover_data = ("gif", buf.getvalue())
    db.set_metadata(4, mi)

    db2 = fresh()
    got = db2.get_metadata(4, index_is_id=True)
    assert got.has_cover == "Yes"
    cover_path = os.path.join(_LIB, got.path, "cover.jpg")
    assert os.path.exists(cover_path)
    db2.close()


def test_create_book_entry_unicode_duplicate(db):
    """非 ASCII 标题判重（真值 icu_lower，SQLite lower 只折 ASCII）。"""
    mi = Metadata("Книга Тест", ["Автор Тест"])
    first = db.create_book_entry(mi)
    assert first
    assert db.create_book_entry(mi, add_duplicates=False) is None
    db.delete_book(first)


def test_string_to_authors_escape():
    from calibre.db.legacy import _string_to_authors

    assert _string_to_authors("A & B") == ["A", "B"]
    assert _string_to_authors("A && B") == ["A & B"]
    assert _string_to_authors("Jane Doe and John Smith") == [
        "Jane Doe", "John Smith"]


# ---------- P1-1 / P1-2 回归（无 prefs 布局、多值自定义列） ----------

def _stop_all_channels():
    from calibre._shim import channel as _channel

    for _ch in list(_channel._singletons.values()):
        _ch.stop_server()


def test_no_prefs_dynamic_tail_layout():
    """P1-1：删除 prefs.field_metadata 后，10+ 列（含 series）的尾部 rec 必须
    动态跟在自定义列之后；#word_count 不能被 ondevice 槽覆盖，#xxx_index 槽
    必须进入 field_map 并写出 series extra。"""
    _stop_all_channels()
    lib = os.path.join(_SPIKE, "write-test-noprefs-10col")
    if os.path.isdir(lib):
        shutil.rmtree(lib)
    shutil.copytree(_SRC, lib)
    db = LibraryDatabase(lib)
    try:
        # 夹具已有 9 列；再加 series + int → 11 列（足以撞上硬编码 31-34）
        db.create_custom_column(label="myseries", name="My Series",
                                datatype="series", is_multiple=False)
        db.create_custom_column(label="word_count", name="Word Count",
                                datatype="int", is_multiple=False)
        db2 = LibraryDatabase(lib)
        try:
            db2.new_api.set_field("#myseries", {1: "Probe Series [2.5]"})
            db2.new_api.set_field("#word_count", {1: 4321})
        finally:
            db2.channel.stop_server()
            db2.close()
    finally:
        db.channel.stop_server()
        db.close()

    # 删除 prefs 的 field_metadata（模拟 9.x 升级库 / 布局缺失）
    import sqlite3

    conn = sqlite3.connect(os.path.join(lib, "metadata.db"))
    try:
        conn.execute("DELETE FROM preferences WHERE key='field_metadata'")
        conn.commit()
    finally:
        conn.close()

    db3 = LibraryDatabase(lib)
    try:
        assert not db3.channel.field_meta_all()  # 确实没有 prefs 布局
        fm = db3.field_metadata
        fmap = db3.channel.field_map()
        custom_recs = set()
        for key, meta in fm.items():
            if not str(key).startswith("#"):
                continue
            if meta.get("rec_index") is not None:
                custom_recs.add(meta["rec_index"])
        tail_recs = {fm[k]["rec_index"] for k in
                     ("ondevice", "marked", "series_sort", "in_tag_browser")}
        assert len(tail_recs) == 4
        assert not (custom_recs & tail_recs)  # 尾部不得与自定义列相撞
        assert max(tail_recs) == max(custom_recs) + 4
        # 自定义 series 的 "<colnum>_index" 槽进入 field_map
        series_colnum = int(fm["#myseries"]["colnum"])
        idx_rec = fm["#myseries_index"]["rec_index"]
        assert fmap["%d_index" % series_colnum] == idx_rec
        # 10+ 列时最后一列的值必须保留（旧实现被 ondevice 覆盖）
        assert db3.new_api.field_for("#word_count", 1) == 4321
        assert db3.new_api.field_for("#myseries", 1) == "Probe Series"
        assert db3.new_api.field_for("#myseries_index", 1) == 2.5
        g = db3.get_data_as_dict(ids=[1])[0]
        assert g[series_colnum] == "Probe Series"
        assert g[int(fm["#word_count"]["colnum"])] == 4321
        # 行长度覆盖所有 rec（含尾部）
        rows = db3.new_api._ensure_rows()
        assert rows and all(len(row) == max(custom_recs | tail_recs) + 1
                            for row in rows)
    finally:
        db3.channel.stop_server()
        db3.close()


def test_multi_value_custom_column():
    """P1-2：text/is_multiple 自定义列的多值不能后值覆盖前值。

    真值口径：field_for → tuple、get_metadata/#value# → list、
    get_data_as_dict 行内 → cache_to_list 拼接串、get_custom → list。
    """
    _stop_all_channels()
    lib = os.path.join(_SPIKE, "write-test-multival")
    if os.path.isdir(lib):
        shutil.rmtree(lib)
    shutil.copytree(_SRC, lib)
    db = LibraryDatabase(lib)
    try:
        db.create_custom_column(label="mult", name="Multi Values",
                                datatype="text", is_multiple=True)
        db2 = LibraryDatabase(lib)
        try:
            colnum = int(db2.field_metadata["#mult"]["colnum"])
            db2.new_api.set_field("#mult", {1: ["甲", "乙"]})
        finally:
            db2.channel.stop_server()
            db2.close()
    finally:
        db.channel.stop_server()
        db.close()

    db3 = LibraryDatabase(lib)
    try:
        assert db3.new_api.field_for("#mult", 1) == ("甲", "乙")
        assert db3.get_metadata(1, index_is_id=True).get("#mult") == ["甲", "乙"]
        assert db3.get_custom(1, label="mult", index_is_id=True) == ["甲", "乙"]
        g = db3.get_data_as_dict(ids=[1])[0]
        assert g[colnum] == "甲|乙"
        # M6：多值列无值时真值 gdad 是 None（不是 ""）；field_for 是空 tuple
        g2 = db3.get_data_as_dict(ids=[2])[0]
        assert g2[colnum] is None
        assert db3.new_api.field_for("#mult", 2) == ()
        ism = db3.field_metadata["#mult"]["is_multiple"]
        assert ism == {"cache_to_list": "|", "ui_to_list": ",",
                       "list_to_ui": ", "}
        # 写路径语义不变：重新赋值后读回（仍走 /cdb/set-fields）
        db3.new_api.set_field("#mult", {1: ["丙"]})
        assert db3.new_api.field_for("#mult", 1) == ("丙",)
        # M1：值本身含 "|" 也必须原样保留（不能从行内拼接串回拆）
        db3.new_api.set_field("#mult", {1: ["a|b", "c"]})
        assert db3.new_api.field_for("#mult", 1) == ("a|b", "c")
        assert db3.get_custom(1, label="mult", index_is_id=True) == ["a|b", "c"]
        assert db3.get_metadata(1, index_is_id=True).get("#mult") == ["a|b", "c"]
    finally:
        db3.channel.stop_server()
        db3.close()
