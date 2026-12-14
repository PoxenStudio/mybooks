# -*- coding: utf-8 -*-
"""shim 私有通道层：与 calibre 子进程通道的所有交互集中在此。

三个通道（对应 spike 结论）：
1. calibre-server 常驻子进程 —— 读：/ajax/*（搜索表达式原样透传）+ /get/*（二进制）
2. calibredb 子进程 —— 本地模式（建自定义列等须停服操作）+ 远程模式（Phase 2 写路径）
3. metadata.db 只读直连（sqlite3）—— prefs/field_metadata/行合成/分类项 id 等纯数据读

注意（spike-report §6）：
- 书库路径 <75 字符
- calibredb 远程模式 stdout 尾部有 `Using proxies: {...}` → 一律 raw_decode
- /ajax/search 返回 dict{book_ids}，非法表达式 200+空
"""
import atexit
import base64
import datetime
import hashlib
import io
import json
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
TAIL_FIELD_MAP = {"ondevice": 31, "marked": 32, "series_sort": 33, "in_tag_browser": 34}
ROW_LEN = 35


def urlquote(s):
    return _urlquote(s)


def find_calibre_bin(explicit=None):
    if explicit:
        return explicit
    env = os.environ.get("SHIM_CALIBRE_BIN")
    if env and os.path.isdir(env):
        return env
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
    for suffix in (".exe", ""):
        exe = os.path.join(bin_dir, name + suffix)
        if os.path.exists(exe):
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
        with _START_LOCK:
            return self._start_server(timeout)

    def _start_server(self, timeout=90):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            # 上次进程异常退出可能留下 calibre-server 孤儿（全局单实例互斥体），
            # 先按 pid 文件回收，否则新 server 会永远等不到监听。
            self._kill_stale_server()
            if not self.port:
                self.port = int(os.environ.get("SHIM_SERVER_PORT") or 0) or self._pick_port()
            self.base_url = "http://127.0.0.1:%d" % self.port
            # 端口上已有 server（例：上个测试进程的残留/外部启动）→ 校验书库后复用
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
                    if mine is not None and self._same_library(mine):
                        self.lib_name = mine
                        self._proc = None
                        self._external = True
                        self.bridge_available = self._probe_bridge()
                        if not self.bridge_available:
                            sys.stderr.write(
                                "[shim] 复用的外部 calibre-server 未加载 mybooks "
                                "bridge 插件：书库命名保持 stock，回收站恢复/"
                                "永久删除/prefs 写入不可用\n")
                        return
                    # 端口被其它书库/不同库占用：钉死端口则报错，否则换端口重试
                    if os.environ.get("SHIM_SERVER_PORT"):
                        raise ChannelError(
                            "端口 %d 上已有其它书库的 calibre-server（%r），"
                            "拒绝复用以免读写错库" % (self.port, lm))
                    self.port = self._pick_port()
                    self.base_url = "http://127.0.0.1:%d" % self.port
            except ChannelError:
                raise
            except Exception:
                pass
            self._external = False
            # server 侧 bridge 插件（路径命名 + /cdb 命令）必须在 spawn 前注册
            bridge_path = ensure_bridge_plugin()
            if not bridge_path:
                sys.stderr.write(
                    "[shim] bridge 插件注册失败（customize.py.json 不可写？）："
                    "UTF-8 命名与回收站恢复/永久删除等命令不可用\n")
            exe = calibre_exe(self.calibre_bin, "calibre-server")
            args = [
                exe, self.library,
                "--port", str(self.port),
                "--listen-on", "127.0.0.1",
                "--enable-local-write",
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
            self._proc = subprocess.Popen(
                args, stdout=self._log_handle, stderr=self._log_handle,
                stdin=subprocess.DEVNULL, env=child_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _assign_to_kill_on_close_job(self._proc)
            self._write_server_pid(self._proc.pid)
            self.bridge_available = bool(bridge_path)
            ready = self._wait_ready(timeout)
            if not ready:
                proc = self._proc
                failed_pid = proc.pid if proc is not None else None
                self._proc = None
                self._remove_server_pid(failed_pid)
                self.bridge_available = None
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
                    return self.start_server(timeout)
                self._retried_conflict = False
                raise ChannelError(
                    "calibre-server 在 %ss 内未就绪（端口 %d）。日志尾部：\n%s"
                    % (timeout, self.port, tail))
            self._retried_conflict = False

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
            st, data = self.http_raw(
                "/ajax/search?library_id=%s&query=&num=1" % _urlquote(lib_name),
                timeout=5)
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
                    "/ajax/book/%d?library_id=%s"
                    % (int(ids[0]), _urlquote(lib_name)), timeout=5)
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

    def _probe_bridge(self):
        try:
            ans = self.cdb_cmd("mybooks_ping", [], timeout=10)
            return bool(isinstance(ans, dict) and ans.get("bridge_version"))
        except Exception:
            return False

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
            self.bridge_available = None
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
        """搜索表达式透传。返回 list[int]；非法表达式=空（与真 calibre 一致不报错）。

        /ajax/search 的 num 默认 100（calibre srv.ajax.get_pagination），必须显式
        分页拉全量，否则搜索结果永远截断在 100 条。
        """
        page_size = 1000
        ids = []
        offset = 0
        while True:
            try:
                st, data = self.http_raw(
                    "/ajax/search/%s?query=%s&num=%d&offset=%d"
                    % (_urlquote(self.lib_name, safe=""), urlquote(query),
                       page_size, offset))
            except urllib.error.HTTPError:
                return ids
            if st != 200:
                return ids
            body = json.loads(data.decode("utf-8"))
            batch = (body.get("book_ids") if isinstance(body, dict)  # 9.x: dict{book_ids}
                     else body) or []
            batch = list(batch)
            ids.extend(batch)
            if len(batch) < page_size:
                break
            offset += len(batch)
        return ids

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
            text = e.read().decode("utf-8", "replace")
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
        except urllib.error.URLError as e:
            # 复用到的外部 server 可能已退出：清 _external 后自启一次重试。
            if _retry and getattr(self, "_external", False):
                self._external = False
                self._proc = None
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
        ans = self._write_post("/cdb/cmd/%s/0" % cmd, list(args),
                               timeout=timeout)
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
        """label → (表格列名, datatype, is_multiple)；只缓存 normalized 列。"""
        if self._custom_cols is None:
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
        return self._custom_cols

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
        if self._external:
            if self.bridge_available is None:
                self.bridge_available = self._probe_bridge()
            return True
        return bool(self._proc is not None and self._proc.poll() is None)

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

    def effective_field_meta(self):
        """FieldMetadata 构建源：prefs 全量优先，缺失时回退重建的自定义列。"""
        return self.field_meta_all() or self.custom_field_meta()

    def custom_field_meta(self):
        """自定义列元数据（含 rec_index/colnum/datatype）。

        7.6（生产钉版）：db preferences 的 field_metadata 为唯一真值。
        9.x 升级库没有该键 → 从 custom_columns 表重建（含 series 的 _index 槽）。
        """
        full = self.field_meta_all()
        if full:
            return {k: v for k, v in full.items() if str(k).startswith("#")}
        try:
            rows = self.sql(
                "SELECT id, label, name, datatype, is_multiple, display "
                "FROM custom_columns ORDER BY label")
            has_pages = bool(self.sql(
                "SELECT 1 FROM pragma_table_info('books') WHERE name='pages'"))
        except sqlite3.Error:
            return {}
        out = {}
        rec = 22 if has_pages else 21
        for cid, label, name, datatype, is_multiple, display in rows:
            key = "#" + label
            try:
                disp = json.loads(display) if display else {}
            except Exception:
                disp = {}
            rec += 1
            out[key] = {
                "kind": "field",
                "table": "custom_column_%d" % int(cid),
                "column": "value",
                "datatype": datatype,
                "display": disp,
                "is_category": datatype in ("text", "enumeration", "series"),
                "is_csp": False,
                "is_custom": True,
                "is_editable": True,
                "is_multiple": {},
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

    def field_map(self):
        """FIELD_MAP：优先用 preferences 真值布局（rec_index 含尾部槽位）。

        键：标准/尾部字段名、自定义列 colnum(int)、自定义 series 的
        "<colnum>_index" 槽。prefs 缺失时回退：标准 22 + 自定义按 label 排序，
        series 列额外 +1，尾部 4 槽。
        """
        full = self.field_meta_all()
        out = {}
        if full:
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
        out.update(STANDARD_FIELD_MAP)
        for meta in self.custom_field_meta().values():
            if meta.get("colnum") is None:
                continue
            out[int(meta["colnum"])] = int(meta["rec_index"])
        out.update(TAIL_FIELD_MAP)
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

        # 自定义列 {colnum: {book: value}}（含 series 的 extra 索引）
        custom_values = {}
        custom_extras = {}
        for meta in custom.values():
            if meta.get("colnum") is None:
                continue
            colnum = int(meta["colnum"])
            custom_values[colnum] = self._custom_col_values(colnum)
            custom_extras[colnum] = self._custom_col_extra(colnum)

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
            for meta in custom.values():
                if meta.get("colnum") is None:
                    continue
                colnum = int(meta["colnum"])
                row[fmap[colnum]] = custom_values[colnum].get(bid)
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

    def _custom_col_values(self, colnum):
        """{book: value}，按表 schema 自动分支；按 (mtime, write_seq) 缓存。"""
        cache = self._custom_cache_bucket()
        if colnum in cache:
            return cache[colnum][0]
        table = f"custom_column_{colnum}"
        link = f"books_custom_column_{colnum}_link"
        values, extras = {}, {}
        try:
            cols = [c[1] for c in self.sql(f"PRAGMA table_info({table})")]
        except sqlite3.OperationalError:
            cache[colnum] = ({}, {})
            return cache[colnum][0]
        if "book" in cols:
            # 直存型：custom_column_N(id, book, value)
            try:
                for book, val in self.sql(
                        f"SELECT book, value FROM {table}"):
                    values[book] = val
            except sqlite3.OperationalError:
                pass
        else:
            # 链接型：custom_column_N(id, value[, link]) + books_custom_column_N_link(book, value, extra)
            try:
                rows = self.sql(
                    f"SELECT l.book, t.value, l.extra FROM {link} l "
                    f"JOIN {table} t ON t.id = l.value")
                for book, val, extra in rows:
                    values[book] = val
                    if extra is not None:
                        extras[book] = extra
            except sqlite3.OperationalError:
                try:
                    for book, val in self.sql(
                            f"SELECT l.book, t.value FROM {link} l "
                            f"JOIN {table} t ON t.id = l.value"):
                        values[book] = val
                except sqlite3.OperationalError:
                    pass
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
