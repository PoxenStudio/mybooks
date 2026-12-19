# -*- coding: utf-8 -*-
"""shim 私有通道层：与 calibre 子进程通道的所有交互集中在此。

三个通道（对应 spike 结论）：
1. calibre-server 常驻子进程 —— 读：/ajax/*（搜索表达式原样透传）+ /get/*（二进制）
2. calibredb 子进程 —— 本地模式（建自定义列等须停服操作）+ 远程模式（Phase 2 写路径）
3. metadata.db 只读直连（sqlite3）—— prefs/field_metadata/行合成/分类项 id 等纯数据读

注意（spike-report §6）：
- 书库路径 <75 字符
- calibredb 远程模式 stdout 尾部有 `Using proxies: {...}` → 一律 raw_decode
- /ajax/search 返回 dict{book_ids,total_num}（7.6 也有）；可解析但无匹配
  （如 foo:::bar）200+空；语法错误（`(`/`a and`）server 500 → ChannelError
"""
import atexit
import base64
import datetime
import hashlib
import http.client
import io
import json
import logging
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote as _urlquote

# calibre 序列化协议常量（calibre/utils/serialize.py 的 JSON 编码，7.6/9.x 一致）
_SER_CANARY = "jPoAv3zOyHvQ5JFNYg4hJ9"


def _json_enc(obj):
    """json.dumps 的 calibre 扩展类型默认编码器。"""
    if isinstance(obj, datetime.datetime):
        return {_SER_CANARY: 0, "v": obj.isoformat()}
    if isinstance(obj, (set, frozenset)):
        return {_SER_CANARY: 1, "v": list(obj)}
    raise TypeError("shim 写通道无法序列化 %r" % type(obj))

# calibre 7.6 行布局（WSL 探针实测 FIELD_MAP）；自定义列 rec_index 从 db prefs 读
STANDARD_FIELD_MAP = {
    "id": 0, "title": 1, "authors": 2, "timestamp": 3, "size": 4,
    "rating": 5, "tags": 6, "comments": 7, "series": 8, "publisher": 9,
    "series_index": 10, "sort": 11, "author_sort": 12, "formats": 13,
    "path": 14, "pubdate": 15, "uuid": 16, "cover": 17, "au_map": 18,
    "last_modified": 19, "identifiers": 20, "languages": 21,
}
# 尾部 4 槽的固定默认值（仅 _std_fm_gen 直接实例化时有意义）；真实布局由
# channel 按 custom_columns 动态计算：ondevice..in_tag_browser 位于所有自定义
# 列之后（7.6 backend.initialize_tables），硬编码 31-34 在 ≥10 列时会撞上
# 自定义列的 rec_index（P1-1）。
TAIL_FIELD_MAP = {"ondevice": 31, "marked": 32, "series_sort": 33, "in_tag_browser": 34}
TAIL_FIELD_NAMES = ("ondevice", "marked", "series_sort", "in_tag_browser")
ROW_LEN = 35


def urlquote(s):
    return _urlquote(s)


def _calibre_bin_dir(value):
    """规范 calibre bin 参数：相对路径转绝对；指向可执行文件时取所在目录。

    `calibre_exe(dir, name)` 与 `_start_server` 只接受目录；shim 的调用方
    偶尔会把 `.../calibre-server.exe` 传给 explicit/SHIM_CALIBRE_BIN。
    """
    path = os.path.abspath(value)
    if os.path.isdir(path):
        return path
    if os.path.isfile(path):
        return os.path.dirname(path)
    # 不存在但带扩展名（如指向尚未挂载的 calibre-server.exe）也按文件处理
    if os.path.splitext(os.path.basename(path))[1]:
        return os.path.dirname(path)
    return path


def find_calibre_bin(explicit=None):
    if explicit:
        return _calibre_bin_dir(explicit)
    env = os.environ.get("SHIM_CALIBRE_BIN")
    if env and (os.path.isdir(env) or os.path.isfile(env)):
        # 相对路径必须转绝对：_start_server 会校验 os.path.isabs(exe)，
        # 相对 bin 目录会被丢弃后再去 shutil.which（P2-5）。
        return _calibre_bin_dir(env)
    candidates = [
        r"C:\Program Files\Calibre2",
        "/Applications/calibre.app/Contents/MacOS",
        "/opt/calibre",
        os.path.expanduser("~/Applications/calibre.app/Contents/MacOS"),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    found = shutil.which("calibre-server")
    if found:
        return os.path.dirname(found)
    return "calibre-server"


def calibre_exe(bin_dir, name):
    # 兼容直接传可执行文件路径：取所在目录再拼 name，保证找到 sibling 工具
    if bin_dir and os.path.isfile(bin_dir):
        bin_dir = os.path.dirname(bin_dir)
    for suffix in (".exe", ""):
        exe = os.path.join(bin_dir, name + suffix)
        if os.path.isfile(exe):
            return exe
    return name


_writable_cache = {}


def _usable_dir(path):
    """可写目录探测（缓存结果）。calibre 在不可写配置目录会无限重试 commit。"""
    if not path:
        return None
    key = os.path.abspath(path)
    ok = _writable_cache.get(key)
    if ok is None:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".shim_write_probe")
            with open(probe, "wb") as f:
                f.write(b"x")
            os.remove(probe)
            ok = True
        except OSError:
            ok = False
        _writable_cache[key] = ok
    return path if ok else None


def _calibre_child_env():
    """calibre 子进程环境：剥掉 PYTHONPATH/PYTHONHOME，重定向配置/缓存目录。

    联调实测（py-spy）：
    - frozen calibre 的 worker 会继承 PYTHONPATH，若含 shim 目录可能 import 到
      shim 的 calibre 包而卡死 → 必须剥离。
    - calibre 启动时会在配置目录写文件（XMLConfig.commit 走 NamedTemporaryFile）；
      目录不可写会无限重试、server 永不监听 → 用
      CALIBRE_CONFIG_DIRECTORY/CALIBRE_CACHE_DIRECTORY 指到可写目录。
    生产默认落 %LOCALAPPDATA%\\MyBooks\\calibre-{config,cache}；开发可用
    SHIM_CALIBRE_CONFIG_DIR / SHIM_CALIBRE_CACHE_DIR 覆盖（测试启动器指向工作区）。
    配置目录不可写时（受限环境）回退到系统临时目录；两处都不可写则显式报错，
    绝不把不可写目录交给 calibre（否则它会挂死而不是报错）。
    """
    import tempfile

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    cfg = os.environ.get("SHIM_CALIBRE_CONFIG_DIR")
    cache = os.environ.get("SHIM_CALIBRE_CACHE_DIR")
    if not cfg:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        cfg = os.path.join(base, "MyBooks", "calibre-config")
        cache = cache or os.path.join(base, "MyBooks", "calibre-cache")
    if not _usable_dir(cfg):
        fallback = os.path.join(tempfile.gettempdir(), "MyBooks", "calibre-config")
        if _usable_dir(fallback):
            cfg = fallback
            cache = cache or os.path.join(tempfile.gettempdir(), "MyBooks",
                                          "calibre-cache")
        else:
            raise RuntimeError(
                "calibre 配置目录不可写（%s），且临时目录回退也失败；"
                "请设置 SHIM_CALIBRE_CONFIG_DIR 到可写目录" % cfg)
    env["CALIBRE_CONFIG_DIRECTORY"] = cfg
    if cache and _usable_dir(cache):
        env["CALIBRE_CACHE_DIRECTORY"] = cache
    # calibre 的 commit/临时文件走系统 TEMP；受限环境下 TEMP 不可写同样会挂死，
    # 回退到配置目录旁的 tmp（生产环境下 TEMP 正常，不会触发）。
    tmp = (env.get("TEMP") or env.get("TMP") or tempfile.gettempdir())
    if not _usable_dir(tmp):
        fallback_tmp = os.path.join(os.path.dirname(cfg), "calibre-tmp")
        if _usable_dir(fallback_tmp):
            env["TEMP"] = env["TMP"] = env["TMPDIR"] = fallback_tmp
        else:
            raise RuntimeError(
                "calibre 临时目录不可写（%s），配置目录回退也失败" % tmp)
    # Phase 3：UTF-8 口径。calibre CLI 输出含中文书名/作者时按控制台代码页
    # （cp936 等）会乱码或 UnicodeEncodeError；统一让子进程走 UTF-8。
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


_PLUGIN_LOCK = threading.Lock()
# 串行化所有 Channel 的 server 启动：冲突重试会去停别的 Channel（各取自己的
# _lock），两个 Channel 并发启动会形成 ABBA 死锁（Phase 3 review P1 #12）。
_START_LOCK = threading.RLock()
# 本进程 spawn 且仍存活的 calibre-server pid：孤儿回收绝不能杀自己人。
_LIVE_SERVER_PIDS = set()
_LIVE_SERVER_LOCK = threading.Lock()

_JOB_HANDLE = None
_JOB_LOCK = threading.Lock()

# composite 缓存懒初始化锁（测试用 object.__new__(Channel) 构造的裸实例也能安全并发）
_COMP_STATE_LOCK = threading.Lock()
# composite 批量 RPC 参数：单次最多 2000 个 book id；失败负缓存 60s；RPC 超时 30s
_COMP_CHUNK = 2000
_COMP_FAIL_TTL = 60.0
_COMP_RPC_TIMEOUT = 30
# server 后台预热的失败退避（秒）
_COMP_WARM_BACKOFF = 60.0


def _assign_to_kill_on_close_job(proc):
    """Windows Job Object：backend 进程无论怎么退出（含 mybooks 的 os._exit），
    calibre-server 子进程都会被系统回收，不再留全局互斥体孤儿。"""
    if os.name != "nt":
        return
    global _JOB_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation",
                 _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID,
                                              wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE,
                                                      wintypes.HANDLE]
        with _JOB_LOCK:
            if _JOB_HANDLE is None:
                job = kernel32.CreateJobObjectW(None, None)
                if not job:
                    return
                info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
                info.BasicLimitInformation.LimitFlags = 0x2000
                if not kernel32.SetInformationJobObject(
                        job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                    kernel32.CloseHandle(job)
                    return
                _JOB_HANDLE = job
            kernel32.AssignProcessToJobObject(_JOB_HANDLE,
                                              int(proc._handle))
    except Exception:
        # Job 失败不影响主流程：还有 psutil 孤儿扫描兜底
        return


def _kill_servers_for_library(library, exclude_pids):
    """杀掉命令行指向本书库的 calibre-server 进程（跨 backend 实例的孤儿）。"""
    target = os.path.normcase(os.path.abspath(library))
    killed = False
    try:
        import psutil
    except Exception:
        return False
    me = os.getpid()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            info = proc.info
            pid = info.get("pid")
            if not pid or pid == me or pid in exclude_pids:
                continue
            if not (info.get("name") or "").lower().startswith("calibre-server"):
                continue
            cmdline = info.get("cmdline") or []
            hit = False
            for arg in cmdline:
                if not arg or arg.startswith("-"):
                    continue
                try:
                    if os.path.normcase(os.path.abspath(arg)) == target:
                        hit = True
                        break
                except (OSError, ValueError):
                    continue
            if not hit:
                continue
            sys.stderr.write("[shim] 回收遗留 calibre-server pid=%d\n" % pid)
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except psutil.TimeoutExpired:
                proc.kill()
            killed = True
        except psutil.Error:
            continue
    return killed
_PLUGIN_INSTALLED = {}
_BRIDGE_STEM = "mybooks_bridge"
_BRIDGE_INSTALLED = {}


def metadata_plugin_dirs():
    """候选的 mybooks calibre 插件目录（按优先级，去重）。"""
    dirs = []
    env_dir = os.environ.get("SHIM_CALIBRE_PLUGINS_DIR")
    if env_dir:
        dirs.append(env_dir)
    sys_dir = getattr(sys, "system_plugins_location", None)
    if sys_dir:
        dirs.append(sys_dir)
    # shim 包旁挂的 system-plugins（打包时与 shim 一起落位）
    shim_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs.append(os.path.join(shim_root, "system-plugins"))
    seen, out = set(), []
    for d in dirs:
        try:
            key = os.path.normcase(os.path.abspath(d))
        except (OSError, TypeError):
            continue
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _same_file(src, dest):
    try:
        a, b = os.stat(src), os.stat(dest)
    except OSError:
        return False
    return a.st_size == b.st_size and a.st_mtime_ns == b.st_mtime_ns


def _merge_plugin_config(cfg, registered):
    """把 {stem: zip 绝对路径} 合并进 `<config>/customize.py.json` 的 plugins。

    calibre 只认这份配置（不扫描 plugins 目录）。返回 True=已落盘（含无需改动）。
    """
    cfg_path = os.path.join(cfg, "customize.py.json")
    exists = os.path.exists(cfg_path)
    data = {}
    if exists:
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            # 文件存在但读不到/损坏（被 calibre 占用、写了一半）：**不能**当作
            # 空配置重写，否则会抹掉其它已注册插件。直接放弃本次注册。
            return False
        if not isinstance(data, dict):
            return False
    plugins = data.get("plugins")
    if not isinstance(plugins, dict):
        plugins = {}
    changed = False
    for stem, path in registered.items():
        if plugins.get(stem) != path:
            plugins[stem] = path
            changed = True
    if not (changed or not exists):
        return True
    data["plugins"] = plugins
    tmp = cfg_path + ".shim-tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, cfg_path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    return True


def ensure_metadata_plugins():
    """把 mybooks 自带的 cbz/djvu/uvz 元数据插件注册到 calibre 配置。

    calibre 的用户插件来自 Config('customize')['plugins']（文件
    `<config>/customize.py.json`），而不是扫描 plugins 目录；插件 zip 按
    `<stem>.zip` 落 `<config>/plugins/`，配置里 key 用 stem 即可（实测 7.6/9.6
    都由 key 定位 zip 路径）。幂等：内容未变不重写；返回已注册的插件名列表
    （空列表 = 没有插件源，调用方应退回空 Metadata 而不是拿 ebook-meta 的
    文件名兜底元数据覆盖 mybooks 自己的文件名编目）。
    """
    dirs = metadata_plugin_dirs()
    zips = []
    seen = set()
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.lower().endswith(".zip"):
                continue
            path = os.path.abspath(os.path.join(d, name))
            if path not in seen:
                seen.add(path)
                zips.append(path)
    if not zips:
        return []

    env = _calibre_child_env()
    cfg = env["CALIBRE_CONFIG_DIRECTORY"]
    key = (os.path.normcase(cfg), tuple(sorted(seen)))
    with _PLUGIN_LOCK:
        if key in _PLUGIN_INSTALLED:
            return list(_PLUGIN_INSTALLED[key])

        plugin_dir = os.path.join(cfg, "plugins")
        os.makedirs(plugin_dir, exist_ok=True)
        registered = {}
        for src in zips:
            stem = os.path.splitext(os.path.basename(src))[0]
            dest = os.path.join(plugin_dir, stem + ".zip")
            if not _same_file(src, dest):
                try:
                    import shutil

                    shutil.copy2(src, dest)
                except OSError:
                    continue
            registered[stem] = os.path.abspath(dest)

        if not _merge_plugin_config(cfg, registered):
            # 写不进配置时插件不会被 calibre 加载，按失败处理
            registered = {}
        _PLUGIN_INSTALLED[key] = list(registered)
        return list(registered)


def ensure_bridge_plugin():
    """构建并注册 server 侧 bridge 插件（UTF-8 路径命名 + 额外 /cdb 命令）。

    calibre-server 启动时加载 `<config>/customize.py.json` 的 plugins；bridge
    必须在 spawn 之前写好。幂等：源码内容（sha256）未变时直接复用缓存。
    返回插件 zip 绝对路径；构建/注册失败返回 None（调用方照常启动 server，
    stock 能力仍可用，只是 UTF-8 命名与恢复/永久删除等命令不可用）。
    """
    env = _calibre_child_env()
    cfg = env["CALIBRE_CONFIG_DIRECTORY"]
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "server_plugin.py")
    try:
        with open(src, "rb") as f:
            code = f.read()
    except OSError:
        return None
    digest = hashlib.sha256(code).hexdigest()
    key = (os.path.normcase(cfg), digest)
    with _PLUGIN_LOCK:
        if key in _BRIDGE_INSTALLED:
            return _BRIDGE_INSTALLED[key]

        import zipfile

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("__init__.py", code)
            zf.writestr("plugin-import-name-%s.txt" % _BRIDGE_STEM, _BRIDGE_STEM)
        payload = buf.getvalue()

        plugin_dir = os.path.join(cfg, "plugins")
        os.makedirs(plugin_dir, exist_ok=True)
        dest = os.path.join(plugin_dir, _BRIDGE_STEM + ".zip")
        try:
            try:
                with open(dest, "rb") as f:
                    same = f.read() == payload
            except OSError:
                same = False
            if not same:
                tmp = dest + ".shim-tmp"
                with open(tmp, "wb") as f:
                    f.write(payload)
                os.replace(tmp, dest)
        except OSError:
            return None
        if not _merge_plugin_config(cfg, {_BRIDGE_STEM: os.path.abspath(dest)}):
            return None
        _BRIDGE_INSTALLED[key] = os.path.abspath(dest)
        return _BRIDGE_INSTALLED[key]


class ChannelError(RuntimeError):
    pass


class Channel:
    """每书库一个实例。读路径并发安全（HTTP + 只读 sqlite）。"""

    def __init__(self, library_path, calibre_bin=None, port=0):
        self.library = os.path.abspath(library_path)
        # calibre-server 的 library_id = basename.replace(' ', '_')
        # （srv/library_broker.py:66 library_id_from_path）；带空格的书库目录
        # （如 calibre 默认 "Calibre Library"）若用原始 basename 会 404：
        # /cdb/cmd/add（strict_library_id）失败 → 导入全挂，/ajax/search 吞 404
        # → 搜索静默空。复用外部 server 时以 /ajax/library-info 的实际 id 为准。
        self.lib_name = os.path.basename(self.library).replace(" ", "_")
        self.calibre_bin = find_calibre_bin(calibre_bin)
        # port=0：启动时自动挑空闲端口（生产默认；测试/对拍可用 SHIM_SERVER_PORT 钉死）
        env_port = os.environ.get("SHIM_SERVER_PORT", "")
        self.port = port or (int(env_port) if env_port else 0)
        self.base_url = None
        self._log_dir = os.path.join(os.path.dirname(self.library), ".shim-logs")
        self._proc = None
        self._external = False
        self._spawned_server = False
        self._lock = threading.RLock()
        # Phase 2 写通道：单写队列（进程内串行化）。所有写端点经 calibre-server
        # 执行，服务器 Cache 自身保持一致；write_seq 供读缓存感知外部写。
        self.write_lock = threading.RLock()
        self.write_seq = 0
        self._custom_cols = None
        # 外部 calibre-server（端口复用）是否加载了 bridge 插件；None=未探测。
        # 复用 stock server 时恢复/永久删除/prefs 等 bridge 命令不可用，必须
        # 明确报错而不是发 404 后静默降级（Phase 3 review P1 #7）。
        self.bridge_available = None
        # bridge 协议版本：0=未知/不可用；2=支持 composite_values（v1 没有该命令，
        # 只看 truthy 会把旧 bridge 当可用 → 404 被吞成空分类，P2-8）。
        self.bridge_version = 0
        # composite 渲染值 per-name 缓存：name → ((mtime, write_seq), {bid: val},
        # full_flag)；失败负缓存：name → ((mtime, write_seq), 过期 monotonic)。
        # 两者都由 _comp_lock 保护；成功缓存单次原子替换（M2）。
        self._comp_lock = threading.Lock()
        self._comp_cache = {}
        self._comp_fail = {}
        self._comp_last_warn = None
        # 后台预热（server 未运行时读路径不阻塞 ioloop，M4）
        self._warm_inflight = False
        self._warm_next_try = 0.0
        # 本进程 spawn 的 calibre-server pid 落盘：崩溃/被杀后 atexit 不执行，
        # 下次启动靠它回收孤儿进程（--enable-local-write 是全局单实例，孤儿会
        # 让新 server 永远起不来；Phase 3 review P1 #4）。pid 文件名按书库哈希
        # 区分：同一父目录下的多个测试库不能互相覆盖/误杀。
        import hashlib

        tag = hashlib.sha1(
            os.path.normcase(self.library).encode("utf-8")).hexdigest()[:10]
        self._server_pid_path = os.path.join(
            os.path.dirname(self.library), ".shim-logs",
            "calibre-server-%s.pid" % tag)
        # mybooks main.py 的 bind_utf8_book_names/bind_topdir_book_names 会赋值
        # shim DB 实例的 construct_path_name；DB 的 property setter 把模式记到
        # 这里，spawn server 时以 MYBOOKS_BOOK_NAMES_FORMAT 注入 bridge 插件。
        self.book_names_format = "utf8"
        # 本地回环不走系统代理（企业代理/VPN 环境下 urllib 默认可能挂起）
        self._http_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))

    def _pick_port(self):
        import socket

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
        finally:
            s.close()

    def _server_log_path(self):
        os.makedirs(self._log_dir, exist_ok=True)
        return os.path.join(self._log_dir, "calibre-server.log")

    # ---------- calibre-server（读） ----------

    def start_server(self, timeout=90):
        """确保 calibre-server 可用；返回 True=本次（或此前）已就绪。

        仅当 `_start_server` 实际 spawn 了新进程时，在**释放
        _START_LOCK/_lock 之后**递增 write_seq：build_rows/composite 的缓存
        key 含 write_seq，下一次读会自动重建行并加载刚就绪的 composite
        渲染值（M4）。不能在持 _lock 时拿 write_lock（与写路径形成 ABBA）。
        复用已在运行的/外部 server 不递增（它们不需要重建行缓存）；用
        `_spawned_server` 标记而不是入口快照 `was_up`，这样 stop/start
        交错替换 server 时也能正确失效缓存。
        """
        with _START_LOCK:
            ok = self._start_server(timeout)
            spawned = bool(ok and getattr(self, "_spawned_server", False))
        if spawned:
            self._note_write()
        return bool(ok)

    def _server_up(self):
        """server 是否在运行（不探测、不启动；读路径的轻量判断）。"""
        proc = getattr(self, "_proc", None)
        if proc is not None and proc.poll() is None:
            return True
        return bool(getattr(self, "_external", False))

    def _server_port_alive(self, timeout=0.5, port=None):
        """轻量端口存活探测（TCP connect，不发 HTTP、不执行 calibre 命令）。

        用于外部 server 连接异常恢复：端口仍可连说明进程还活着，不能
        spawn/kill（P1-1）；端口不可连才清 external 并回收/启动。
        """
        if port is None:
            port = getattr(self, "port", None)
        host = "127.0.0.1"
        base = getattr(self, "base_url", None)
        if base:
            try:
                from urllib.parse import urlparse
                parsed = urlparse(base)
                if parsed.hostname:
                    host = parsed.hostname
                if port is None and parsed.port:
                    port = parsed.port
            except ValueError:
                pass
        if not port:
            return False
        import socket
        try:
            conn = socket.create_connection((host, int(port)), timeout=timeout)
        except (OSError, ValueError):
            return False
        try:
            conn.close()
        except OSError:
            pass
        return True

    def _start_server(self, timeout=90):
        with self._lock:
            self._spawned_server = False
            if self._proc and self._proc.poll() is None:
                return True
            # 无 calibre 时立即失败：避免先跑 5-8s psutil 全进程扫描再报错（M4）
            exe = calibre_exe(self.calibre_bin, "calibre-server")
            if not (os.path.isabs(exe) and os.path.exists(exe)):
                found = shutil.which(exe if os.path.isabs(exe) else "calibre-server")
                if not found:
                    raise ChannelError(
                        "找不到 calibre-server（calibre_bin=%r）；请安装 calibre "
                        "或设置 SHIM_CALIBRE_BIN" % (self.calibre_bin,))
                exe = found
            if not self.port:
                self.port = int(os.environ.get("SHIM_SERVER_PORT") or 0) or self._pick_port()
            self.base_url = "http://127.0.0.1:%d" % self.port
            # 端口上已有可连的 server 时不能先跑孤儿回收：复用的外部
            # calibre-server 不在 _LIVE_SERVER_PIDS 里，_kill_stale_server
            # 会按书库路径把它 terminate 掉（P1-1）。先走下面的复用校验；
            # 只有端口不可连时才按 pid/路径回收孤儿，然后再 spawn。
            alive_port = None
            if self._server_port_alive():
                alive_port = self.port
            else:
                # 上次进程异常退出可能留下 calibre-server 孤儿（全局单实例
                # 互斥体），先按 pid 文件回收，否则新 server 会永远等不到监听。
                self._kill_stale_server()
            # 端口上已有 server（例：上个测试进程的残留/外部启动）→ 校验书库后复用
            foreign_confirmed = False
            foreign_lm = None
            try:
                st, data = self.http_raw("/ajax/library-info", timeout=2)
                if st == 200:
                    info = json.loads(data.decode("utf-8", "replace") or "{}")
                    lm = info.get("library_map") or {}
                    base = os.path.basename(self.library)
                    mine = None
                    for name, path in lm.items():
                        # library_map 的 value 是 basename（不是完整路径）；
                        # 兼容个别版本返回路径的形态。
                        value = str(path or "")
                        try:
                            if os.path.dirname(value):
                                same = os.path.normcase(os.path.abspath(value)) == \
                                    os.path.normcase(self.library)
                            else:
                                same = os.path.normcase(value) == \
                                    os.path.normcase(base)
                        except Exception:
                            same = False
                        if (same or str(name).lower() == self.lib_name.lower()
                                or str(name).lower() == base.lower().replace(" ", "_")):
                            mine = name
                            break
                    same_library = False
                    if mine is not None:
                        try:
                            same_library = bool(self._same_library(mine))
                        except Exception:
                            same_library = False
                    if mine is not None and same_library:
                        self.lib_name = mine
                        self._proc = None
                        self._external = True
                        bridge_state = self._probe_bridge_compat(timeout=10)
                        if bridge_state is None:
                            # 连接异常/超时：保持 None，后续可再探测（不永久禁用）
                            self.bridge_available = None
                            self.bridge_version = 0
                        else:
                            self.bridge_available = bool(bridge_state)
                        if self.bridge_available is False:
                            sys.stderr.write(
                                "[shim] 复用的外部 calibre-server 未加载 mybooks "
                                "bridge 插件：书库命名保持 stock，回收站恢复/"
                                "永久删除/prefs 写入不可用\n")
                        return True
                    # library-info 成功且 library_map 非空、但复用校验未通过
                    # （mine is None，或同名 basename 但 _same_library 为
                    # False/瞬时失败）→ 端口上的 server 已确认不是本书库
                    # （P1-1a）。不能只认 mine is None。
                    foreign_confirmed = bool(lm)
                    foreign_lm = lm if foreign_confirmed else None
            except ChannelError:
                raise
            except Exception:
                pass
            if alive_port is not None:
                # 恢复路径 spawn 前二次确认：原端口仍可连就绝不回收（可能是
                # 外部 server 或 library-info 校验暂态失败）；只有端口已不可连
                # 才回收孤儿（不改全局 orphan 回收语义，P1-1d）。归属不确定时
                # 在换端口之前直接拒绝 spawn（保持 self.port 不变），避免误杀
                # 存活的外部 server，也避免再次调用走新端口死端口分支回收旧
                # 进程（P1-1b/1c）。
                if self._server_port_alive(port=alive_port):
                    if not foreign_confirmed:
                        raise ChannelError(
                            "端口 %d 上仍有存活的 calibre-server 但无法确认"
                            "书库归属，拒绝回收/启动新 server 以免误杀"
                            % alive_port)
                    # 已确认是其它库的 server：换端口继续，绝不 kill 旧进程
                    # （全局单实例冲突让 spawn 自己报错暴露）。
                    if os.environ.get("SHIM_SERVER_PORT"):
                        raise ChannelError(
                            "端口 %d 上已有其它书库的 calibre-server（%r），"
                            "拒绝复用以免读写错库" % (alive_port, foreign_lm))
                    self.port = self._pick_port()
                    self.base_url = "http://127.0.0.1:%d" % self.port
                else:
                    # 旧端口已不可连：回收孤儿
                    self._kill_stale_server()
                    if foreign_confirmed:
                        if os.environ.get("SHIM_SERVER_PORT"):
                            raise ChannelError(
                                "端口 %d 上已有其它书库的 calibre-server（%r），"
                                "拒绝复用以免读写错库" % (alive_port, foreign_lm))
                        self.port = self._pick_port()
                        self.base_url = "http://127.0.0.1:%d" % self.port
            elif foreign_confirmed:
                # 首次端口探测未活、但 library-info 命中了其它书库（竞态）
                if os.environ.get("SHIM_SERVER_PORT"):
                    raise ChannelError(
                        "端口 %d 上已有其它书库的 calibre-server（%r），"
                        "拒绝复用以免读写错库" % (self.port, foreign_lm))
                self.port = self._pick_port()
                self.base_url = "http://127.0.0.1:%d" % self.port
            self._external = False
            # server 侧 bridge 插件（路径命名 + /cdb 命令）必须在 spawn 前注册
            bridge_path = ensure_bridge_plugin()
            if not bridge_path:
                sys.stderr.write(
                    "[shim] bridge 插件注册失败（customize.py.json 不可写？）："
                    "UTF-8 命名与回收站恢复/永久删除等命令不可用\n")
            args = [
                exe, self.library,
                "--port", str(self.port),
                "--listen-on", "127.0.0.1",
                "--enable-local-write",
                "--max-request-body-size", "1024",
            ]
            log_path = self._server_log_path()
            self._log_handle = open(log_path, "ab")
            self._log_handle.write(
                ("\n===== %s spawn port=%d library=%s =====\n"
                 % (time.strftime("%Y-%m-%d %H:%M:%S"), self.port,
                    self.library)).encode("utf-8"))
            self._log_handle.flush()
            child_env = _calibre_child_env()
            child_env["MYBOOKS_BOOK_NAMES_FORMAT"] = self.book_names_format
            try:
                self._proc = subprocess.Popen(
                    args, stdout=self._log_handle, stderr=self._log_handle,
                    stdin=subprocess.DEVNULL, env=child_env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as e:
                # spawn 失败（exe 被删/权限）：清空 port，下次启动重选端口
                self._proc = None
                self.port = 0
                self.base_url = None
                raise ChannelError("calibre-server 启动失败：%s" % e)
            self._spawned_server = True
            _assign_to_kill_on_close_job(self._proc)
            self._write_server_pid(self._proc.pid)
            self.bridge_available = bool(bridge_path)
            # 自带的 bridge 就是当前版本（与 server_plugin.BRIDGE_VERSION 同步）
            self.bridge_version = 2 if bridge_path else 0
            ready = self._wait_ready(timeout)
            if not ready:
                proc = self._proc
                failed_pid = proc.pid if proc is not None else None
                self._proc = None
                self._remove_server_pid(failed_pid)
                self.bridge_available = None
                self.bridge_version = 0
                tail = self._log_tail(log_path)
                handle = getattr(self, "_log_handle", None)
                if handle is not None:
                    try:
                        handle.close()
                    except Exception:
                        pass
                    self._log_handle = None
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                # calibre-server --enable-local-write 是全局单实例（跨书库）：
                # 本进程内多个书库测试时，停掉其它库的 server 后重试一次。
                conflict = ("另一个" in tail or "another" in tail.lower()
                            or "another calibre program" in tail.lower())
                if conflict and not getattr(self, "_retried_conflict", False):
                    self._retried_conflict = True
                    _stop_other_servers(self)
                    # 直接递归内部实现：外层 start_server 统一负责 write_seq
                    # 递增（不能在持 _lock 时拿 write_lock，M4）
                    return self._start_server(timeout)
                self._retried_conflict = False
                raise ChannelError(
                    "calibre-server 在 %ss 内未就绪（端口 %d）。日志尾部：\n%s"
                    % (timeout, self.port, tail))
            self._retried_conflict = False
            return True

    @staticmethod
    def _log_tail(path, limit=1200):
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - limit))
                return f.read().decode("utf-8", "replace")
        except OSError:
            return "(无日志)"

    def _wait_ready(self, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return False
            try:
                st, _ = self.http_raw("/ajax/library-info", timeout=3)
                if st == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    # ---------- 端口复用确认 / 孤儿回收 / bridge 能力 ----------

    def _same_library(self, lib_name):
        """二次确认端口上的 server 真的是这个库。

        `library_map` 只有 basename，`D:\\a\\library` 与 `C:\\b\\library` 无法
        区分；用「书数 + 首书标题」与本地 metadata.db 对齐（空库只比书数为 0）。
        """
        try:
            ours = self.sql("SELECT COUNT(*) FROM books")[0][0]
        except (sqlite3.Error, IndexError, TypeError):
            ours = None
        try:
            # 真值端点只认 path 形式（/ajax/search/{library_id}）
            st, data = self.http_raw(
                "/ajax/search/%s?query=&num=1"
                % _urlquote(lib_name, safe=""), timeout=5)
            if st != 200:
                return False
            info = json.loads(data.decode("utf-8", "replace") or "{}")
            total = info.get("total_num")
            ids = info.get("book_ids") or []
        except Exception:
            return False
        if ours is not None and total is not None:
            try:
                if int(total) != int(ours):
                    return False
            except (TypeError, ValueError):
                return False
        if ours and ids:
            try:
                st, data = self.http_raw(
                    "/ajax/book/%d/%s"
                    % (int(ids[0]), _urlquote(lib_name, safe="")), timeout=5)
                if st != 200:
                    return False
                book = json.loads(data.decode("utf-8", "replace") or "{}")
                title = book.get("title")
                if isinstance(title, dict):
                    title = title.get("title") or title.get("title_sort")
                row = self.sql("SELECT title FROM books WHERE id=?",
                               (int(ids[0]),))
                return bool(row) and str(row[0][0]) == str(title)
            except Exception:
                return False
        return True

    def _probe_bridge_state(self, timeout=10):
        """探测 server 侧 bridge，返回 True/False/None（P1-2）。

        True=有 bridge（已记录协议版本）；False=明确无 bridge（HTTP 404/400、
        响应缺少 bridge_version 等）；None=连接异常/超时等未知状态——不能
        据此永久禁用 bridge，调用方应保持 None 以便后续重试。
        """
        try:
            # ping 是只读命令：走 cdb_read_cmd（不占 write_lock——探测可能在
            # 持 _lock 时发生，写队列会造成 ABBA，M4 同理）
            ans = self.cdb_read_cmd("mybooks_ping", [], timeout=timeout)
        except Exception as e:
            if Channel._comp_connection_error(e):
                return None
            self.bridge_version = 0
            return False
        if not isinstance(ans, dict) or not ans.get("bridge_version"):
            self.bridge_version = 0
            return False
        try:
            self.bridge_version = int(ans.get("bridge_version") or 0)
        except (TypeError, ValueError):
            self.bridge_version = 0
        return True

    def _probe_bridge(self):
        """探测外部 server 的 bridge；记录协议版本（P2-8）。

        v1 只有写命令没有 composite_values；只判 truthy 会把 v1 当可用，导致
        composite RPC 404 被吞成空分类。bridge_version < 2 时 composite_values
        直接返回 {}（其它 bridge 命令仍可用）。

        保留 bool 语义供旧调用：未知状态（None）按 False 处理；需要区分
        未知/明确无 bridge 的调用方用 `_probe_bridge_state`。
        """
        return self._probe_bridge_state() is True

    def _probe_bridge_compat(self, timeout=10):
        """探测 bridge 并保留 None（未知）语义，兼容覆盖 `_probe_bridge` 的
        子类/测试替身（P1-2）。

        标准实现走 `_probe_bridge_state`（True/False/None）；若实例
        monkeypatch 或子类/测试替身覆盖了 `_probe_bridge`，沿用其返回值
        （None 透传，其余转 bool）。
        """
        inst_override = "_probe_bridge" in (getattr(self, "__dict__", None) or {})
        cls_probe = getattr(type(self), "_probe_bridge", None)
        if inst_override or cls_probe is not _DEFAULT_PROBE_BRIDGE:
            probe = getattr(self, "_probe_bridge", None)
            if probe is not None:
                try:
                    val = probe()
                except Exception:
                    return None
                if val is None:
                    return None
                return bool(val)
        probe_state = getattr(self, "_probe_bridge_state", None)
        if probe_state is None:
            return None
        try:
            return probe_state(timeout=timeout)
        except TypeError:
            # 兼容不接受 timeout 参数的无参测试替身
            return probe_state()

    def _write_server_pid(self, pid):
        with _LIVE_SERVER_LOCK:
            _LIVE_SERVER_PIDS.add(int(pid))
        try:
            os.makedirs(os.path.dirname(self._server_pid_path), exist_ok=True)
            with open(self._server_pid_path, "w", encoding="ascii") as f:
                f.write(str(int(pid)))
        except OSError:
            pass

    def _remove_server_pid(self, pid=None):
        if pid is not None:
            with _LIVE_SERVER_LOCK:
                _LIVE_SERVER_PIDS.discard(int(pid))
        try:
            os.remove(self._server_pid_path)
        except OSError:
            pass

    def _kill_stale_server(self):
        """回收遗留的 calibre-server 孤儿。

        优先用 psutil 按「命令行包含本书库路径」识别（pid 文件可能因崩溃/旧版本
        缺失，实测安装页 os._exit 重启后会留下无 pid 文件的孤儿，堵住全局单实例
        互斥体，后续所有写操作报『另一个 calibre-server 正在运行』）。
        """
        exclude = set()
        with _LIVE_SERVER_LOCK:
            exclude |= _LIVE_SERVER_PIDS
        if self._proc is not None:
            exclude.add(self._proc.pid)
        killed = _kill_servers_for_library(self.library, exclude)
        if killed:
            time.sleep(1.0)  # 等全局互斥体随进程退出释放
            try:
                os.remove(self._server_pid_path)
            except OSError:
                pass
            return True
        return self._kill_stale_server_by_pid()

    def _kill_stale_server_by_pid(self):
        """pid 文件兜底（psutil 不可用时/进程命令行不可见时）。"""
        pid = None
        try:
            with open(self._server_pid_path, "r", encoding="ascii") as f:
                pid = int((f.read() or "").strip())
        except (OSError, ValueError):
            self._remove_server_pid()
            return False
        if pid <= 0 or pid == os.getpid():
            self._remove_server_pid()
            return False
        with _LIVE_SERVER_LOCK:
            if pid in _LIVE_SERVER_PIDS:
                return False  # 本进程自己 spawn 的，绝不能杀
        if self._proc is not None and self._proc.pid == pid:
            return False
        on_windows = os.name == "nt"
        try:
            if on_windows:
                out = subprocess.run(
                    ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                    capture_output=True, timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if b"calibre-server" not in (out.stdout or b"").lower():
                    self._remove_server_pid()
                    return False
            else:
                with open("/proc/%d/cmdline" % pid, "rb") as f:
                    if b"calibre-server" not in f.read():
                        self._remove_server_pid()
                        return False
        except Exception:
            self._remove_server_pid()
            return False
        try:
            if on_windows:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.kill(pid, 15)
            time.sleep(1.0)
        except Exception:
            pass
        self._remove_server_pid()
        return True

    def stop_server(self):
        with self._lock:
            pid = self._proc.pid if self._proc is not None else None
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._proc = None
            self._external = False
            self._spawned_server = False
            self.bridge_available = None
            self.bridge_version = 0
            self._remove_server_pid(pid)
            handle = getattr(self, "_log_handle", None)
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
                self._log_handle = None

    def ensure_server(self):
        if getattr(self, "_external", False):
            return
        if not (self._proc and self._proc.poll() is None):
            self.start_server()

    def _reset_dead_server(self):
        """写请求连接中断后清理已退出的 server，交给 ensure_server 重启。"""
        if getattr(self, "_external", False):
            self._external = False
            self._proc = None
            return
        proc = getattr(self, "_proc", None)
        if proc is not None and proc.poll() is not None:
            self._proc = None

    # ---------- HTTP ----------

    def http_raw(self, path, timeout=20):
        url = self.base_url + path
        with self._http_opener.open(url, timeout=timeout) as r:
            return r.status, r.read()

    def http_json(self, path, timeout=20):
        st, data = self.http_raw(path, timeout)
        if st != 200:
            raise ChannelError(f"HTTP {st}: {path}")
        return json.loads(data.decode("utf-8"))

    def ajax_search(self, query):
        """搜索表达式透传。返回 list[int]。

        分页拉取期间若 DB 写状态变化（db_mtime/write_seq 改变，例：分页跨过
        一次写库），结果可能混用新旧状态：重新从头分页最多两次；两次都变则
        返回最后一次结果（debug 日志）。

        分页中途抛 ChannelError 时：若 (db_mtime, write_seq) 已变化且还有
        重试次数，多半是写库/建列导致分页状态失效 → 从头重试；状态未变或
        重试次数用尽则原样抛（P1-4）。
        """
        result = None
        for attempt in range(2):
            before = (self.db_mtime(), self.write_seq)
            try:
                result = self._ajax_search_pages(query)
            except ChannelError:
                after = (self.db_mtime(), self.write_seq)
                if after != before and attempt < 1:
                    logging.getLogger(__name__).debug(
                        "ajax_search 分页期间 DB 状态变化且分页失败，重试"
                        "（第 %d 次）：%s", attempt + 1, query)
                    continue
                raise
            after = (self.db_mtime(), self.write_seq)
            if after == before:
                return result
            logging.getLogger(__name__).debug(
                "ajax_search 分页期间 DB 状态变化，重新分页（第 %d 次）：%s",
                attempt + 1, query)
        return result

    def _ajax_search_pages(self, query):
        """搜索表达式透传的实际分页实现。返回 list[int]。

        真值语义（7.6 实测）：
        - 可解析但无匹配（如 `foo:::bar`）→ 200 + 空结果；
        - 语法错误（`(`、`a and`）→ server 端 500（进程内 ParseException），
          这里包成 ChannelError，不能静默当空（P2-7）。
        /ajax/search 的 num 默认 100（calibre srv.ajax.get_pagination），必须显式
        分页拉全量，否则搜索结果永远截断在 100 条。7.6/9.x 都返回
        dict{book_ids,total_num}：用 total_num 校验每一页，中途失败（HTTPError/
        非 200/提前空页）必须抛 ChannelError，不能静默返回半截结果（P2-2）。
        同一 id 重复返回（服务器 bug）会让 `ids[:total]` 静默少书 → 显式报错。
        旧返回（裸 list）没有 total_num，保持「本页不足 page_size 即结束」逻辑。
        """
        page_size = 1000
        ids = []
        offset = 0
        total = None

        def _checked(result):
            if len(set(result)) != len(result):
                raise ChannelError(
                    "ajax_search 返回重复 id（query=%r）：%d 条里只有 %d 个不同"
                    % (query, len(result), len(set(result))))
            return result

        while True:
            page = offset // page_size + 1
            try:
                st, data = self.http_raw(
                    "/ajax/search/%s?query=%s&num=%d&offset=%d"
                    % (_urlquote(self.lib_name, safe=""), urlquote(query),
                       page_size, offset))
            except urllib.error.HTTPError as e:
                raise ChannelError(
                    "ajax_search 第 %d 页失败（query=%r offset=%d）：HTTP %s"
                    % (page, query, offset, e.code))
            except urllib.error.URLError as e:
                raise ChannelError(
                    "ajax_search 第 %d 页连接失败（query=%r offset=%d）：%s"
                    % (page, query, offset, e))
            if st != 200:
                raise ChannelError(
                    "ajax_search 第 %d 页失败（query=%r offset=%d）：HTTP %s"
                    % (page, query, offset, st))
            body = json.loads(data.decode("utf-8"))
            if isinstance(body, dict):
                batch = body.get("book_ids") or []
                page_total = body.get("total_num")
                if page_total is not None:
                    try:
                        total = int(page_total)
                    except (TypeError, ValueError):
                        total = None
            else:  # 旧版返回裸 list，无 total_num
                batch = body or []
            batch = list(batch)
            ids.extend(batch)
            offset += len(batch)
            if total is not None:
                if len(ids) >= total:
                    return _checked(ids[:total])
                if not batch:
                    # offset < total_num 却拿到空页：服务器提前终止，报错而不是
                    # 把半截结果当真值（也避免死循环）
                    raise ChannelError(
                        "ajax_search 提前结束（query=%r）：已取 %d/%d 条"
                        "（offset=%d）" % (query, len(ids), total, offset))
                continue
            if len(batch) < page_size:
                return _checked(ids)

    def ajax_book(self, book_id):
        return self.http_json("/ajax/book/%d/%s"
                              % (int(book_id),
                                 _urlquote(self.lib_name, safe="")))

    def get_binary(self, path, timeout=30):
        try:
            st, data = self.http_raw(path, timeout)
        except urllib.error.HTTPError:
            return None
        return data if st == 200 else None

    # ---------- calibredb（本地建列 / Phase 2 远程写） ----------

    def _run_calibredb(self, args, timeout=120):
        exe = calibre_exe(self.calibre_bin, "calibredb")
        try:
            p = subprocess.run([exe] + [str(a) for a in args],
                               capture_output=True, timeout=timeout,
                               stdin=subprocess.DEVNULL,
                               env=_calibre_child_env(),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return (p.returncode,
                    p.stdout.decode("utf-8", "replace"),
                    p.stderr.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace")
            err = (e.stderr or b"").decode("utf-8", "replace")
            return (-9, out, err + f"\n[TIMEOUT {timeout}s]")

    def create_custom_column_local(self, label, name, datatype, is_multiple=False):
        """本地模式建列（远程不可用，spike 实测）。要求 server 停着；由调用方管理。

        健壮性：calibre 9.6 的 calibredb 在 close() 时可能死等
        MaintainPageCounts 线程（py-spy 实锤：Cache.close → wait_for_worker_shutdown
        → ptempfile.base_dir/mkdtemp 热循环）。因此**以 DB 里列是否真的出现为成功
        判据**：出现后给 5s 优雅退出，超时直接杀（写入已完成）。
        """
        exe = calibre_exe(self.calibre_bin, "calibredb")
        args = [exe, "--library-path", self.library, "add_custom_column",
                label, name, datatype] + (["--is-multiple"] if is_multiple else [])
        self._custom_cols = None
        self._custom_cols_key = None
        self._db_labels_cache = None
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, env=_calibre_child_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.time() + 120
        try:
            while time.time() < deadline:
                if self._custom_column_exists(label):
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=10)
                    return 0
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            out, err = proc.communicate(timeout=15)
            out = out.decode("utf-8", "replace")
            err = err.decode("utf-8", "replace")
            if proc.returncode == 0 or "already exists" in (out + err):
                return 0
            raise ChannelError(f"add_custom_column {label} 失败: {(err or out)[:300]}")
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass

    def _custom_column_exists(self, label):
        try:
            rows = self.sql(
                "SELECT 1 FROM custom_columns WHERE label=?", (label,))
            return bool(rows)
        except sqlite3.Error:
            return False

    # ---------- 写通道（Phase 2：calibre-server /cdb/* JSON 端点） ----------
    # 走服务器自己的 Cache 写（与 calibredb/GUI 同一条实现路径）：目录改名、
    # sort/author_sort 触发维护、FTS、封面/格式落盘语义全部由 calibre 保证。
    # 端点依据（7.6 源码 srv/cdb.py，9.6 实测一致）：
    #   POST /cdb/set-fields/{id}   {'changes': {...}}   → 逐字段 db.set_field
    #   POST /cdb/cmd/add/0         ['empty', metadata] → db.add_books 空书目
    #   POST /cdb/delete-books/{ids}                     → db.remove_books
    # JSON 编码沿用 calibre 的 CANARY 协议（datetime/set/Metadata 三种 wrapper）。

    def _write_headers(self):
        return {"Content-Type": "application/json", "Accept": "application/json"}

    def _write_post(self, path, payload, timeout=120, _retry=True,
                    _busy_retries=5, _busy_deadline=None):
        # 单写队列下沉到最底层端点：set_field/remove_formats/delete/bridge 命令
        # 全部串行（RLock，重试/嵌套调用可重入）。
        with self.write_lock:
            return self._write_post_unlocked(path, payload, timeout, _retry,
                                             _busy_retries, _busy_deadline)

    def _write_post_unlocked(self, path, payload, timeout=120, _retry=True,
                             _busy_retries=5, _busy_deadline=None):
        self.ensure_server()
        sep = "&" if "?" in path else "?"
        url = (self.base_url + path + sep + "library_id="
               + _urlquote(self.lib_name))
        data = json.dumps(payload, default=_json_enc).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers=self._write_headers())
        try:
            with self._http_opener.open(req, timeout=timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            try:
                text = e.read().decode("utf-8", "replace")
            except ConnectionError:
                text = ""
            # /cdb/cmd/add 不是幂等操作：若 server 实际已入库后抛 500，重试会
            # 产生重复书目；只对 set-fields/delete 等可重入端点做占用重试。
            if (e.code == 500 and _busy_retries > 0
                    and not path.startswith("/cdb/cmd/add")):
                # Windows 上 calibre 改 title/authors 等字段时会先检查书目录内
                # 文件是否被占用（copy_files.windows_check_if_files_in_use）。
                # 阅读器/目录扫描/杀毒软件短暂持有 TXT/EPUB 句柄都会让它抛
                # WinError 32，calibre-server 直接回 500（响应体为空，细节只在
                # server 日志里）。等一小拍让 server 把 traceback 写进日志，再
                # 判断是否为占用；是则退避重试（写队列本来就串行）。
                if _busy_deadline is None:
                    _busy_deadline = time.monotonic() + 20
                time.sleep(0.35)
                try:
                    tail = self._log_tail(self._server_log_path(), 4000)
                except OSError:
                    tail = ""
                busy = ("WinError 32" in tail
                        or "另一个程序正在使用此文件" in tail
                        or "being used by another process" in tail)
                remaining = _busy_deadline - time.monotonic()
                if busy and remaining > 0:
                    delay = min(0.4 * (2 ** (5 - _busy_retries)), remaining)
                    sys.stderr.write(
                        "[shim] calibre 写端点文件被占用，%0.1fs 后重试 %s\n"
                        % (delay, path))
                    time.sleep(delay)
                    return self._write_post_unlocked(
                        path, payload, min(timeout, 15), _retry,
                        _busy_retries - 1, _busy_deadline)
            raise ChannelError(
                "写端点 HTTP %s %s: %s" % (e.code, path, text[:600]))
        except ConnectionAbortedError as e:
            # Windows 上 server 中途退出/被重置时，getresponse/read 可能抛出
            # 裸 WinError 10053（ConnectionAbortedError），不是 URLError。
            # 只对这个类型在可重入写端点上重试一次；ConnectionResetError /
            # RemoteDisconnected 等仍走下面通用分支，保持 P1-3 契约不变。
            if _retry and getattr(self, "_external", False):
                self._recover_external_connection(e)
                return self._write_post(path, payload, timeout, _retry=False)
            if _retry and not path.startswith("/cdb/cmd/add"):
                sys.stderr.write(
                    "[shim] calibre 写端点连接中断，重试 %s: %s\n" % (path, e))
                self._reset_dead_server()
                return self._write_post_unlocked(path, payload, timeout,
                                                 _retry=False)
            raise ChannelError("写端点连接中断 %s: %s" % (path, e))
        except (urllib.error.URLError, ConnectionError, TimeoutError,
                http.client.HTTPException, OSError) as e:
            # 请求发出后 socket 断开/超时可能抛原始 ConnectionError/
            # TimeoutError/RemoteDisconnected（http.client.HTTPException），
            # 不只 URLError：统一触发外部恢复 + ChannelError 包装（P1-3）。
            # 复用到的外部 server 可能已退出：只有端口确实不可连才清
            # _external 后自启重试；端口仍可连则保持 external，只重探
            # bridge，绝不 kill 存活的外部 server（P1-1）。
            if _retry and getattr(self, "_external", False):
                self._recover_external_connection(e)
                return self._write_post(path, payload, timeout, _retry=False)
            raise ChannelError("写端点连接失败 %s: %s" % (path, e))
        try:
            ans = json.loads(body.decode("utf-8")) if body else None
        except ValueError:
            raise ChannelError("写端点返回非 JSON: %r" % body[:300])
        if isinstance(ans, dict) and ans.get("err"):
            raise ChannelError("calibre 写操作失败: %s\n%s"
                               % (ans.get("err"),
                                  (ans.get("tb") or "")[-1500:]))
        return ans

    def _note_write(self):
        with self.write_lock:
            self.write_seq += 1

    def cdb_cmd(self, cmd, args, timeout=120):
        """通用 /cdb/cmd/{cmd}/0 RPC（返回 result 段）。"""
        return self._cdb_result(
            self._write_post("/cdb/cmd/%s/0" % cmd, list(args),
                             timeout=timeout))

    def cdb_read_cmd(self, cmd, args, timeout=120):
        """只读 /cdb/cmd RPC：不占写队列（读路径专用）。

        build_rows 可能在行缓存锁内调用（composite 值），若再抢 write_lock，
        会与「持 write_lock 再读行缓存」的写方法（rename_items/set_tags 等）
        形成 ABBA 死锁；只读命令不需要写串行化，用不带写队列的 POST。
        只读命令也不做 WinError32 占用重试（那是写端点的语义，重试只会把
        ioloop 卡更久，M4）。
        """
        return self._cdb_result(
            self._write_post_unlocked("/cdb/cmd/%s/0" % cmd, list(args),
                                      timeout=timeout, _retry=False,
                                      _busy_retries=0))

    @staticmethod
    def _cdb_result(ans):
        if isinstance(ans, dict) and "result" in ans:
            return ans["result"]
        return ans

    _ITEM_TABLES = {
        "authors": ("authors", "name"),
        "tags": ("tags", "name"),
        "series": ("series", "name"),
        "publisher": ("publishers", "name"),
    }

    def _custom_column_meta(self):
        """label → (colnum, datatype, is_multiple, normalized)：custom_columns 真值。

        按 db_mtime 失效：外部进程（calibredb/GUI）加列后 canonical names /
        is_multiple 能跟上（P2-9）。
        """
        key = self.db_mtime()
        if self._custom_cols is None:
            stale = True
        else:
            stale = getattr(self, "_custom_cols_key", None) != key
        if stale:
            try:
                rows = self.sql(
                    "SELECT id, label, datatype, is_multiple, normalized "
                    "FROM custom_columns")
            except sqlite3.Error:
                rows = []
            self._custom_cols = {
                str(label): {"colnum": int(cid), "datatype": datatype,
                             "is_multiple": bool(im), "normalized": bool(norm)}
                for cid, label, datatype, im, norm in rows
            }
            self._custom_cols_key = key
        return self._custom_cols

    def _custom_column_is_multiple(self, colnum):
        """该自定义列是否多值（custom_columns.is_multiple 真值；未知按单值）。"""
        for meta in self._custom_column_meta().values():
            if int(meta.get("colnum", -1)) == int(colnum):
                return bool(meta.get("is_multiple"))
        return False

    def _canonical_names(self, field):
        """字段现有 item 名的大小写真值映射（casefold → 原值）。"""
        if field in self._ITEM_TABLES:
            table, col = self._ITEM_TABLES[field]
        elif str(field).startswith("#"):
            meta = self._custom_column_meta().get(str(field)[1:])
            if (not meta or not meta.get("normalized")
                    or meta.get("datatype") not in ("text", "series",
                                                    "enumeration")):
                return None
            table, col = "custom_column_%d" % meta["colnum"], "value"
        else:
            return None
        try:
            rows = self.sql("SELECT %s FROM %s" % (col, table))
        except sqlite3.Error:
            return None
        return {str(v).casefold(): v for (v,) in rows if v is not None}

    @staticmethod
    def _canon_value(value, names, multiple):
        if multiple:
            if isinstance(value, str):
                value = [value]
            return [names.get(str(x).casefold(), x) for x in value]
        if isinstance(value, str):
            return names.get(value.casefold(), value)
        return value

    @staticmethod
    def _normalize_cover(value):
        """GIF/BMP/WebP 封面 → JPEG（服务器 set-fields 只收 jpeg/png）。"""
        if not isinstance(value, str) or not value.startswith("data:"):
            return value
        try:
            raw = base64.b64decode(value.split(",", 1)[1])
        except Exception:
            return value
        if raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n":
            return value
        try:
            from PIL import Image

            image = Image.open(io.BytesIO(raw))
            image.load()
            if image.format in ("JPEG", "PNG"):
                return value
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=95)
            return ("data:image/jpeg;base64,"
                    + base64.b64encode(out.getvalue()).decode("ascii"))
        except Exception:
            return value

    def _prepare_changes(self, changes, allow_case_change=True):
        changes = dict(changes)
        if "cover" in changes:
            changes["cover"] = self._normalize_cover(changes["cover"])
        if allow_case_change:
            return changes
        custom = None
        for field in list(changes):
            if str(field).endswith("_index"):
                continue
            if field in self._ITEM_TABLES:
                multiple = field in ("authors", "tags")
            elif str(field).startswith("#"):
                if custom is None:
                    custom = self._custom_column_meta()
                meta = custom.get(str(field)[1:])
                if not meta:
                    continue
                multiple = meta.get("is_multiple")
            else:
                continue
            names = self._canonical_names(field)
            if not names:
                continue
            changes[field] = self._canon_value(changes[field], names, multiple)
        return changes

    def set_book_fields(self, book_id, changes, allow_case_change=True,
                        timeout=120):
        """单书多字段写（GUI 同款端点）。返回受影响 book_id 集合。"""
        changes = self._prepare_changes(changes, allow_case_change)
        ans = self._write_post(
            "/cdb/set-fields/%d" % int(book_id),
            {"changes": changes, "loaded_book_ids": [int(book_id)]},
            timeout=timeout)
        self._note_write()
        if isinstance(ans, dict):
            return {int(k) for k in ans}
        return {int(book_id)}

    def add_empty_book(self, mi_dict, timeout=180):
        """空书目创建（db.add_books 路径）。返回 (book_id, duplicate)。"""
        ans = self.cdb_cmd(
            "add", ["empty", {_SER_CANARY: 2, "v": mi_dict}], timeout=timeout)
        ids, duplicate = ans[0], bool(ans[1])
        if not ids:
            raise ChannelError("create_book_entry 未返回 book id")
        self._note_write()
        return int(ids[0]), duplicate

    def add_format_upload(self, book_id, fmt, data, timeout=180):
        """格式上载（base64 进 set-fields，GUI 同款通道）。"""
        payload = ("data:application/octet-stream;base64,"
                   + base64.b64encode(data).decode("ascii"))
        self.set_book_fields(
            book_id, {"added_formats": [{"ext": str(fmt).upper(),
                                         "data_url": payload}]},
            timeout=timeout)
        return True

    def remove_formats(self, book_id, fmts, timeout=120):
        self.set_book_fields(
            book_id, {"removed_formats": [str(f).upper() for f in fmts]},
            timeout=timeout)

    def delete_books(self, ids, timeout=180):
        csv = ",".join(str(int(i)) for i in ids)
        self._write_post("/cdb/delete-books/%s" % csv, None, timeout=timeout)
        self._note_write()

    # ---------- server 插件桥：stock HTTP 没有的写操作 ----------
    # 命令模块由 _shim/server_plugin.py 在 calibre-server 进程内注入
    # （calibre.db.cli.cmd_mybooks_*），经通用 /cdb/cmd/{name}/0 调用。

    def is_server_running(self):
        if getattr(self, "_external", False):
            if self.bridge_available is None:
                self.bridge_available = self._probe_bridge_compat()
            return True
        proc = getattr(self, "_proc", None)
        return bool(proc is not None and proc.poll() is None)

    def _bridge_cmd(self, cmd, args, timeout=120):
        if self.bridge_available is False:
            raise ChannelError(
                "当前 calibre-server 没有 mybooks bridge 插件（外部复用的 stock "
                "server，或 customize.py.json 注册失败），无法执行 %s" % cmd)
        ans = self.cdb_cmd(cmd, args, timeout=timeout)
        if cmd != "mybooks_ping":
            self._note_write()
        return ans

    def restore_book(self, book_id, timeout=120):
        return self._bridge_cmd("mybooks_restore_book", [int(book_id)],
                                timeout=timeout)

    def remove_books_permanent(self, ids, timeout=180):
        return self._bridge_cmd(
            "mybooks_remove_permanent", [[int(i) for i in ids]],
            timeout=timeout)

    def remove_formats_db_only(self, book_id, fmts, timeout=120):
        return self._bridge_cmd(
            "mybooks_remove_formats_db_only",
            [int(book_id), [str(f).upper() for f in fmts]], timeout=timeout)

    def create_book_entry(self, mi_dict, cover_b64=None, add_duplicates=True,
                          force_id=None, timeout=180):
        return self._bridge_cmd(
            "mybooks_create_book_entry",
            [{_SER_CANARY: 2, "v": mi_dict}, cover_b64,
             bool(add_duplicates), force_id], timeout=timeout)

    def set_prefs(self, values, timeout=60):
        return self._bridge_cmd("mybooks_set_prefs", [dict(values)],
                                timeout=timeout)

    # ---------- composite 渲染值（server bridge 批量） ----------

    def _comp_ensure(self):
        """懒初始化 composite 缓存状态（裸 Channel 实例并发安全）。"""
        lock = getattr(self, "_comp_lock", None)
        if lock is not None:
            return lock
        with _COMP_STATE_LOCK:
            if getattr(self, "_comp_lock", None) is None:
                self._comp_lock = threading.Lock()
                self._comp_cache = {}
                self._comp_fail = {}
                self._comp_last_warn = None
                self._warm_inflight = False
                self._warm_next_try = 0.0
                if getattr(self, "bridge_version", None) is None:
                    self.bridge_version = 0
        return self._comp_lock

    def _comp_bridge_ok(self):
        """bridge 是否支持 composite_values（版本 <2 直接跳过，P2-8）。"""
        if getattr(self, "bridge_available", None) is False:
            return False
        if getattr(self, "_external", False) and self.bridge_available is None:
            self.bridge_available = self._probe_bridge_compat()
        return int(getattr(self, "bridge_version", 0) or 0) >= 2

    def _comp_log_failure(self, exc, expected, key):
        """失败日志：预期降级 debug；意外错误 warning（60s 限流一次）。"""
        logger = logging.getLogger(__name__)
        if expected:
            logger.debug("composite_values 降级为空（预期）：%s", exc)
            return
        now = time.monotonic()
        last = getattr(self, "_comp_last_warn", None)
        if last is None or last[0] != key or now - last[1] > 60:
            self._comp_last_warn = (key, now)
            logger.warning("composite_values 失败（composite 列降级为空）：%s",
                           exc)

    @staticmethod
    def _comp_expected_error(exc):
        """预期降级：外部 stock/旧 bridge（404）、bridge 命令缺失。"""
        msg = str(exc or "")
        return any(token in msg
                   for token in ("mybooks bridge", "bridge", "HTTP 404",
                                 "HTTP 400"))

    @staticmethod
    def _comp_connection_error(exc):
        """连接类失败（外部 server 已退出/不可达），区别于普通 HTTP 错误。

        只认真正的连接异常类型（ConnectionError/TimeoutError/URLError/
        http.client.RemoteDisconnected 等）；ChannelError 仅在消息明确是
        「连接失败」包装时算。**不能**把 HTTP 502/503/504 或响应体里的
        子串当连接失败——它们是服务器正常返回的响应（可能是单次请求/
        模板错误），据此清 external 会误杀仍存活的外部 server（P1-1a）。
        """
        if isinstance(exc, urllib.error.HTTPError):
            return False  # HTTPError 是 URLError 子类，必须先排除
        if isinstance(exc, (ConnectionError, TimeoutError,
                            urllib.error.URLError,
                            http.client.HTTPException)):
            return True
        if isinstance(exc, ChannelError):
            msg = str(exc or "")
            if "连接失败" not in msg:
                return False
            # HTTP/业务错误包装的响应体里即使含「连接失败」也不能当成
            # 连接异常（写端点 HTTP 错误、非 JSON 响应、calibre 写操作失败）
            prefixes = ("写端点 HTTP ", "写端点返回非 JSON",
                        "calibre 写操作失败")
            return not msg.startswith(prefixes)
        return False

    def _recover_external_connection(self, exc):
        """外部 server 连接异常后的安全恢复（P1-1）。

        返回 True=确认外部 server 失联并已清掉 external 状态（调用方可以
        预热/重试启动）；False=保持 external（端口仍可连或非连接异常）。

        流程：先轻量探端口（TCP connect）。端口仍可连 → 保持 _external，
        复位 bridge 状态后在**锁外**用短超时重探一次 bridge（连接异常/
        超时时保持 None 以便后续重试，不永久禁用），不 spawn/kill；端口
        不可连 → 持 _lock 二次确认后清状态。
        """
        if not getattr(self, "_external", False):
            return False
        if not self._comp_connection_error(exc):
            return False
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = _COMP_STATE_LOCK
        with lock:
            if not getattr(self, "_external", False):
                return False
        if self._server_port_alive():
            with lock:
                if not getattr(self, "_external", False):
                    return False
                self.bridge_available = None
                self.bridge_version = 0
            # 锁外做 HTTP 探测（短超时 3s），不持 _lock 阻塞 start/stop
            probe_compat = getattr(self, "_probe_bridge_compat", None)
            if probe_compat is not None:
                state = probe_compat(timeout=3)
            else:
                # 兼容仅实现 `_probe_bridge` 的测试替身/裸对象
                probe = getattr(self, "_probe_bridge", None)
                if probe is None:
                    state = None
                else:
                    try:
                        state = probe()
                    except Exception:
                        state = None
                    if state is not None:
                        state = bool(state)
            with lock:
                if not getattr(self, "_external", False):
                    return False
                if state is None:
                    # 未知（连接异常/超时）：保持 None，后续可再探测
                    self.bridge_available = None
                    self.bridge_version = 0
                else:
                    self.bridge_available = bool(state)
                    if state is False:
                        self.bridge_version = 0
            return False
        with lock:
            if not getattr(self, "_external", False):
                return False
            # 端口不可连：才清 external 状态交由调用方预热/重启
            self._external = False
            self._proc = None
            self.bridge_available = None
            self.bridge_version = 0
            return True

    def _comp_mark_failure(self, names, key):
        with self._comp_lock:
            until = time.monotonic() + _COMP_FAIL_TTL
            for name in names:
                self._comp_fail[name] = (key, until)

    def _warm_server_async(self):
        """后台预热 calibre-server（daemon、单飞、失败退避 60s，M4）。

        读路径（HTTP handler / ioloop）绝不能同步 spawn server；预热完成时
        start_server 会递增 write_seq，下一次读自动重建行并取到 composite。
        """
        if not getattr(self, "library", None):
            return
        now = time.monotonic()
        with self._comp_lock:
            if self._warm_inflight or now < self._warm_next_try:
                return
            self._warm_inflight = True

        def _run():
            ok = False
            try:
                ok = bool(self.start_server())
            except Exception as e:
                logging.getLogger(__name__).debug(
                    "calibre-server 后台预热失败：%s", e)
            finally:
                with self._comp_lock:
                    self._warm_inflight = False
                    if not ok:
                        self._warm_next_try = (
                            time.monotonic() + _COMP_WARM_BACKOFF)

        threading.Thread(target=_run, name="shim-comp-warm",
                         daemon=True).start()

    def composite_values(self, names, book_ids=None, timeout=_COMP_RPC_TIMEOUT):
        """批量取 composite 自定义列渲染值：{name: {book_id: value}}（P2-3）。

        值只能由 calibre 模板引擎算，走 server 侧 bridge 命令
        `mybooks_composite_values`（用只读 RPC `cdb_read_cmd`：**不能**用
        `_bridge_cmd`，它会 `_note_write()` 递增 write_seq 导致 build_rows
        无限重建；也不能占用 write_lock，见 cdb_read_cmd 的 ABBA 说明）。

        缓存（M2/M5）：per-name 缓存 (mtime, write_seq) → {bid: value}，由
        `_comp_lock` 保护、单次原子替换；`book_ids=None` 表示全库（先
        `SELECT id FROM books`，按 2000 个 id 分 chunk 走 bridge，结果标记
        full）；显式 ids 先查全库缓存取子集，未命中只请求这些 id（不把局部
        结果当全库）。

        失败（M3）：成功缓存绝不写入失败值；失败只记 60s TTL 负缓存避免
        反复重试，成功时清除；server 预热完成会递增 write_seq，key 变即
        自动恢复。server 未运行时不发 RPC（M4）：触发后台预热并返回 {}。
        """
        names = [str(n) for n in names]
        if not names:
            return {}
        lock = self._comp_ensure()
        key = (self.db_mtime(), self.write_seq)
        full_request = book_ids is None
        want = (sorted({int(b) for b in book_ids})
                if book_ids is not None else None)
        want_set = set(want) if want is not None else None
        out = {}
        missing = []
        now = time.monotonic()
        with lock:
            for name in names:
                entry = self._comp_cache.get(name)
                if entry is not None and entry[0] == key:
                    vals, full = entry[1], entry[2]
                    if want_set is not None:
                        # 显式 ids：全库缓存命中，或局部缓存覆盖了所请求的 id
                        if full or want_set <= set(vals):
                            out[name] = {bid: vals[bid] for bid in want_set
                                         if bid in vals}
                            continue
                        # 只命中部分缓存：先保留已命中的子集，未命中 id 再取；
                        # 后续 server 停/RPC 失败返回时不能丢掉这部分值。
                        subset = {bid: vals[bid] for bid in want_set
                                  if bid in vals}
                        if subset:
                            out[name] = subset
                    elif full:
                        out[name] = dict(vals)
                        continue
                    elif vals:
                        # 全库请求命中部分缓存：先保留部分值
                        out[name] = dict(vals)
                fail = self._comp_fail.get(name)
                if fail is not None and fail[0] == key and now < fail[1]:
                    continue
                missing.append(name)
        if not missing:
            # 有列命中缓存、有列在 60s 负缓存窗内：缓存列照常返回，别把
            # 已成功的值一起丢成空（P2-1）
            return out
        if not self._server_up():
            # 不阻塞：后台预热，本次未缓存列降级为空；不写失败缓存（下次读再试）
            self._warm_server_async()
            return out
        if not self._comp_bridge_ok():
            self._comp_log_failure(
                "calibre-server 未加载 v2 mybooks bridge（或版本过旧）",
                True, key)
            self._comp_mark_failure(missing, key)
            return out
        # 全库请求：取全部 id 以便分 chunk；取不到时退回让 server 自己解析
        if want is None:
            try:
                want = sorted(int(row[0]) for row in
                              self.sql("SELECT id FROM books"))
                want_set = set(want)
            except Exception:
                want = None
        # 每个 name 需要哪些 id（显式 ids 时先用已有局部缓存）
        with lock:
            per_name_ids = {}
            union = set()
            for name in missing:
                if want is None:  # 全库交给 server 解析
                    per_name_ids[name] = None
                    union = None
                    continue
                entry = self._comp_cache.get(name)
                have = {}
                if entry is not None and entry[0] == key and not entry[2]:
                    have = entry[1]
                need = [bid for bid in want if bid not in have]
                per_name_ids[name] = need
                if union is not None:
                    union.update(need)
        if all(ids == [] for ids in per_name_ids.values()):
            # 全部命中局部缓存：直接取子集（不把局部结果标记成全库）
            with lock:
                for name in missing:
                    entry = self._comp_cache.get(name)
                    vals = (entry[1]
                            if entry is not None and entry[0] == key else {})
                    out[name] = {bid: vals[bid] for bid in want_set
                                 if bid in vals}
            return out
        fetched = {}
        try:
            if union is None:
                chunks = [None]
            else:
                ids_all = sorted(union)
                chunks = ([ids_all[i:i + _COMP_CHUNK]
                           for i in range(0, len(ids_all), _COMP_CHUNK)]
                          if ids_all else [])
            fetch_names = [n for n in missing if per_name_ids.get(n) != []]
            for chunk in chunks:
                ans = self.cdb_read_cmd(
                    "mybooks_composite_values", [fetch_names, chunk],
                    timeout=timeout)
                if not isinstance(ans, dict):
                    raise ChannelError(
                        "mybooks_composite_values 返回非 dict：%r"
                        % (type(ans).__name__,))
                ans_names = {str(k) for k in ans}
                lack = [n for n in fetch_names if n not in ans_names]
                if lack:
                    raise ChannelError(
                        "mybooks_composite_values 缺少列：%r" % (lack,))
                for raw_name, pairs in ans.items():
                    name = str(raw_name)
                    if name not in fetch_names:
                        continue
                    # pairs 非 list 视为失败（与返回非 dict/缺列同等对待），
                    # 不能 skip 后当成功空值（P2-6）
                    if not isinstance(pairs, list):
                        raise ChannelError(
                            "mybooks_composite_values 列 %r 值非 list：%r"
                            % (name, type(pairs).__name__))
                    vals = fetched.setdefault(name, {})
                    for pair in pairs:
                        try:
                            bid, value = pair
                            vals[int(bid)] = value
                        except (TypeError, ValueError):
                            continue
        except Exception as e:
            if self._recover_external_connection(e):
                # 复用的外部 server 确实失联（端口不可连）：清 external
                # 状态后后台重新预热；端口仍可连时 helper 只重探 bridge，
                # 不 spawn/kill（本轮按失败 TTL 返回；普通 HTTP 500/模板
                # 错误不误清，P1-1）。
                self._warm_server_async()
            with lock:
                for name in missing:
                    got = fetched.get(name)
                    if not got:
                        continue
                    entry = self._comp_cache.get(name)
                    if entry is not None and entry[0] == key:
                        merged = dict(entry[1])
                    else:
                        merged = {}
                    merged.update(got)
                    # 多 chunk 中途失败：已成功取到的 chunk 写入 per-name
                    # 局部缓存（非 full），并合并进返回结果，不能丢（P1-3）
                    self._comp_cache[name] = (key, merged, False)
                    if full_request or want_set is None:
                        out[name] = dict(merged)
                    else:
                        out[name] = {bid: merged[bid] for bid in want_set
                                     if bid in merged}
            self._comp_log_failure(e, self._comp_expected_error(e), key)
            self._comp_mark_failure(missing, key)
            # 保留本次已命中的其它列/部分缓存值（P2-1）以及已取到的 chunk
            return out
        with lock:
            for name in missing:
                got = fetched.get(name)
                entry = self._comp_cache.get(name)
                if entry is not None and entry[0] == key:
                    merged = dict(entry[1])
                    full = entry[2]
                else:
                    merged = {}
                    full = False
                if got:
                    merged.update(got)
                if full_request:
                    # 全库请求（含 SQL 取 ids 失败时交给 server 解析）→ 缓存标记
                    # 全库。若按 want 是否仍为 None 判断，SQL 成功取到 ids 后
                    # 会误标局部，后续 get_categories 每次都要扫全部 id 判断。
                    full = True
                self._comp_cache[name] = (key, merged, full)
                self._comp_fail.pop(name, None)
                if full_request:
                    out[name] = dict(merged)
                else:
                    out[name] = {bid: merged[bid] for bid in want_set
                                 if bid in merged}
        return out

    # ---------- metadata.db 只读直连 ----------

    def _sql_uri(self):
        path = os.path.join(self.library, "metadata.db")
        p = path.replace("\\", "/")
        if p.startswith("//"):  # UNC：file://server/share/...
            return "file:" + _urlquote(p, safe="/:") + "?mode=ro"
        return "file:" + _urlquote(p, safe="/:") + "?mode=ro"

    def sql(self, query, args=()):
        conn = sqlite3.connect(self._sql_uri(), uri=True, timeout=5)
        try:
            return conn.execute(query, args).fetchall()
        finally:
            conn.close()

    def invalidate_rows(self):
        """行缓存由 DataCache 持有（每次 LibraryDatabase 实例化独立）；
        mybooks 建列后会重建 LibraryDatabase，故这里无需动作，仅留钩子。"""
        return

    def db_mtime(self):
        """metadata.db（含 WAL/SHM）的 mtime；写后缓存失效依据。"""
        best = 0.0
        for suffix in ("", "-wal", "-shm"):
            p = os.path.join(self.library, "metadata.db" + suffix)
            try:
                best = max(best, os.stat(p).st_mtime)
            except OSError:
                pass
        return best

    def load_prefs(self):
        prefs = {}
        for key, val in self.sql("SELECT key, val FROM preferences"):
            try:
                prefs[key] = json.loads(val) if isinstance(val, (str, bytes)) else val
            except Exception:
                prefs[key] = val
        return prefs

    def field_meta_all(self):
        """preferences.field_metadata 全量（标准+自定义+尾部，rec_index 为真值）。

        7.6 建列时 calibre 自己写这份布局；10 列时尾部槽位会整体后移。
        """
        fm = self.load_prefs().get("field_metadata") or {}
        return {str(k): v for k, v in fm.items() if isinstance(v, dict)}

    # ---------- 字段布局（prefs 真值 / custom_columns 回退） ----------

    def _books_has_pages(self):
        """该库是否有标准 pages 字段（calibre 9.x；7.6 没有）。只读一次并缓存。

        9.x 的 pages 不在 books 表（数值在 books_pages_link），先看 prefs 的
        field_metadata 是否收录 pages，再退回 sqlite_master 查链接表（P2-11）。
        """
        cached = getattr(self, "_has_pages", None)
        if cached is not None:
            return cached
        cached = False
        try:
            if "pages" in self.field_meta_all():
                cached = True
            else:
                cached = bool(self.sql(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='books_pages_link'"))
        except sqlite3.Error:
            cached = False
        self._has_pages = cached
        return cached

    def _db_custom_column_schema(self):
        """custom_columns 表的 label → (id, datatype) 映射；sqlite 失败返回 None。"""
        key = self.db_mtime()
        cached = getattr(self, "_db_labels_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            rows = self.sql(
                "SELECT label, id, datatype FROM custom_columns")
        except sqlite3.Error:
            return None
        schema = {}
        for label, cid, datatype in rows:
            if label is None or cid is None:
                continue
            schema[str(label)] = (int(cid), str(datatype or ""))
        self._db_labels_cache = (key, schema)
        return schema

    def _prefs_layout_valid(self, full):
        """prefs.field_metadata 是否与 DB custom_columns 一致（stale 检测）。

        prefs 缺少 DB 中已建的列（或列已删）时两套 rec_index 布局不一致，
        不能混用：整体弃用 prefs，改用 custom_columns 回退布局（P1-1 要求 4）。
        比较 label → (colnum/id, datatype) 映射：同 label 但 colnum 或
        datatype 变了也属于 stale prefs，必须回退。
        """
        schema = self._db_custom_column_schema()
        if schema is None:
            return True  # 读不到 DB 时保持现状，信任 prefs
        prefs_schema = {}
        for key, meta in full.items():
            if not str(key).startswith("#") or not isinstance(meta, dict):
                continue
            if not meta.get("is_custom"):
                continue
            colnum = meta.get("colnum")
            if colnum is None:
                continue
            try:
                prefs_schema[str(key)[1:]] = (
                    int(colnum), str(meta.get("datatype") or ""))
            except (TypeError, ValueError):
                return False
        return schema == prefs_schema

    @staticmethod
    def _custom_is_multiple(datatype, is_multiple, display):
        """custom_columns.is_multiple/display → field_metadata.is_multiple 真值。

        真值（7.6 backend.py:730-737）：text 多值默认 cache_to_list='|'、
        ui_to_list=','、list_to_ui=', '；display.is_names 时 UI 口径换成 '&'；
        composite 用 ','；非多值 {}。
        """
        if not is_multiple:
            return {}
        if display.get("is_names"):
            return {"cache_to_list": "|", "ui_to_list": "&",
                    "list_to_ui": " & "}
        if datatype == "composite":
            return {"cache_to_list": ",", "ui_to_list": ",",
                    "list_to_ui": ", "}
        return {"cache_to_list": "|", "ui_to_list": ",",
                "list_to_ui": ", "}

    def _read_custom_column_meta(self):
        """从 custom_columns 表重建自定义列布局（无 prefs / prefs 过期时回退）。

        真值（calibre backend.initialize_tables）：自定义列按 label 排序依次
        占 rec；series 列额外 +1 一个 index 槽；calibre 9.x 的 pages 占 rec 22
        （7.6 无 pages）。is_category = normalized（rating 列也是分类，P2-1）；
        is_editable 取 custom_columns.editable。
        """
        try:
            rows = self.sql(
                "SELECT id, label, name, datatype, is_multiple, display, "
                "editable FROM custom_columns ORDER BY label")
        except sqlite3.Error:
            return {}
        rec = 22 if self._books_has_pages() else 21
        out = {}
        for cid, label, name, datatype, is_multiple, display, editable in rows:
            key = "#" + label
            try:
                disp = json.loads(display) if display else {}
            except Exception:
                disp = {}
            if not isinstance(disp, dict):
                disp = {}
            rec += 1
            editable = True if editable is None else bool(editable)
            out[key] = {
                "kind": "field",
                "table": "custom_column_%d" % int(cid),
                "column": "value",
                "datatype": datatype,
                "display": disp,
                "is_category": datatype not in (
                    "datetime", "comments", "int", "bool", "float",
                    "composite"),
                "is_csp": False,
                "is_custom": True,
                "is_editable": editable,
                "is_multiple": self._custom_is_multiple(
                    str(datatype), bool(is_multiple), disp),
                "label": label,
                "name": name,
                "rec_index": rec,
                "search_terms": [key],
                "link_column": "value",
                "category_sort": "value",
                "colnum": int(cid),
            }
            if datatype == "series":
                rec += 1
                out[key + "_index"] = {
                    "kind": "field", "table": None, "column": None,
                    "datatype": "float", "display": {}, "is_category": False,
                    "is_csp": False, "is_custom": False, "is_editable": False,
                    "is_multiple": {}, "label": label + "_index", "name": "",
                    "rec_index": rec, "search_terms": [key + "_index"],
                    "link_column": None, "category_sort": None, "colnum": None,
                }
        return out

    @staticmethod
    def _pages_field_meta(rec_index):
        """calibre 9.x 标准字段 pages 的元数据（数值在 books_pages_link）。"""
        return {"kind": "field", "table": "books_pages_link",
                "column": "value", "datatype": "int", "display": {},
                "rec_index": int(rec_index), "is_custom": False,
                "is_category": False, "is_csp": False, "is_editable": False,
                "is_multiple": {}, "label": "pages", "name": "Pages",
                "search_terms": ["pages"]}

    def _fallback_layout(self):
        """回退布局：(自定义列 meta, 尾部槽位 rec)。

        尾部 4 槽 = 「所有自定义列（含 series index）之后」依次 +1..+4
        （真值 backend.py 的 base 递推），绝不能再用固定 31-34。
        """
        custom = self._read_custom_column_meta()
        base = max(STANDARD_FIELD_MAP.values())
        if self._books_has_pages():
            base = max(base, 22)  # calibre 9.x：pages 占 rec 22
        for meta in custom.values():
            base = max(base, int(meta["rec_index"]))
        tail = {name: base + i
                for i, name in enumerate(TAIL_FIELD_NAMES, 1)}
        return custom, tail

    def _prefs_layout(self):
        """统一布局入口：返回 (布局 dict, 是否用了 prefs)。

        prefs.field_metadata 存在且与 custom_columns 一致时：
        - 正常齐全 → 原样使用（rec_index 是真值，含随意尾部槽位）；
        - 缺尾部 4 槽的 rec_index，或尾部 rec 与任何自定义列（含 series
          index 槽）撞槽 → 只修补/替换尾部槽位（P2-4：有效但缺尾部时若不补，
          ondevice 会与自定义列 rec 撞槽覆盖列值）。
        prefs 缺失/过期 → custom_columns 回退布局（尾部动态跟自定义列之后）。
        """
        full = self.field_meta_all()
        if full and self._prefs_layout_valid(full):
            out = self._patch_prefs_tail(full)
            if self._books_has_pages() and "pages" not in out:
                out = dict(out)
                occupied = set()
                for key, meta in out.items():
                    if key == "pages" or not isinstance(meta, dict):
                        continue
                    rec = meta.get("rec_index")
                    if rec is not None:
                        occupied.add(int(rec))
                rec = 22
                while rec in occupied:
                    rec += 1
                out["pages"] = self._pages_field_meta(rec)
            return out, True
        custom, tail = self._fallback_layout()
        out = dict(custom)
        if self._books_has_pages():
            # 9.x 标准字段 pages（数值在 books_pages_link，build_rows 不填）：
            # 回退布局也要让 FieldMetadata/field_for 认识它（P2-11）
            out["pages"] = self._pages_field_meta(22)
        for name, rec in tail.items():
            out[name] = {"rec_index": rec}
        return out, False

    def _patch_prefs_tail(self, full):
        """prefs 布局补齐/替换尾部 4 槽（仅在缺失/撞槽时；正常时原样返回）。

        先逐个修补缺失 rec/撞非尾槽的尾部键；无论是否修补，只要四个尾部
        rec 之间有重复或与任何非尾槽（标准字段/pages/#自定义）撞槽，说明
        prefs 的尾部整体不可信 → 四个槽统一改用按当前 prefs 布局 occupied
        计算的空闲连续槽位（从 max(occupied)+1 起，遇 occupied 跳过）。
        不能直接用 _fallback_layout 的尾部：它按 DB 重建的 rec 计算，可能
        低于 prefs 自定义列的实际 rec（如 prefs 自定义列 rec=23 而 DB 重建
        为 22），会把 tail 放到 23 覆盖自定义列（P1-2）。只缺个别尾部键、
        其余 rec 自洽时保留原值（如 ondevice=99 的既有语义）。
        """
        tail_set = set(TAIL_FIELD_NAMES)
        occupied = set(STANDARD_FIELD_MAP.values())
        if self._books_has_pages() and "pages" not in full:
            occupied.add(22)  # calibre 9.x pages 预留槽
        for key, meta in full.items():
            if str(key) in tail_set or not isinstance(meta, dict):
                continue
            rec = meta.get("rec_index")
            if rec is None:
                continue
            try:
                occupied.add(int(rec))
            except (TypeError, ValueError):
                continue

        def _free_tail():
            out = {}
            rec = (max(occupied) + 1) if occupied else 0
            for name in TAIL_FIELD_NAMES:
                while rec in occupied:
                    rec += 1
                out[name] = rec
                rec += 1
            return out

        free_tail = _free_tail()
        out = dict(full)
        for name in TAIL_FIELD_NAMES:
            meta = full.get(name)
            rec = meta.get("rec_index") if isinstance(meta, dict) else None
            bad_rec = None
            try:
                bad_rec = None if rec is None else int(rec)
            except (TypeError, ValueError):
                bad_rec = None
            if rec is None or bad_rec is None or bad_rec in occupied:
                entry = dict(out.get(name) or {})
                entry["rec_index"] = free_tail[name]
                out[name] = entry

        def _tail_ok():
            recs = []
            for name in TAIL_FIELD_NAMES:
                meta = out.get(name)
                rec = meta.get("rec_index") if isinstance(meta, dict) else None
                try:
                    recs.append(int(rec))
                except (TypeError, ValueError):
                    return False
            if len(set(recs)) != len(recs):
                return False
            return not (set(recs) & occupied)

        if not _tail_ok():
            for name in TAIL_FIELD_NAMES:
                entry = dict(out.get(name) or {})
                entry["rec_index"] = free_tail[name]
                out[name] = entry
            # 替换后复查互斥：理论上必过；万一仍冲突（不应发生），按
            # occupied+已用槽重新分配连续槽位。
            if not _tail_ok():
                used = set(occupied)
                for name in TAIL_FIELD_NAMES:
                    rec = (max(used) + 1) if used else 0
                    entry = dict(out.get(name) or {})
                    entry["rec_index"] = rec
                    out[name] = entry
                    used.add(rec)
        return out

    def effective_field_meta(self):
        """FieldMetadata 构建源：prefs 全量优先；缺失/过期时回退重建布局。

        回退时补上尾部 4 槽的 {"rec_index"}，FieldMetadata 会用它覆盖
        _std_fm_gen 里的固定默认值，保证 fm 与 field_map/build_rows 同一布局。
        """
        return self._prefs_layout()[0]

    def custom_field_meta(self):
        """自定义列元数据（含 rec_index/colnum/datatype/is_multiple）。

        7.6（生产钉版）：prefs 的 field_metadata 为唯一真值（布局有效时）。
        9.x 升级库没有该键，或 prefs 与 custom_columns 表不一致（stale）→
        从 custom_columns 表重建（含 series 的 _index 槽）。
        """
        full, _used_prefs = self._prefs_layout()
        return {k: v for k, v in full.items() if str(k).startswith("#")}

    def field_map(self):
        """FIELD_MAP：prefs 真值布局优先；缺失/过期时按 custom_columns 回退。

        键：标准/尾部字段名、自定义列 colnum(int)、自定义 series 的
        "<colnum>_index" 槽。回退时尾部 4 槽 = 所有自定义列之后 +1..+4，
        硬编码 31-34 会在 ≥10 个自定义列时与自定义列相撞（P1-1）。
        """
        full, used_prefs = self._prefs_layout()
        if used_prefs:
            out = {}
            for key, meta in full.items():
                rec = meta.get("rec_index")
                if rec is None:
                    continue
                rec = int(rec)
                colnum = meta.get("colnum")
                if meta.get("is_custom") and colnum is not None:
                    out[int(colnum)] = rec
                elif key.startswith("#") and key.endswith("_index"):
                    base = full.get(key[:-6]) or {}
                    if base.get("colnum") is not None:
                        out["%d_index" % int(base["colnum"])] = rec
                else:
                    out[key] = rec
            return out
        custom, tail = self._fallback_layout()
        out = dict(STANDARD_FIELD_MAP)
        if self._books_has_pages():
            out["pages"] = 22  # calibre 9.x 标准字段，build_rows 不填（None）
        label_to_colnum = {}
        for key, meta in custom.items():
            if meta.get("colnum") is None:
                continue
            colnum = int(meta["colnum"])
            label_to_colnum[str(meta.get("label") or str(key)[1:])] = colnum
            out[colnum] = int(meta["rec_index"])
        # 自定义 series 的 "<colnum>_index" 槽（build_rows 写 extra 用）
        for key, meta in custom.items():
            if meta.get("colnum") is not None:
                continue
            label = str(meta.get("label") or str(key)[1:])
            if label.endswith("_index"):
                label = label[:-6]
            colnum = label_to_colnum.get(label)
            if colnum is not None:
                out["%d_index" % colnum] = int(meta["rec_index"])
        out.update(tail)
        return out

    def row_len(self):
        fmap = self.field_map()
        return max(fmap.values()) + 1 if fmap else ROW_LEN

    # ---------- 行合成（calibre data.iterall() 等价物，行=定长 list，索引=rec_index） ----------

    def build_rows(self):
        custom = self.custom_field_meta()
        fmap = self.field_map()
        nrows = self.row_len()
        books = self.sql(
            "SELECT id, title, sort, timestamp, pubdate, uuid, series_index, "
            "author_sort, path, last_modified, has_cover FROM books ORDER BY id")
        authors_by_book = self._link_names("authors", "books_authors_link",
                                           "name", "author")
        tags_by_book = self._link_names("tags", "books_tags_link", "name", "tag")
        langs_by_book = self._link_names("languages", "books_languages_link",
                                         "lang_code", "lang_code")
        pubs_by_book = self._link_names("publishers", "books_publishers_link",
                                        "name", "publisher")
        series_by_book = self._link_names("series", "books_series_link",
                                          "name", "series")
        ratings_by_book = {}
        for bid, val in self.sql(
                "SELECT l.book, r.rating FROM books_ratings_link l "
                "JOIN ratings r ON r.id = l.rating"):
            ratings_by_book[bid] = val
        fmts_by_book = {}
        for bid, fmt in self.sql("SELECT book, format FROM data ORDER BY id"):
            fmts_by_book.setdefault(bid, []).append(fmt)
        sizes_by_book = dict(self.sql(
            "SELECT book, MAX(uncompressed_size) FROM data GROUP BY book"))
        ident_by_book = {}
        for bid, typ, val in self.sql("SELECT book, type, val FROM identifiers"):
            ident_by_book.setdefault(bid, []).append(f"{typ}:{val}")
        comments_by_book = dict(self.sql("SELECT book, text FROM comments"))

        # 自定义列 {colnum: {book: [value, ...]}}（含 series 的 extra 索引）+
        # 多值列的 cache 拼接分隔符（真值行内就是 cache_to_list 拼接串，
        # 例如 "甲|乙"）。composite 列没有存储表，值只能由 calibre 模板引擎
        # 渲染（server 进程 Cache.composite_for），单独批量取（P2-3）。
        custom_values = {}
        custom_extras = {}
        custom_seps = {}
        comp_names = []
        for key, meta in custom.items():
            if meta.get("colnum") is None:
                continue
            if meta.get("datatype") == "composite":
                comp_names.append(str(key))
                continue
            colnum = int(meta["colnum"])
            custom_values[colnum] = self._custom_col_values(colnum)
            custom_extras[colnum] = self._custom_col_extra(colnum)
            ism = meta.get("is_multiple")
            custom_seps[colnum] = (ism.get("cache_to_list")
                                   if isinstance(ism, dict) else None)
        # 一次请求取全部 composite 值（只请求本次涉及的书，channel 负责 chunk）；
        # server 未运行/无 bridge 时降级为空（行内回落 ''，M4/M5）
        comp_values = (self.composite_values(
            comp_names, book_ids=[row[0] for row in books])
            if comp_names else {})

        rec = {k: v for k, v in fmap.items() if isinstance(k, str)}
        rows = []
        for (bid, title, sort, timestamp, pubdate, uuid, series_index,
             author_sort, path, last_modified, has_cover) in books:
            row = [None] * nrows
            row[rec["id"]] = bid
            row[rec["title"]] = title
            # calibre 行内 authors 以 "," 连接；作者名内部的逗号存为 "|"（管道约定）
            row[rec["authors"]] = ",".join(
                a.replace(",", "|") for a in authors_by_book.get(bid, []))
            row[rec["timestamp"]] = timestamp
            row[rec["size"]] = sizes_by_book.get(bid)
            row[rec["rating"]] = ratings_by_book.get(bid)
            row[rec["tags"]] = ",".join(tags_by_book.get(bid, []))
            row[rec["comments"]] = comments_by_book.get(bid)
            row[rec["series"]] = (series_by_book.get(bid) or [None])[0]
            row[rec["publisher"]] = (pubs_by_book.get(bid) or [None])[0]
            row[rec["series_index"]] = series_index
            row[rec["sort"]] = sort
            row[rec["author_sort"]] = author_sort
            row[rec["formats"]] = ",".join(fmts_by_book.get(bid, []))
            row[rec["path"]] = path
            row[rec["pubdate"]] = pubdate
            row[rec["uuid"]] = uuid
            # 真值：cover 行值来自 books.has_cover（不是文件存在性）
            row[rec["cover"]] = bool(has_cover)
            row[rec["au_map"]] = ""
            row[rec["last_modified"]] = last_modified
            row[rec["identifiers"]] = ",".join(ident_by_book.get(bid, []))
            row[rec["languages"]] = ",".join(langs_by_book.get(bid, []))
            for key, meta in custom.items():
                if meta.get("colnum") is None:
                    continue
                colnum = int(meta["colnum"])
                if meta.get("datatype") == "composite":
                    # 真值：composite 行内是模板引擎整串渲染值，无值=''
                    row[fmap[colnum]] = (comp_values.get(key) or {}).get(bid, "")
                    continue
                vals = custom_values[colnum].get(bid)
                sep = custom_seps[colnum]
                if sep:
                    # 多值列：行内按 cache_to_list 拼接（真值 sortconcat_bar）；
                    # 无值时真值 gdad 是 None 而不是 ""（P2-2）
                    joined = sep.join(str(v) for v in (vals or ()))
                    row[fmap[colnum]] = joined if joined else None
                else:
                    # 单值列：_custom_col_values 直接给标量（M6，不分配 list）
                    row[fmap[colnum]] = vals
                idx_key = "%d_index" % colnum
                if idx_key in fmap:
                    row[fmap[idx_key]] = custom_extras[colnum].get(bid)
            for name, val in (("ondevice", None), ("marked", None),
                              ("series_sort", ""), ("in_tag_browser", None)):
                if name in rec and rec[name] < nrows:
                    row[rec[name]] = val
            rows.append(row)
        return rows

    def _custom_cache_bucket(self):
        key = (self.db_mtime(), self.write_seq)
        if getattr(self, "_cc_key", None) != key:
            self._cc_key = key
            self._cc = {}
        return self._cc

    def _warn_sql_fallback(self, key, exc):
        """SQL 降级告警（同 key 60s 限流一次，避免读路径刷日志）。"""
        warned = getattr(self, "_sql_warned", None)
        if warned is None:
            warned = self._sql_warned = {}
        now = time.monotonic()
        last = warned.get(key)
        if last is not None and now - last < 60:
            return
        warned[key] = now
        logging.getLogger(__name__).warning("shim SQL 降级（%s）：%s", key, exc)

    def _custom_col_values(self, colnum):
        """{book: value} / {book: [values]}，按该列 is_multiple 决定形态（M6）。

        多值自定义列（text/is_multiple）在链接表里每个值一行，必须按链接行序
        聚合为列表（真值 sortconcat_bar 按 link.id 拼接），不能后值覆盖前值；
        单值列直接存标量，不再给每本书分配单元素 list（内存，M6）。
        任何 sqlite3.Error（不只 OperationalError）降级空 + warning 限流。
        """
        cache = self._custom_cache_bucket()
        if colnum in cache:
            return cache[colnum][0]
        multiple = self._custom_column_is_multiple(colnum)
        table = f"custom_column_{colnum}"
        link = f"books_custom_column_{colnum}_link"
        values, extras = {}, {}

        def _put(book, val):
            if multiple:
                values.setdefault(book, []).append(val)
            else:
                values[book] = val

        try:
            cols = [c[1] for c in self.sql(f"PRAGMA table_info({table})")]
        except sqlite3.Error as e:
            self._warn_sql_fallback("custom_col_values:%d" % colnum, e)
            cache[colnum] = ({}, {})
            return cache[colnum][0]
        if "book" in cols:
            # 直存型：custom_column_N(id, book, value)（非 normalized 单值列）
            try:
                for book, val in self.sql(
                        f"SELECT book, value FROM {table} ORDER BY id"):
                    _put(book, val)
            except sqlite3.Error as e:
                self._warn_sql_fallback("custom_col_values:%d" % colnum, e)
        else:
            # 链接型：custom_column_N(id, value[, link]) + books_custom_column_N_link(book, value, extra)
            # 只有 series 列的链接表才有 extra 列；普通 text 列直接查 l.extra 会
            # 报 "no such column"（预期差异，不应降级告警/白跑一次查询）。
            try:
                link_cols = {c[1] for c in self.sql(
                    f"PRAGMA table_info({link})")}
            except sqlite3.Error:
                link_cols = set()
            has_extra = "extra" in link_cols
            try:
                if has_extra:
                    rows = self.sql(
                        f"SELECT l.book, t.value, l.extra FROM {link} l "
                        f"JOIN {table} t ON t.id = l.value ORDER BY l.id")
                else:
                    rows = [(book, val, None) for book, val in self.sql(
                        f"SELECT l.book, t.value FROM {link} l "
                        f"JOIN {table} t ON t.id = l.value ORDER BY l.id")]
                for book, val, extra in rows:
                    _put(book, val)
                    if extra is not None:
                        extras[book] = extra
            except sqlite3.Error as e:
                self._warn_sql_fallback("custom_col_values:%d" % colnum, e)
                try:
                    for book, val in self.sql(
                            f"SELECT l.book, t.value FROM {link} l "
                            f"JOIN {table} t ON t.id = l.value ORDER BY l.id"):
                        _put(book, val)
                except sqlite3.Error as e2:
                    self._warn_sql_fallback(
                        "custom_col_values:%d" % colnum, e2)
        cache[colnum] = (values, extras)
        return values

    def _custom_col_extra(self, colnum):
        """series 型自定义列的索引 {book: extra}。"""
        self._custom_col_values(colnum)
        return self._custom_cache_bucket().get(colnum, ({}, {}))[1]

    def custom_col_tables(self, colnum):
        """(table 有 book 列?, 存在) —— 供 fields/get_custom 分支。"""
        table = f"custom_column_{colnum}"
        try:
            cols = [c[1] for c in self.sql(f"PRAGMA table_info({table})")]
        except sqlite3.OperationalError:
            return False, False
        return ("book" in cols), True

    def _link_names(self, table, link_table, name_col, fk_col):
        """{book: [name...]}；主表列名与链接表外键名不同（authors.name vs .author）。"""
        try:
            rows = self.sql(
                f"SELECT l.book, t.{name_col} FROM {link_table} l "
                f"JOIN {table} t ON t.id = l.{fk_col} ORDER BY l.id")
        except sqlite3.OperationalError:
            return {}
        out = {}
        for bid, name in rows:
            out.setdefault(bid, []).append(name)
        return out


_singletons = {}
# 保存原始 `_probe_bridge` 引用，供 `_probe_bridge_compat` 识别测试 monkeypatch
_DEFAULT_PROBE_BRIDGE = Channel._probe_bridge
_singleton_lock = threading.Lock()


def get_channel(library, calibre_bin=None, port=0):
    key = os.path.abspath(library)
    with _singleton_lock:
        ch = _singletons.get(key)
        if ch is None:
            ch = Channel(library, calibre_bin, port)
            _singletons[key] = ch
        return ch


def _stop_all_servers():
    with _singleton_lock:
        chans = list(_singletons.values())
    for ch in chans:
        try:
            ch.stop_server()
        except Exception:
            pass


def _stop_other_servers(keep):
    with _singleton_lock:
        chans = [c for c in _singletons.values() if c is not keep]
    for ch in chans:
        try:
            ch.stop_server()
        except Exception:
            pass


atexit.register(_stop_all_servers)
