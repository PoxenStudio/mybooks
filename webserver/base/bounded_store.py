#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""进程内有界过期存储：验证码挑战、外部票据消费、sec_pass；多实例前需共享存储。"""

import logging
import threading
import time


class StoreFullError(Exception):
    pass


class BoundedTTLStore:
    def __init__(self, max_size=5000, ttl_seconds=180, clock=None):
        self.max_size = max(1, int(max_size))
        self.ttl_seconds = ttl_seconds
        self.clock = clock or time.time
        self._items = {}
        self._order = {}
        self._seq = 0
        self._lock = threading.Lock()

    def _purge_expired(self, now):
        expired = [key for key, item in self._items.items() if item["expires_at"] <= now]
        for key in expired:
            self._items.pop(key, None)
            self._order.pop(key, None)

    def _evict_oldest(self):
        if not self._order:
            return
        oldest = min(self._order, key=lambda key: self._order[key])
        self._items.pop(oldest, None)
        self._order.pop(oldest, None)

    def set(self, key, value, ttl=None):
        now = self.clock()
        expires_at = now + (self.ttl_seconds if ttl is None else ttl)
        with self._lock:
            self._purge_expired(now)
            if key not in self._items and len(self._items) >= self.max_size:
                self._evict_oldest()
                logging.warning("BoundedTTLStore at capacity, evicted oldest entry size=%d", self.max_size)
            self._seq += 1
            self._items[key] = {"value": value, "expires_at": expires_at}
            self._order[key] = self._seq

    def get(self, key):
        now = self.clock()
        with self._lock:
            item = self._items.get(key)
            if not item:
                return None
            if item["expires_at"] <= now:
                self._items.pop(key, None)
                self._order.pop(key, None)
                return None
            return item["value"]

    def pop(self, key):
        now = self.clock()
        with self._lock:
            item = self._items.pop(key, None)
            self._order.pop(key, None)
            if not item or item["expires_at"] <= now:
                return None
            return item["value"]

    def consume(self, key, ttl=None, raise_on_full=True):
        """一次性消费：首次写入返回 True，已存在返回 False；满容量抛 StoreFullError。"""
        now = self.clock()
        with self._lock:
            self._purge_expired(now)
            item = self._items.get(key)
            if item is not None:
                return False
            if len(self._items) >= self.max_size:
                logging.warning("BoundedTTLStore consume full size=%d", self.max_size)
                if raise_on_full:
                    raise StoreFullError("store full")
                self._evict_oldest()
            self._seq += 1
            self._items[key] = {
                "value": True,
                "expires_at": now + (self.ttl_seconds if ttl is None else ttl),
            }
            self._order[key] = self._seq
            return True

    def remove(self, key):
        with self._lock:
            self._items.pop(key, None)
            self._order.pop(key, None)

    def clear(self):
        with self._lock:
            self._items.clear()
            self._order.clear()

    def __len__(self):
        return len(self._items)
