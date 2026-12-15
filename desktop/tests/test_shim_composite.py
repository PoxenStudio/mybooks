# -*- coding: utf-8 -*-
"""composite 自定义列（P2-3）+ server bridge 读命令。

离线用例（无 calibre）：build_rows 行槽 / _value_for 不拆 / 分类条目 /
get_books_for_category / composite_values 失败降级 / server_plugin 命令。

真值依据（WSL calibre 7.6 探针）：
- composite 值只能由 calibre 模板引擎算，shim 经 server 进程
  `Cache.composite_for` 批量取；
- `field_for`/`get_metadata().get()` 返回整串（即使 is_multiple=True 也不拆）；
- 只有 display.make_category 的 composite 进 get_categories，条目 id 是值
  字符串、is_editable=False；自定义分类键按 label 字母序；
- get_books_for_category 按渲染值匹配（is_multiple 按 cache_to_list 拆）。

集成用例：需要带 composite 列的夹具书库（MYBOOKS_TEST_LIB 或
desktop/_spike-lib/library76），无夹具自动 skip。
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")
_SRC = os.environ.get("MYBOOKS_TEST_LIB") or os.path.join(_SPIKE, "library76")
os.environ.setdefault("SHIM_CALIBRE_CONFIG_DIR",
                      os.path.join(_SPIKE, "shim-test-config"))
os.environ.setdefault("SHIM_CALIBRE_CACHE_DIR",
                      os.path.join(_SPIKE, "shim-test-cache"))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre._shim import server_plugin  # noqa: E402
from calibre._shim.channel import STANDARD_FIELD_MAP, Channel, ChannelError  # noqa: E402
from calibre._shim.fieldmeta import FieldMetadata  # noqa: E402
from calibre.db.cache import Cache  # noqa: E402
from calibre.db.legacy import LibraryDatabase  # noqa: E402


# ---------- 离线：server_plugin 命令 ----------

def test_server_plugin_composite_values():
    class _DB:
        def all_book_ids(self):
            return frozenset({2, 1})

        def composite_for(self, name, bid):
            if name == "#comp":
                return "v%d" % bid
            return ""

    assert server_plugin._composite_values(
        _DB(), None, ["#comp", "#nope"]) == {
        "#comp": [[1, "v1"], [2, "v2"]],
        "#nope": [[1, ""], [2, ""]],
    }
    # book_ids 指定时只取这些书（且排序去重）
    assert server_plugin._composite_values(
        _DB(), None, ["#comp"], [2]) == {"#comp": [[2, "v2"]]}
    assert server_plugin.BRIDGE_VERSION >= 2


def test_server_plugin_one_get_metadata_per_book():
    """M5：多列时每本书只取一次 get_metadata（book 外层、names 内层）。"""
    seen = []

    class _DB:
        def all_book_ids(self):
            return {1, 2}

        def get_metadata(self, bid, **kwargs):
            seen.append(int(bid))
            return object()

        def composite_for(self, name, bid, mi=None):
            return "%s@%d" % (name, bid)

    ans = server_plugin._composite_values(
        _DB(), None, ["#a", "#b", "#c"])
    assert seen == [1, 2]  # 每本书一次
    assert ans["#a"] == [[1, "#a@1"], [2, "#a@2"]]
    assert ans["#c"] == [[1, "#c@1"], [2, "#c@2"]]


def test_server_plugin_single_column_skips_get_metadata():
    seen = []

    class _DB:
        def all_book_ids(self):
            return {1}

        def get_metadata(self, bid, **kwargs):
            seen.append(bid)
            return object()

        def composite_for(self, name, bid):
            return "v"

    assert server_plugin._composite_values(
        _DB(), None, ["#a"]) == {"#a": [[1, "v"]]}
    assert seen == []  # 单列直接 composite_for(name, bid)


def test_install_cmd_readonly_flag():
    try:
        server_plugin._install_cmd("mybooks_test_ro", lambda db, notify: {},
                                   readonly=True)
        mod = sys.modules["calibre.db.cli.cmd_mybooks_test_ro"]
        assert mod.readonly is True
        assert mod.version == 0
        assert callable(mod.implementation)
    finally:
        sys.modules.pop("calibre.db.cli.cmd_mybooks_test_ro", None)


# ---------- 离线：Channel.composite_values 缓存/降级 ----------

def _bare_channel(book_ids=(1, 2)):
    """裸 Channel（不碰 calibre）：server 视为运行中、bridge v2 可用。"""
    ch = object.__new__(Channel)
    ch.library = os.path.join(os.environ.get("TEMP", "/tmp"), "shim-comp-lib")
    ch.write_seq = 0
    ch.db_mtime = lambda: 1.0
    ch._external = True
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._comp_lock = None
    ch._comp_cache = {}
    ch._comp_fail = {}
    ch._proc = None
    ch.sql = lambda query, args=(): [(bid,) for bid in book_ids]
    return ch


def test_composite_values_success_and_cache():
    ch = _bare_channel()
    calls = []

    def fake_cmd(cmd, args, timeout=120):
        calls.append((cmd, args))
        return {"#comp": [[1, "X"], [2, "Y"]]}

    ch.cdb_read_cmd = fake_cmd
    assert Channel.composite_values(ch, ["#comp"]) == {
        "#comp": {1: "X", 2: "Y"}}
    # 全库请求：先 SELECT id FROM books，再按 id 列表走 bridge
    assert calls == [("mybooks_composite_values", [["#comp"], [1, 2]])]
    # 同 key 命中 per-name 缓存（不重复请求）
    assert Channel.composite_values(ch, ["#comp"]) == {
        "#comp": {1: "X", 2: "Y"}}
    assert len(calls) == 1
    # 显式单书命中全库缓存 → 只回子集，不再发 RPC
    assert Channel.composite_values(ch, ["#comp"], book_ids=[2]) == {
        "#comp": {2: "Y"}}
    assert len(calls) == 1
    # write_seq 变化 → 缓存失效重取
    ch.write_seq += 1
    Channel.composite_values(ch, ["#comp"])
    assert len(calls) == 2


def test_composite_values_returns_isolated_dicts():
    """M2：返回给调用方的缓存 dict 是拷贝，外部修改不得污染缓存。"""
    ch = _bare_channel()
    ch.cdb_read_cmd = lambda cmd, args, timeout=120: {
        "#comp": [[1, "X"]]}
    got = Channel.composite_values(ch, ["#comp"])
    got["#comp"][1] = "polluted"
    assert Channel.composite_values(ch, ["#comp"]) == {"#comp": {1: "X"}}


def test_composite_values_book_ids_sorted():
    ch = _bare_channel()
    seen = []

    def fake_cmd(cmd, args, timeout=120):
        names = list(args[0])
        ids = list(args[1] or [])
        seen.append(args)
        return {name: [[bid, "v%d" % bid] for bid in ids]
                for name in names}

    ch.cdb_read_cmd = fake_cmd
    assert Channel.composite_values(
        ch, ["#comp"], book_ids=[2, 1, 2]) == {
        "#comp": {1: "v1", 2: "v2"}}
    # 排序去重后的 id 列表传给 bridge
    assert seen == [[["#comp"], [1, 2]]]
    # 显式 ids 命中已缓存值：不再发 RPC
    seen.clear()
    assert Channel.composite_values(ch, ["#comp"], book_ids=[2]) == {
        "#comp": {2: "v2"}}
    assert seen == []
    # 显式 ids 只缓存局部：全库请求仍要补齐缺失 id（不缓存成全库）
    ch2 = _bare_channel()
    seen2 = []

    def fake_cmd2(cmd, args, timeout=120):
        names = list(args[0])
        ids = list(args[1] or [])
        seen2.append(args)
        return {name: [[bid, "v%d" % bid] for bid in ids]
                for name in names}

    ch2.cdb_read_cmd = fake_cmd2
    assert Channel.composite_values(ch2, ["#comp"], book_ids=[2]) == {
        "#comp": {2: "v2"}}
    assert seen2 == [[["#comp"], [2]]]
    assert Channel.composite_values(ch2, ["#comp"]) == {
        "#comp": {1: "v1", 2: "v2"}}
    assert seen2 == [[["#comp"], [2]], [["#comp"], [1]]]  # 全库仍要补齐


def test_composite_values_chunked():
    """M5：>2000 个 id 必须分 chunk 调 bridge。"""
    ch = _bare_channel(book_ids=range(1, 4501))
    chunks = []

    def fake_cmd(cmd, args, timeout=120):
        chunks.append(list(args[1]))
        return {"#comp": [[bid, "v"] for bid in args[1]]}

    ch.cdb_read_cmd = fake_cmd
    got = Channel.composite_values(ch, ["#comp"])
    assert [len(c) for c in chunks] == [2000, 2000, 500]
    assert len(got["#comp"]) == 4500
    # 合并后的全库缓存再次命中，不再 RPC
    Channel.composite_values(ch, ["#comp"])
    assert sum(len(c) for c in chunks) == 4500


def test_composite_values_failure_degrades_then_recovers():
    """M3：失败不入成功缓存；60s TTL 内不重试；TTL 后/恢复后能重取。"""
    ch = _bare_channel()
    calls = []

    def boom(cmd, args, timeout=120):
        calls.append(cmd)
        raise ChannelError("HTTP 500 boom")

    ch.cdb_read_cmd = boom
    assert Channel.composite_values(ch, ["#comp"]) == {}
    assert Channel.composite_values(ch, ["#comp"]) == {}
    assert len(calls) == 1  # TTL 负缓存，不无限重试
    # TTL 过期后可恢复（fake 改为成功）
    ch._comp_fail["#comp"] = ((1.0, 0), 0.0)  # 手动到期
    ch.cdb_read_cmd = lambda cmd, args, timeout=120: {"#comp": [[1, "X"]]}
    assert Channel.composite_values(ch, ["#comp"]) == {"#comp": {1: "X"}}
    assert "#comp" not in ch._comp_fail


def test_composite_values_bridge_v1_skipped():
    """P2-8：旧 bridge（v1）没有 composite_values，直接跳过不发 404。"""
    ch = _bare_channel()
    ch.bridge_version = 1
    calls = []
    ch.cdb_read_cmd = lambda cmd, args, timeout=120: calls.append(cmd) or {}
    assert Channel.composite_values(ch, ["#comp"]) == {}
    assert calls == []


def test_composite_values_no_server_warms_background(monkeypatch):
    """M4：server 未运行时不发 RPC、返回 {}，并触发后台预热。"""
    ch = _bare_channel()
    ch._external = False
    ch._proc = None
    calls, warmed = [], []
    warmed_ev = threading.Event()

    def fake_start_server(timeout=90):
        warmed.append(True)
        warmed_ev.set()
        return True

    ch.cdb_read_cmd = lambda cmd, args, timeout=120: calls.append(cmd) or {}
    ch.start_server = fake_start_server
    assert Channel.composite_values(ch, ["#comp"]) == {}
    assert calls == []  # 不阻塞读路径
    assert not ch._comp_fail  # 未运行不写失败缓存
    assert warmed_ev.wait(10.0), "后台预热未在 10s 内调用 start_server"
    assert warmed == [True]
    assert ch._comp_cache == {}  # 预热不写成功缓存（下一次读重取）


def test_composite_values_concurrent_names_complete():
    """M2/M5：多线程压力下每个调用都拿到正确的 name 集合，无竞态遗漏。"""
    ch = _bare_channel(book_ids=(1, 2))
    lock = threading.Lock()
    failed = []
    n_workers = 16
    lookup_barrier = threading.Barrier(n_workers)
    rpc_barrier = threading.Barrier(n_workers)

    def fake_cmd(cmd, args, timeout=120):
        names = list(args[0])
        ids = list(args[1] or [])
        # 所有 worker 都进入 RPC 后才继续：确保并发命中同一未缓存 key
        rpc_barrier.wait(timeout=15)
        with lock:
            # 轮换失败/成功，制造缓存竞态
            fake_cmd.n += 1
            if fake_cmd.n % 5 == 0:
                failed.append(fake_cmd.n)
                raise ChannelError("HTTP 500 flake")
        time.sleep(0.01)  # 模拟桥接 RPC 延迟
        return {name: [[bid, "%s-%d" % (name, bid)] for bid in ids]
                for name in names}

    fake_cmd.n = 0
    ch.cdb_read_cmd = fake_cmd
    errors, results = [], []

    def worker(i):
        try:
            # 所有 worker 在进入缓存查找前对齐，避免被串行化后只打一次 RPC
            lookup_barrier.wait(timeout=15)
            results.append(Channel.composite_values(
                ch, ["#a", "#b"], book_ids=[1, 2]))
        except Exception as e:  # pragma: no cover - 断言信息更好看
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,))
               for i in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert failed  # 至少覆盖到一次 bridge 失败
    for res in results:
        # 失败调用允许空，但成功的调用两个 name 必须都在
        if res.get("#a"):
            assert set(res) == {"#a", "#b"}
            assert res["#a"][1] == "#a-1"
            assert res["#b"][2] == "#b-2"
    assert any(res.get("#a") for res in results)


# ---------- 离线：build_rows / _value_for / gdad ----------

class _RowsChannel(Channel):
    """build_rows 桩：两列自定义列（#comp composite + #note text）。"""

    def __init__(self):
        self.write_seq = 0
        self.comp_calls = []
        self.custom_calls = []
        self.comp_result = {"#comp": {1: "StdSeries, ProbeOne"}}

    def db_mtime(self):
        return 2.0

    def custom_field_meta(self):
        return {
            "#comp": {"colnum": 1, "datatype": "composite", "rec_index": 22,
                      "label": "comp",
                      "is_multiple": {"cache_to_list": ",", "ui_to_list": ",",
                                      "list_to_ui": ", "}},
            "#note": {"colnum": 2, "datatype": "text", "rec_index": 23,
                      "label": "note", "is_multiple": {}},
        }

    def field_map(self):
        fmap = dict(STANDARD_FIELD_MAP)
        fmap[1] = 22
        fmap[2] = 23
        fmap.update({"ondevice": 24, "marked": 25, "series_sort": 26,
                     "in_tag_browser": 27})
        return fmap

    def row_len(self):
        return 28

    def sql(self, query, args=()):
        if query.startswith("SELECT id, title, sort"):
            return [(1, "ProbeOne", "ProbeOne", "2020-01-01 00:00:00+00:00",
                     "2020-01-01 00:00:00+00:00", "uuid-1", 1.0, "Jia",
                     "Jia/ProbeOne (1)", "2020-01-01 00:00:00+00:00", 1)]
        if "FROM data ORDER BY id" in query:
            return [(1, "EPUB")]
        if "MAX(uncompressed_size)" in query:
            return [(1, 100)]
        return []

    def _custom_col_values(self, colnum):
        self.custom_calls.append(int(colnum))
        # M6：单值列直接给标量（不再包单元素 list）
        return {1: "nv"} if int(colnum) == 2 else {}

    def _custom_col_extra(self, colnum):
        return {}

    def composite_values(self, names, book_ids=None):
        self.comp_calls.append((list(names), book_ids))
        return self.comp_result


def test_build_rows_composite_slot():
    ch = _RowsChannel()
    rows = Channel.build_rows(ch)
    assert len(rows) == 1
    # composite 行槽 = server 渲染整串；无值=''
    assert rows[0][22] == "StdSeries, ProbeOne"
    assert rows[0][23] == "nv"  # 普通自定义列不受影响
    # 一次批量请求，只请求本批书的 id（M5）
    assert ch.comp_calls == [(["#comp"], [1])]
    assert 1 not in ch.custom_calls  # composite 不走存储表拼接分支


def test_build_rows_composite_no_calibre_falls_back_empty():
    ch = _RowsChannel()
    ch.comp_result = {}
    rows = Channel.build_rows(ch)
    assert rows[0][22] == ""
    assert rows[0][23] == "nv"


class _LiveCompositeChannel(_RowsChannel):
    """真实 Channel.composite_values 路径（但 server 未运行/无 RPC）。"""

    composite_values = Channel.composite_values


def test_build_rows_no_server_no_rpc_and_warms():
    """M4：server 未运行时 build_rows 不发 RPC，composite 槽为 ''，并后台预热。"""
    ch = _LiveCompositeChannel()
    ch.library = os.path.join(os.environ.get("TEMP", "/tmp"), "shim-comp-lib")
    ch._external = False
    ch._proc = None
    ch.bridge_available = None
    ch.bridge_version = 0
    ch._comp_lock = threading.Lock()
    ch._comp_cache = {}
    ch._comp_fail = {}
    ch._comp_last_warn = None
    ch._warm_inflight = False
    ch._warm_next_try = 0.0
    calls, warmed = [], []
    warmed_ev = threading.Event()

    def fake_start_server(timeout=90):
        warmed.append(True)
        warmed_ev.set()
        return True

    ch.cdb_read_cmd = lambda cmd, args, timeout=120: calls.append(cmd) or {}
    ch.start_server = fake_start_server
    rows = Channel.build_rows(ch)
    assert rows[0][22] == ""
    assert calls == []
    assert warmed_ev.wait(10.0), "后台预热未在 10s 内调用 start_server"
    assert warmed == [True]


def test_start_server_notes_write_after_start():
    """M4：start_server 从「未运行」→「运行」后递增 write_seq（缓存失效依据）。"""
    class _Ch(Channel):
        def __init__(self):
            self.write_seq = 0
            self.write_lock = threading.RLock()
            self._proc = None
            self._external = False
            self._spawned_server = False
            self.calls = []

        def _start_server(self, timeout=90):
            self.calls.append(timeout)
            # 对齐真实 _start_server：入口重置，仅实际 spawn 时置位
            self._spawned_server = False
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._proc = type("_P", (), {"poll": lambda self: None})()
            self._spawned_server = True
            return True

    ch = object.__new__(_Ch)
    # 直接构造（绕过 __init__ 的文件系统副作用）
    ch.write_seq = 0
    ch.write_lock = threading.RLock()
    ch._proc = None
    ch._external = False
    ch._spawned_server = False
    ch.calls = []
    ok = Channel.start_server(ch, timeout=7)
    assert ok is True
    assert ch.calls == [7]
    assert ch.write_seq == 1
    # 已在运行：再次调用不再递增
    assert Channel.start_server(ch, timeout=7) is True
    assert ch.write_seq == 1


def test_value_for_composite_never_splits():
    meta = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp",
                  "is_multiple": {"cache_to_list": ","}},
        "#note": {"is_custom": True, "colnum": 2, "datatype": "text",
                  "rec_index": 23, "label": "note",
                  "is_multiple": {"cache_to_list": "|"}},
    })
    cache = type("_C", (), {"field_metadata": meta})()
    row = [None] * 35
    row[22] = "StdSeries, ProbeOne"
    row[23] = "甲|乙"
    assert Cache._value_for(cache, row, "#comp") == "StdSeries, ProbeOne"
    assert Cache._value_for(cache, row, "#note") == ("甲", "乙")
    row[22] = None
    assert Cache._value_for(cache, row, "#comp") == ""


def test_get_data_as_dict_composite_not_split():
    ch = _RowsChannel()
    rows = Channel.build_rows(ch)
    lib = object.__new__(LibraryDatabase)
    lib.channel = ch
    lib.library_path = "C:/fake-lib"
    lib.data = type("_D", (), {
        "_rows": rows,
        "_ensure_rows": lambda self: None,
        "_format_names": lambda self: {1: {"EPUB": "ProbeOne - Jia"}},
    })()
    g = LibraryDatabase.get_data_as_dict(lib, ids=[1])[0]
    assert g[1] == "StdSeries, ProbeOne"
    assert isinstance(g[1], str)


def test_get_data_as_dict_series_index_and_empty_multi():
    """P2-2 + M6：自定义 series 的 "<colnum>_index" 键；空多值 gdad 是 None。

    真值（WSL 7.6 探针）：值 ['a|b','c'] → 行内 "a|b|c"；无值 → None；
    custom series 列额外输出 "%d_index" 键（链接表 extra，无值也是 None）。
    """
    class _GdadChannel:
        def custom_field_meta(self):
            return {
                "#mult": {"colnum": 1, "datatype": "text", "rec_index": 22,
                          "label": "mult",
                          "is_multiple": {"cache_to_list": "|",
                                          "ui_to_list": ",",
                                          "list_to_ui": ", "}},
                "#mser": {"colnum": 2, "datatype": "series", "rec_index": 23,
                          "label": "mser", "is_multiple": {}},
                "#mser_index": {"colnum": None, "datatype": "float",
                                "rec_index": 24, "label": "mser_index",
                                "is_multiple": {}},
            }

        def field_map(self):
            fmap = dict(STANDARD_FIELD_MAP)
            fmap[1] = 22
            fmap[2] = 23
            fmap["2_index"] = 24
            fmap.update({"ondevice": 25, "marked": 26, "series_sort": 27,
                         "in_tag_browser": 28})
            return fmap

    nrows = max(STANDARD_FIELD_MAP.values()) + 9
    row1 = [None] * nrows
    row2 = [None] * nrows
    for row, bid in ((row1, 1), (row2, 2)):
        row[0] = bid
        row[1] = "T%d" % bid
        row[11] = "T%d" % bid
        row[12] = "A"
        row[2], row[6], row[8], row[9] = "", "", None, None
        row[13], row[14] = "", "A/T%d (%d)" % (bid, bid)
    row1[22] = "a|b|c"
    row1[23], row1[24] = "Probe", 2.5
    # 真值：无值 → None（不是 ""）；series index 键存在且为 None
    lib = object.__new__(LibraryDatabase)
    lib.channel = _GdadChannel()
    lib.library_path = "C:/fake-lib"
    lib.data = type("_D", (), {
        "_rows": [row1, row2],
        "_ensure_rows": lambda self: None,
        "_format_names": lambda self: {},
    })()
    g1 = LibraryDatabase.get_data_as_dict(lib, ids=[1])[0]
    g2 = LibraryDatabase.get_data_as_dict(lib, ids=[2])[0]
    assert g1[1] == "a|b|c"
    assert g1[2] == "Probe"
    assert g1["2_index"] == 2.5
    assert g2[1] is None
    assert g2["2_index"] is None
    assert "1_index" not in g1  # 普通自定义列没有 index 键


def test_composite_for_truth_semantics():
    """P2-6：未知列 default；非 composite → AttributeError；单书只请求单 id。"""
    calls = []

    class _Ch:
        def composite_values(self, names, book_ids=None):
            calls.append((list(names), list(book_ids or [])))
            return {"#comp": {bid: "X" for bid in (book_ids or [])}}

    cache = object.__new__(Cache)
    cache._ch = _Ch()
    cache._fm = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp", "is_multiple": {}},
        "#note": {"is_custom": True, "colnum": 2, "datatype": "text",
                  "rec_index": 23, "label": "note", "is_multiple": {}},
    })
    assert Cache.composite_for(cache, "#comp", 1) == "X"
    # 单书请求（Cache.composite_for 只取这一本，M5）
    assert calls[0] == (["#comp"], [1])
    # 未知列 → default_value
    assert Cache.composite_for(cache, "#nope", 1) == ""
    assert Cache.composite_for(cache, "#nope", 1, default_value="?") == "?"
    # 已存在但非 composite → AttributeError（真值语义）
    with pytest.raises(AttributeError):
        Cache.composite_for(cache, "#note", 1)


def test_composite_for_missing_book_uses_rendered_value():
    """P2-6：书不存在时真值仍用 "Unknown" Metadata 渲染（bridge 给值）。"""
    class _Ch:
        def composite_values(self, names, book_ids=None):
            return {"#comp": {99: "Unknown ~"}}

    cache = object.__new__(Cache)
    cache._ch = _Ch()
    cache._fm = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp", "is_multiple": {}},
    })
    assert Cache.composite_for(cache, "#comp", 99) == "Unknown ~"
    assert Cache.composite_for(cache, "#comp", 42, default_value="?") == "?"


def test_composite_for_single_book_rpc_args():
    """M5：Cache.composite_for 单书只请求单 id（断言真实 RPC 参数）。"""
    cache = object.__new__(Cache)
    cache._fm = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp", "is_multiple": {}},
    })
    seen = []

    def fake_cmd(cmd, args, timeout=120):
        seen.append(args)
        return {"#comp": [[1, "X"]]}

    ch = _bare_channel(book_ids=(1, 2))
    ch.cdb_read_cmd = fake_cmd
    cache._ch = ch
    assert Cache.composite_for(cache, "#comp", 1) == "X"
    assert seen == [[["#comp"], [1]]]


# ---------- 离线：get_categories / get_books_for_category ----------

class _CatsChannel:
    def __init__(self):
        self.comp_calls = []

    def sql(self, query, args=()):
        return []

    def composite_values(self, names, book_ids=None):
        self.comp_calls.append(list(names))
        return {"#comp": {1: "jia, yi", 2: "yi"},
                "#comp2": {1: "x"}}


_CATS_META = {
    "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
              "rec_index": 22, "label": "comp", "is_category": False,
              "is_multiple": {"cache_to_list": ",", "ui_to_list": ",",
                              "list_to_ui": ", "},
              "display": {"make_category": True}},
    "#comp2": {"is_custom": True, "colnum": 2, "datatype": "composite",
               "rec_index": 23, "label": "comp2", "is_category": False,
               "is_multiple": {}, "display": {"make_category": True}},
    "#plain": {"is_custom": True, "colnum": 3, "datatype": "text",
               "rec_index": 24, "label": "plain", "is_category": True,
               "is_multiple": {}},
    "#nocat": {"is_custom": True, "colnum": 4, "datatype": "text",
               "rec_index": 25, "label": "nocat", "is_category": False,
               "is_multiple": {}},
}


def test_get_categories_composite_entries_and_label_order():
    from calibre._shim.categories import get_categories

    ch = _CatsChannel()
    cats = get_categories(ch, FieldMetadata(_CATS_META))
    # 一次批量取所有 composite 分类值（M5：不是每列一次 RPC）
    assert len(ch.comp_calls) == 1
    assert sorted(ch.comp_calls[0]) == ["#comp", "#comp2"]
    # 自定义键按 label 字母序追加（不是 colnum 序）
    assert [k for k in cats if k.startswith("#")] == [
        "#comp", "#comp2", "#plain"]
    # #nocat 不是分类 → 缺席
    assert "#nocat" not in cats
    entries = {e.name: e for e in cats["#comp"]}
    assert list(entries) == ["jia", "yi"]  # ICU sort_key 次序
    assert entries["jia"].id == "jia"  # id 是值字符串（不是 int）
    assert entries["jia"].count == 1 and entries["jia"].id_set == {1}
    assert entries["yi"].count == 2 and entries["yi"].id_set == {1, 2}
    assert entries["jia"].is_editable is False
    assert entries["yi"].sort == "yi"
    comp2 = cats["#comp2"]
    assert [(e.name, e.id, e.count, e.id_set, e.is_editable)
            for e in comp2] == [("x", "x", 1, {1}, False)]


class _CustomRatingChannel:
    """自定义 rating 列（colnum 5）：值行 id → (评分, book 集合)。"""

    def sql(self, query, args=()):
        if query.startswith("SELECT t.id, t.value, COUNT(l.book)"):
            return [(1, 4, 2), (2, 10, 1), (3, 6, 3)]
        if query.startswith("SELECT book FROM books_custom_column_5_link"):
            return {1: [(10,), (11,)], 2: [(12,)], 3: [(10,), (13,), (14,)]}[
                int(args[0])]
        return []


def test_custom_rating_category_stars_and_order():
    """P2-1：自定义 rating 列 → 星级串 name/sort、id=值行 id、avg=值/2。

    真值 7.6 默认 get_categories()（sort='name' 对 rating 切
    sort_on='rating'+reverse=True）实测是 avg 升序（4★ 在 5★ 前）。
    """
    from calibre._shim.categories import get_categories

    meta = {
        "#crating": {"is_custom": True, "colnum": 5, "datatype": "rating",
                     "rec_index": 22, "label": "crating",
                     "is_category": True, "is_multiple": {}},
    }
    cats = get_categories(_CustomRatingChannel(), FieldMetadata(meta))
    items = cats["#crating"]
    assert [e.name for e in items] == ["\u2605" * 2, "\u2605" * 3,
                                       "\u2605" * 5]  # avg 2.0 < 3.0 < 5.0
    assert [e.id for e in items] == [1, 3, 2]
    assert [e.sort for e in items] == [e.name for e in items]
    assert [e.avg_rating for e in items] == [2.0, 3.0, 5.0]
    assert [e.count for e in items] == [2, 3, 1]
    assert items[0].id_set == {10, 11}


class _CustomHalfRatingChannel:
    """display.allow_half_stars=True 的自定义 rating（奇数评分 7/9）。"""

    def sql(self, query, args=()):
        if query.startswith("SELECT t.id, t.value, COUNT(l.book)"):
            return [(1, 7, 1), (2, 9, 1)]
        if query.startswith("SELECT book FROM books_custom_column_5_link"):
            return {1: [(10,)], 2: [(11,)]}[int(args[0])]
        return []


def test_custom_rating_half_star_char():
    """P1：display.allow_half_stars → 半星字符 U+2BE8（真 7.6 实测）。"""
    from calibre._shim.categories import get_categories

    meta = {
        "#crhalf": {"is_custom": True, "colnum": 5, "datatype": "rating",
                    "rec_index": 22, "label": "crhalf",
                    "is_category": True, "is_multiple": {},
                    "display": {"allow_half_stars": True}},
    }
    cats = get_categories(_CustomHalfRatingChannel(), FieldMetadata(meta))
    items = cats["#crhalf"]
    half = "\u2be8"
    assert [e.name for e in items] == ["\u2605" * 3 + half,
                                       "\u2605" * 4 + half]
    assert [e.avg_rating for e in items] == [3.5, 4.5]
    # 默认（未开 half）仍是整星，不出现半星字符
    meta["#crhalf"] = dict(meta["#crhalf"], display={})
    cats = get_categories(_CustomHalfRatingChannel(), FieldMetadata(meta))
    assert [e.name for e in cats["#crhalf"]] == ["\u2605" * 3,
                                                 "\u2605" * 4]


class _GbfcChannel:
    def __init__(self):
        fmap = dict(STANDARD_FIELD_MAP)
        fmap[1] = 22
        fmap[2] = 23
        self._fmap = fmap

    def field_map(self):
        return dict(self._fmap)


class _GbfcData:
    def __init__(self, rows):
        self._rows = rows

    def iterall(self):
        return iter(self._rows)


def test_legacy_get_books_for_category_composite():
    meta = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp",
                  "is_multiple": {"cache_to_list": ",", "ui_to_list": ",",
                                  "list_to_ui": ", "}},
        "#single": {"is_custom": True, "colnum": 2, "datatype": "composite",
                    "rec_index": 23, "label": "single", "is_multiple": {}},
    })
    row = [None] * 35
    row[0] = 1
    row[22] = "jia, yi"
    row[23] = "StdSeries ~ ProbeOne"
    lib = object.__new__(LibraryDatabase)
    lib.field_metadata = meta
    lib.channel = _GbfcChannel()
    lib.data = _GbfcData([row])
    # is_multiple：按 cache_to_list 拆开逐项匹配
    assert LibraryDatabase.get_books_for_category(lib, "#comp", "jia") == {1}
    assert LibraryDatabase.get_books_for_category(lib, "#comp", "yi") == {1}
    assert LibraryDatabase.get_books_for_category(lib, "#comp", "j") == set()
    # 单值：整串匹配（不拆逗号）
    assert LibraryDatabase.get_books_for_category(
        lib, "#single", "StdSeries ~ ProbeOne") == {1}
    assert LibraryDatabase.get_books_for_category(
        lib, "#single", "StdSeries") == set()


def test_cache_get_books_for_category_delegates():
    seen = {}
    fake_legacy = type("_L", (), {
        "get_books_for_category": lambda self, category, item:
            seen.update(category=category, item=item) or {7},
    })()
    cache = object.__new__(Cache)
    cache._ch = type("_Ch", (), {"library": "C:/fake-lib"})()

    def fake_legacy_view():
        return fake_legacy

    # 只覆盖本测试实例，不改 Cache.legacy 类属性（避免影响同进程其它测试）
    cache.legacy = fake_legacy_view
    assert Cache.get_books_for_category(cache, "#comp", "x") == {7}
    assert seen == {"category": "#comp", "item": "x"}


def test_get_item_id_composite_rendered_value():
    """M8：composite 分类项 id = 渲染值字符串（仅在值集合里时），否则 None。"""
    class _Ch:
        def composite_values(self, names, book_ids=None):
            return {"#comp": {1: "jia, yi", 2: "yi"},
                    "#single": {1: "StdSeries ~ ProbeOne", 2: ""}}

    cache = object.__new__(Cache)
    cache._ch = _Ch()
    cache._fm = FieldMetadata({
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "label": "comp",
                  "is_multiple": {"cache_to_list": ",", "ui_to_list": ",",
                                  "list_to_ui": ", "}},
        "#single": {"is_custom": True, "colnum": 2, "datatype": "composite",
                    "rec_index": 23, "label": "single", "is_multiple": {}},
    })
    # 多值：拆开后的分类项都能命中
    assert Cache.get_item_id(cache, "#comp", "jia") == "jia"
    assert Cache.get_item_id(cache, "#comp", "yi") == "yi"
    assert Cache.get_item_id(cache, "#comp", "nope") is None
    # 单值：整串匹配
    assert Cache.get_item_id(
        cache, "#single", "StdSeries ~ ProbeOne") == "StdSeries ~ ProbeOne"
    assert Cache.get_item_id(cache, "#single", "StdSeries") is None


# ---------- WSL 真 calibre 集成（无夹具/无 calibredb 时 skip） ----------
# M7：CI 的 9 列夹具没有 composite 列，这里复制 _SRC 到临时目录后用 calibredb
# 现场加 3 个 composite 列（普通/分类/多值），确保 bridge 真路径在 CI 执行。
# 不改共享夹具（test_shim_smoke.test_gdad_shape 断言 9 列）。

def _find_calibre_tool(name):
    """返回 calibre 工具（calibredb/calibre-server）的绝对路径；无则 None。"""
    from calibre._shim.channel import calibre_exe, find_calibre_bin

    env = os.environ.get("SHIM_CALIBRE_BIN")
    if env:
        env_path = os.path.abspath(env)
        if os.path.isdir(env_path):
            exe = calibre_exe(env_path, name)
            # calibre_exe 找不到时返回裸 name：必须要求绝对路径，
            # 否则 os.path.isfile 会相对 CWD 误命中同名文件。
            if os.path.isabs(exe) and os.path.isfile(exe):
                return os.path.abspath(exe)
            return None
        if os.path.isfile(env_path):
            base = os.path.basename(env_path).lower()
            if base in (name.lower(), name.lower() + ".exe"):
                return env_path
            exe = calibre_exe(os.path.dirname(env_path), name)
            if os.path.isabs(exe) and os.path.isfile(exe):
                return os.path.abspath(exe)
            return None
    bin_dir = find_calibre_bin()
    exe = calibre_exe(bin_dir, name)
    if os.path.isabs(exe):
        exe = os.path.abspath(exe)
        return exe if os.path.isfile(exe) else None
    # P2-1：最终 fallback 仅在 bin 目录为绝对目录时查 PATH；Windows 的
    # shutil.which 会把 CWD 前置并可能返回相对 `.\calibredb.EXE`，必须
    # 拒绝相对路径与 CWD 命中，避免把当前目录里的文件当成 calibre 工具。
    if not (bin_dir and os.path.isabs(bin_dir) and os.path.isdir(bin_dir)):
        return None
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        return None
    found_abs = os.path.abspath(found)
    found_dir = os.path.realpath(os.path.dirname(found_abs))
    if os.path.normcase(found_dir) == os.path.normcase(
            os.path.realpath(os.getcwd())):
        return None
    return found_abs


_CALIBREDB = _find_calibre_tool("calibredb")
_CALIBRE_SERVER = _find_calibre_tool("calibre-server")
_HAS_LIB = os.path.exists(os.path.join(_SRC, "metadata.db"))
_NEED_LIB = pytest.mark.skipif(
    not all((_HAS_LIB, _CALIBREDB, _CALIBRE_SERVER)),
    reason=("夹具库不存在或缺少 calibre 工具（需要 calibredb 与 "
            "calibre-server）：%s (calibredb=%s, calibre-server=%s)"
            % (_SRC, _CALIBREDB, _CALIBRE_SERVER)))


def _has_column(lib, label):
    try:
        conn = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=5)
        try:
            return bool(conn.execute(
                "SELECT 1 FROM custom_columns WHERE label=?",
                (label,)).fetchone())
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _add_column(lib, label, name, datatype, display=None, is_multiple=False):
    """calibredb add_custom_column，以 DB 里列出现为成功判据。

    9.x calibredb 写完可能卡在 close（MaintainPageCounts 线程），与 channel
    的建列逻辑一致：列出现后给 5s 优雅退出，超时直接杀。
    """
    if _has_column(lib, label):
        return
    from calibre._shim.channel import _calibre_child_env

    args = [_CALIBREDB, "--with-library", lib, "add_custom_column",
            label, name, datatype]
    if is_multiple:
        args.append("--is-multiple")
    if display is not None:
        import json as _json

        args += ["--display", _json.dumps(display)]
    proc = subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, env=_calibre_child_env())
    try:
        deadline = time.time() + 120
        while time.time() < deadline:
            if _has_column(lib, label):
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
                return
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        out, _ = proc.communicate(timeout=15)
        raise AssertionError("add_custom_column %s 失败：%s"
                             % (label, out.decode("utf-8", "replace")[-800:]))
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass


@pytest.fixture(scope="module")
def comp_db():
    # 临时目录放在 _SRC 同级：路径短（calibre 在 Windows 限制书库路径 <=75
    # 字符），且与夹具同盘避免跨盘复制大文件。
    try:
        root = tempfile.mkdtemp(prefix="shimcomp-",
                                dir=os.path.dirname(os.path.abspath(_SRC)))
    except OSError:
        root = tempfile.mkdtemp(prefix="shimcomp-")
    lib = os.path.join(root, "lib")
    try:
        shutil.copytree(_SRC, lib)
        _add_column(lib, "comp", "Comp", "composite",
                    display={"composite_template": "{title} ~ {series}"})
        _add_column(lib, "compcat", "CompCat", "composite",
                    display={"composite_template": "{title}",
                             "make_category": True})
        _add_column(lib, "compmulti", "CompMulti", "composite",
                    is_multiple=True,
                    display={"composite_template": "{title},{author_sort}"})
        db = LibraryDatabase(lib)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    try:
        yield db
    finally:
        try:
            db.channel.stop_server()
        finally:
            try:
                db.close()
            finally:
                shutil.rmtree(root, ignore_errors=True)


@_NEED_LIB
def test_integration_composite_read_paths(comp_db):
    db = comp_db
    db.channel.ensure_server()
    labels = [k for k, v in db.field_metadata.custom_field_metadata().items()
              if v.get("datatype") == "composite"]
    assert labels
    gdads = {g["id"]: g for g in db.get_data_as_dict()}
    assert gdads
    non_empty = 0
    for label in labels:
        colnum = int(db.field_metadata[label]["colnum"])
        for bid, g in gdads.items():
            meta_val = db.get_metadata(bid, index_is_id=True).get(label)
            field_val = db.new_api.field_for(label, bid)
            assert meta_val == field_val
            assert db.get_custom(bid, label=label.lstrip("#"),
                                 index_is_id=True) == field_val
            gdad_val = g.get(colnum)
            assert gdad_val == field_val
            if field_val:
                non_empty += 1
    assert non_empty  # 夹具模板至少有一本书有值


@_NEED_LIB
def test_integration_composite_category(comp_db):
    db = comp_db
    db.channel.ensure_server()
    cats = db.get_categories()
    checked = 0
    for label, meta in db.field_metadata.custom_field_metadata().items():
        if meta.get("datatype") != "composite":
            continue
        if not (meta.get("display") or {}).get("make_category"):
            continue
        for entry in cats.get(label) or []:
            assert entry.is_editable is False
            assert entry.id == entry.name  # 值字符串
            ids = db.get_books_for_category(label, entry.id)
            assert ids == entry.id_set
            assert entry.count == len(ids)
            assert db.new_api.get_books_for_category(label, entry.id) == ids
            checked += 1
    assert checked  # 夹具的 make_category composite 至少有一个值


@_NEED_LIB
def test_integration_search_and_restriction(comp_db):
    """P2-7：restriction 与 query 是 AND；q 空返回 restriction 结果（list）。"""
    db = comp_db
    db.channel.ensure_server()
    tags = sorted(db.new_api.all_field_names("tags"))
    if not tags:
        pytest.skip("夹具库无 tags")
    tag = tags[0]
    rows = db.channel.sql(
        "SELECT book FROM books_tags_link l JOIN tags t ON t.id=l.tag "
        "WHERE t.name=?", (tag,))
    expected = sorted({r[0] for r in rows})
    assert db.search_getting_ids("", 'tag:"=%s"' % tag) == expected
    # 全部 id：data 行序 list
    assert db.search_getting_ids("", "") == [
        g["id"] for g in db.get_data_as_dict()]
    # query + restriction：AND（author 限制到该作者的书，结果按行序）
    author = db.channel.sql(
        "SELECT a.name FROM books_authors_link l JOIN authors a "
        "ON a.id=l.author WHERE l.book=?", (expected[0],))
    if author:
        author_books = {r[0] for r in db.channel.sql(
            "SELECT l.book FROM books_authors_link l JOIN authors a "
            "ON a.id=l.author WHERE a.name=?", (author[0][0],))}
        expected_both = sorted(set(expected) & author_books)
        got = db.search_getting_ids(
            'tag:"=%s"' % tag, 'author:"=%s"' % author[0][0])
        assert got == expected_both
        assert db.search_getting_ids(
            'tag:"=%s"' % tag, 'author:"=__no_such_author__"') == []


@_NEED_LIB
def test_integration_set_metadata_with_composite(comp_db):
    """读-改-写 round-trip：mi.user_metadata 里的 composite 值不得让写入失败。

    真值（7.6 实测）：get_metadata 会把 composite 塞进 user_metadata 的
    #value#；set_metadata(force_changes=True) 对 composite 是 no-op（值由
    模板重算），不会报错。本用例同时验证标题改名后 composite 重新渲染。
    """
    db = comp_db
    db.channel.ensure_server()
    mi = db.get_metadata(1, index_is_id=True)
    labels = [label for label, meta in
              db.field_metadata.custom_field_metadata().items()
              if meta.get("datatype") == "composite"]
    assert labels
    assert all(label in mi.get_all_user_metadata(False) for label in labels)
    mi.title = "ProbeOne Renamed"
    db.set_metadata(1, mi, force_changes=True)

    db2 = LibraryDatabase(db.channel.library)
    try:
        got = db2.get_metadata(1, index_is_id=True)
        assert got.title == "ProbeOne Renamed"
        # 模板含 {title} 的 composite 必须按新标题重新渲染
        rendered = {label: db2.new_api.field_for(label, 1)
                    for label in labels}
        assert any("ProbeOne Renamed" in str(v) for v in rendered.values())
    finally:
        db2.channel.stop_server()
        db2.close()


# ---------- P2-1：工具发现不能接受 CWD / 相对 which 命中 ----------

@pytest.mark.parametrize("which_result", [
    r".\calibredb.EXE",
    "calibredb",
    os.path.join("tools", "calibredb.exe"),
])
def test_find_calibre_tool_rejects_relative_which(monkeypatch, tmp_path,
                                                  which_result):
    import calibre._shim.channel as channel_mod

    bin_dir = tmp_path / "calibre-bin"
    bin_dir.mkdir()
    monkeypatch.delenv("SHIM_CALIBRE_BIN", raising=False)
    monkeypatch.setattr(channel_mod, "find_calibre_bin",
                        lambda explicit=None: str(bin_dir))
    monkeypatch.setattr(shutil, "which", lambda name: which_result)
    assert _find_calibre_tool("calibredb") is None


def test_find_calibre_tool_accepts_absolute_which(monkeypatch, tmp_path):
    import calibre._shim.channel as channel_mod

    bin_dir = tmp_path / "calibre-bin"
    bin_dir.mkdir()
    tools = tmp_path / "tools"
    tools.mkdir()
    target = tools / "calibredb.exe"
    target.write_text("x", encoding="utf-8")
    monkeypatch.delenv("SHIM_CALIBRE_BIN", raising=False)
    monkeypatch.setattr(channel_mod, "find_calibre_bin",
                        lambda explicit=None: str(bin_dir))
    monkeypatch.setattr(shutil, "which", lambda name: str(target))
    assert _find_calibre_tool("calibredb") == os.path.abspath(str(target))


def test_find_calibre_tool_rejects_absolute_cwd_hit(monkeypatch, tmp_path):
    import calibre._shim.channel as channel_mod

    bin_dir = tmp_path / "calibre-bin"
    bin_dir.mkdir()
    target = tmp_path / "calibredb.exe"
    target.write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SHIM_CALIBRE_BIN", raising=False)
    monkeypatch.setattr(channel_mod, "find_calibre_bin",
                        lambda explicit=None: str(bin_dir))
    monkeypatch.setattr(shutil, "which", lambda name: str(target))
    assert _find_calibre_tool("calibredb") is None


def test_find_calibre_tool_requires_absolute_bin_dir(monkeypatch, tmp_path):
    import calibre._shim.channel as channel_mod

    tools = tmp_path / "tools"
    tools.mkdir()
    target = tools / "calibredb.exe"
    target.write_text("x", encoding="utf-8")
    monkeypatch.delenv("SHIM_CALIBRE_BIN", raising=False)
    monkeypatch.setattr(channel_mod, "find_calibre_bin",
                        lambda explicit=None: "calibre-server")
    monkeypatch.setattr(shutil, "which", lambda name: str(target))
    assert _find_calibre_tool("calibredb") is None
