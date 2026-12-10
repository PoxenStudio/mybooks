# -*- coding: utf-8 -*-
"""prefs 门面：读以 metadata.db preferences 表为准，写要落到 server 能看到的地方。

mybooks `config_calibre()` 会写 `expire_old_trash_after`（7 天），而回收站过期
逻辑实际由 calibre-server 子进程执行。三种写路径（按优先级）：

1. server 未启动：直接写 metadata.db 的 `preferences` 表（calibre DBPrefs 的
   存储格式），之后 server 启动时自然读到；这是生产启动期的主路径。
2. server 已启动（本进程拉起）：走 bridge 插件的 `mybooks_set_prefs` 命令，
   在 server 进程内写 `db.backend.prefs`——DBPrefs.__setitem__ 同时更新内存缓存
   与 metadata.db，立即生效。
3. 兜底：sidecar 覆盖层 `<library>/.shim-prefs-overrides.json`（shim 读取时覆盖；
   server 看不到，仅在 1/2 都失败时保留读侧一致性）。
"""
import json
import os
import sqlite3

OVERRIDES = ".shim-prefs-overrides.json"


def _write_db_pref(library, key, value):
    """按 calibre DBPrefs 的序列化格式写 metadata.db preferences 表。"""
    path = os.path.join(library, "metadata.db")
    raw = json.dumps(value, indent=2, sort_keys=True)
    conn = sqlite3.connect(path, timeout=10)
    try:
        with conn:
            cur = conn.execute("UPDATE preferences SET val=? WHERE key=?",
                               (raw, key))
            if cur.rowcount == 0:
                conn.execute("INSERT INTO preferences (key, val) VALUES (?, ?)",
                             (key, raw))
    finally:
        conn.close()


class PrefsFacade(dict):
    """dict 子类：支持 in/[]/赋值；加载时 db preferences + sidecar 覆盖。"""

    def __init__(self, channel):
        super().__init__()
        self._ch = channel
        self.reload()

    def _sidecar_path(self):
        return os.path.join(self._ch.library, OVERRIDES)

    def reload(self):
        super().clear()
        db_values = self._ch.load_prefs()
        self.update(db_values)
        path = self._sidecar_path()
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    overrides = json.load(f)
            except Exception:
                overrides = {}
            # sidecar 只在 DB 缺该键时生效：DB 已是权威值时，旧的 sidecar
            # （Phase 2 兜底遗留）不能反过来压制 DB（否则 server 永远读到旧值）
            for key, value in overrides.items():
                if key not in db_values:
                    self[key] = value

    def _drop_sidecar_key(self, key):
        path = self._sidecar_path()
        if not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                overrides = json.load(f)
        except Exception:
            return
        if key not in overrides:
            return
        overrides.pop(key, None)
        try:
            if overrides:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(overrides, f, ensure_ascii=False)
            else:
                os.remove(path)
        except OSError:
            pass

    def _write_sidecar(self, key, value):
        overrides = {}
        path = self._sidecar_path()
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    overrides = json.load(f)
            except Exception:
                overrides = {}
        overrides[key] = value
        with open(path, "w", encoding="utf-8") as f:
            json.dump(overrides, f, ensure_ascii=False)

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        persisted = False
        if self._ch.is_server_running():
            try:
                self._ch.set_prefs({key: value})
                persisted = True
            except Exception:
                persisted = False
        if not persisted:
            try:
                _write_db_pref(self._ch.library, key, value)
                persisted = True
            except Exception:
                persisted = False
        if persisted:
            # 成功落到 DB（或 server 进程内 DBPrefs）后清掉旧的 sidecar 兜底值
            self._drop_sidecar_key(key)
        else:
            self._write_sidecar(key, value)

    def set(self, key, value):
        self[key] = value

    def get(self, key, default=None):
        return dict.get(self, key, default)
