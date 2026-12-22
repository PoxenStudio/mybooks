#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging
import math

MAX_SEARCH_NODES = 200000


class _SearchBudgetExceeded(Exception):
    pass


def _ffd(sorted_items, capacity):
    bins = []
    for pos, (_, size) in enumerate(sorted_items):
        for b in bins:
            if b[1] + size <= capacity:
                b[0].append(pos)
                b[1] += size
                break
        else:
            bins.append([[pos], size])
    return [b[0] for b in bins]


def _lower_bound(sorted_items, capacity):
    total = sum(size for _, size in sorted_items)
    over_half = sum(1 for _, size in sorted_items if size * 2 > capacity)
    return max(math.ceil(total / capacity), over_half)


def _search_min_bins(sorted_items, capacity, upper_bins, lower):
    n = len(sorted_items)
    sizes = [size for _, size in sorted_items]
    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + sizes[i]
    best = [list(b) for b in upper_bins]
    nodes = [0]

    def dfs(i, bins, rems, used):
        nonlocal best
        if len(best) == lower:
            return
        nodes[0] += 1
        if nodes[0] > MAX_SEARCH_NODES:
            raise _SearchBudgetExceeded()
        if i == n:
            if used < len(best):
                best = [list(b) for b in bins]
            return
        if used >= len(best):
            return
        remaining = suffix[i]
        extra_needed = max(0, math.ceil((remaining - sum(rems)) / capacity))
        if used + extra_needed >= len(best):
            return
        size = sizes[i]
        seen = set()
        for b in range(used):
            rem = rems[b]
            if rem < size or rem in seen:
                continue
            seen.add(rem)
            bins[b].append(i)
            rems[b] -= size
            dfs(i + 1, bins, rems, used)
            rems[b] += size
            bins[b].pop()
            if len(best) == lower:
                return
        if used + 1 < len(best):
            bins.append([i])
            rems.append(capacity - size)
            dfs(i + 1, bins, rems, used + 1)
            rems.pop()
            bins.pop()

    try:
        dfs(0, [], [], 0)
        return best, True
    except _SearchBudgetExceeded:
        logging.warning(
            "[MAIL_BATCH] bin packing search budget exceeded, fallback to first-fit decreasing"
        )
        return best, len(best) <= lower


def pack_minimal_groups(items, capacity):
    """items: [(key, size_bytes)]，capacity: 单封邮件可携带的最大字节数。

    返回 (groups, optimal)，groups 内元素为原 key 列表。
    """
    if not items:
        return [], True
    if capacity <= 0:
        raise ValueError("capacity must be positive")
    for key, size in items:
        if size > capacity:
            raise ValueError("item %r exceeds capacity" % (key,))
    if sum(size for _, size in items) <= capacity:
        return [[key for key, _ in items]], True

    indexed = sorted(enumerate(items), key=lambda pair: (-pair[1][1], pair[0]))
    sorted_items = [pair[1] for pair in indexed]
    lower = _lower_bound(sorted_items, capacity)
    upper = _ffd(sorted_items, capacity)
    if len(upper) <= lower:
        best, optimal = upper, True
    else:
        best, optimal = _search_min_bins(sorted_items, capacity, upper, lower)

    groups = []
    for positions in best:
        original_positions = sorted(indexed[pos][0] for pos in positions)
        groups.append((original_positions[0], [items[p][0] for p in original_positions]))
    groups.sort(key=lambda entry: entry[0])
    return [group for _, group in groups], optimal
