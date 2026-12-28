import { reactive, markRaw } from "vue";
import { formatEta } from "~/utils/formatDuration";

const PAGE_SIZE = 12;
const MAX_TOTAL_NODES = 400;
const MAX_EXPAND_CONCURRENCY = 3;
const REQUEST_TIMEOUT = 10000;
const POLL_ACTIVE_MS = 5000;
const POLL_ERROR_MS = 15000;
const DIMENSION_KEYS = ["author", "publisher", "category", "tag", "series", "translator", "keyword"];

function parseBookIdKey(key) {
    const match = /^book:(\d+)@/.exec(String(key || ""));
    return match ? Number(match[1]) : null;
}

function formatProgress(progress) {
    const n = Number(progress);
    if (!Number.isFinite(n)) return "0.0";
    return n.toFixed(1);
}

function totalNodeCount(columns) {
    let count = 0;
    for (const col of columns || []) count += (col.nodes || []).length;
    return count;
}

function normalizeKeywordStatus(raw) {
    if (!raw) return null;
    const eta = raw.eta_seconds;
    return {
        available: !!raw.available,
        enabled: raw.enabled,
        state: raw.state || "disabled",
        progress: typeof raw.progress === "number" ? raw.progress : 0,
        indexed: raw.indexed,
        total: raw.total,
        eta_seconds: eta === undefined || eta === null ? null : eta,
    };
}

export function useBookExplore({ book, t, backend, onCamera, onAnnounce }) {
    const state = reactive({
        columns: [],
        currentLevel: 0,
        loadingKeys: [],
        indexStatus: null,
        error: null,
        infoTarget: null,
        infoBook: null,
        infoLoading: false,
        infoError: false,
        infoErrorMessage: "",
        infoErrorRetryable: true,
        disposed: false,
    });

    const dimensionsCache = new Map();
    const booksCache = new Map();
    const infoCache = new Map();
    const inflight = new Map();
    const expandQueue = [];
    let expandActive = 0;
    let navToken = 0;
    let pollTimer = 0;
    let pollBusy = false;
    let visibilityBound = false;
    let infoToken = 0;

    const translate = (key, params) => {
        const value = t(key, params);
        return typeof value === "string" ? value : key;
    };

    function log(...args) {
        console.debug("[book_explore]", ...args);
    }

    function isBookInvalid(err) {
        return !!(err && err.code === "params.book.invalid");
    }

    function messageForError(err) {
        if (isBookInvalid(err)) return translate("book.explore.bookDeleted");
        if (err && err.code === "explore.keyword_unavailable") return translate("book.explore.loadFailed");
        if (err && err.timeout) return translate("book.explore.loadFailed");
        return translate("book.explore.loadFailed");
    }

    function retryableForError(err) {
        return !isBookInvalid(err);
    }

    function scheduleExpand(task) {
        return new Promise((resolve, reject) => {
            const run = async () => {
                if (state.disposed) {
                    reject(new Error("disposed"));
                    return;
                }
                expandActive++;
                try {
                    resolve(await task());
                } catch (err) {
                    reject(err);
                } finally {
                    expandActive--;
                    drainExpandQueue();
                }
            };
            if (expandActive < MAX_EXPAND_CONCURRENCY) run();
            else expandQueue.push({ run, reject });
        });
    }

    function drainExpandQueue() {
        while (!state.disposed && expandActive < MAX_EXPAND_CONCURRENCY && expandQueue.length) {
            const item = expandQueue.shift();
            item.run();
        }
    }

    function cancelExpandQueue() {
        while (expandQueue.length) {
            const item = expandQueue.shift();
            item.reject(new Error("disposed"));
        }
    }

    function setNodeError(key, message, retryable = true) {
        let changed = false;
        const columns = state.columns.map((col) => {
            const index = (col.nodes || []).findIndex((node) => node.key === key);
            if (index < 0) return col;
            changed = true;
            const nodes = [...col.nodes];
            nodes[index] = markRaw({
                ...nodes[index],
                error: !!message,
                errorMessage: message || "",
                errorRetryable: retryable,
            });
            return { ...col, nodes };
        });
        if (changed) state.columns = columns;
    }

    async function requestJson(url) {
        const controller = new AbortController();
        let timer = 0;
        const timeout = new Promise((_, reject) => {
            timer = setTimeout(() => {
                controller.abort();
                const err = new Error("request timeout");
                err.timeout = true;
                reject(err);
            }, REQUEST_TIMEOUT);
        });
        try {
            const res = await Promise.race([backend(url, { signal: controller.signal }), timeout]);
            if (!res) throw new Error("empty response");
            if (res.err && res.err !== "ok") {
                const err = new Error(res.msg || res.err);
                err.code = res.err;
                err.payload = res;
                throw err;
            }
            return res;
        } finally {
            clearTimeout(timer);
        }
    }

    function dimensionLabel(key, fallback) {
        const translated = translate(`book.explore.dimension.${key}`);
        if (translated === `book.explore.dimension.${key}`) return fallback || key;
        return translated;
    }

    function authorText(item) {
        if (!item) return "";
        if (item.author) return item.author;
        if (Array.isArray(item.authors)) return item.authors.join(", ");
        return "";
    }

    function coverUrlFor(item) {
        if (item.thumb) return item.thumb;
        if (item.img) return item.img;
        return `/get/thumb_240_320/${item.id}.jpg?size=240x320`;
    }

    function bookSummary(source) {
        const files = Array.isArray(source.files) ? source.files : [];
        return {
            publisher: source.publisher || "",
            category: source.category || "",
            rating: source.rating,
            series: source.series || "",
            series_index: source.series_index,
            tags: Array.isArray(source.tags) ? source.tags : [],
            translators: Array.isArray(source.translators) ? source.translators : [],
            isbn: source.isbn || "",
            pubdate: source.pubdate || "",
            formats: Array.isArray(source.formats)
                ? source.formats
                : files.map((f) => f && f.format).filter(Boolean),
        };
    }

    function buildBookNode(source, level) {
        const actions = [
            { key: "info", label: translate("book.explore.action.info") },
            { key: "open", label: translate("book.explore.action.open") },
        ];
        return markRaw({
            key: `book:${source.id}@${level}`,
            type: "book",
            bookId: source.id,
            title: source.title || "",
            author: authorText(source),
            coverThumb: coverUrlFor(source),
            summary: bookSummary(source),
            actions,
            clickable: true,
        });
    }

    function buildDimensionNode(dim, level) {
        return markRaw({
            key: `dim:${dim.key}:${dim.value}@${level}`,
            type: "dimension",
            dimension: dim.key,
            value: dim.value,
            label: dimensionLabel(dim.key, dim.label),
            total: null,
            clickable: true,
        });
    }

    function keywordHint(status) {
        const stateName = status.state || "disabled";
        const progress = formatProgress(status.progress);
        if (stateName === "building" || stateName === "retrying") {
            const hasCounts = status.total !== undefined && status.total !== null && Number(status.total) > 0;
            const baseKey = hasCounts
                ? `book.explore.keywordPlaceholder.${stateName}.hint`
                : `book.explore.keywordPlaceholder.${stateName}.progressOnly`;
            const base = translate(baseKey, {
                indexed: status.indexed ?? 0,
                total: status.total ?? 0,
                progress,
            });
            const hasEta = status.eta_seconds !== null && status.eta_seconds !== undefined;
            const etaText = hasEta
                ? translate("book.explore.keywordPlaceholder.eta", {
                      eta: formatEta(status.eta_seconds, translate),
                  })
                : translate("book.explore.keywordPlaceholder.estimating");
            return `${base} · ${etaText}`;
        }
        return translate(`book.explore.keywordPlaceholder.${stateName}.hint`);
    }

    function buildPlaceholderNode(status, level) {
        const stateName = (status && status.state) || "disabled";
        const title = translate(`book.explore.keywordPlaceholder.${stateName}.title`);
        const hint = status ? keywordHint(status) : translate("book.explore.keywordPlaceholder.disabled.hint");
        return markRaw({
            key: `placeholder:keyword@${level}`,
            type: "placeholder",
            status: stateName,
            label: title,
            hint,
            progress: status ? status.progress : 0,
            etaSeconds: status && status.eta_seconds !== undefined ? status.eta_seconds : null,
            clickable: false,
        });
    }

    function buildMoreNode(dimNode, meta, level) {
        return markRaw({
            key: `more:${dimNode.key}@${level}`,
            type: "more",
            label: translate("book.explore.loadMore"),
            bookId: meta.bookId,
            dimension: dimNode.dimension,
            value: dimNode.value,
            nextStart: meta.nextStart,
            pageSize: meta.pageSize,
            total: meta.total,
            clickable: true,
        });
    }

    function buildDimensionNodes(dimensions, keywordStatus, level) {
        const list = [];
        const dims = Array.isArray(dimensions) ? dimensions : [];
        const ordered = [...dims].sort((a, b) => {
            const ia = DIMENSION_KEYS.indexOf(a.key);
            const ib = DIMENSION_KEYS.indexOf(b.key);
            return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
        });
        for (const dim of ordered) {
            if (!dim || !dim.value) continue;
            list.push(buildDimensionNode(dim, level));
        }
        if (keywordStatus && !keywordStatus.available) {
            list.push(buildPlaceholderNode(keywordStatus, level));
        }
        return list;
    }

    function updateIndexStatus(raw, { preserveCounts = true } = {}) {
        const next = normalizeKeywordStatus(raw);
        if (!next) return;
        const prev = state.indexStatus;
        if (preserveCounts && next.indexed === undefined && prev && prev.indexed !== undefined) {
            next.indexed = prev.indexed;
            next.total = prev.total;
        }
        state.indexStatus = next;
    }

    function findNode(key) {
        for (const col of state.columns) {
            const node = (col.nodes || []).find((n) => n.key === key);
            if (node) return { node, level: col.level, column: col };
        }
        return null;
    }

    function hasPlaceholder() {
        return state.columns.some((col) => (col.nodes || []).some((n) => n.type === "placeholder"));
    }

    function stopPolling() {
        if (pollTimer) {
            clearTimeout(pollTimer);
            pollTimer = 0;
        }
    }

    function schedulePoll(delay) {
        if (state.disposed || pollTimer) return;
        pollTimer = setTimeout(() => {
            pollTimer = 0;
            pollTick();
        }, delay);
    }

    function ensurePolling() {
        if (state.disposed) return;
        if (!hasPlaceholder()) {
            stopPolling();
            return;
        }
        const stateName = (state.indexStatus && state.indexStatus.state) || "disabled";
        if (stateName === "disabled") {
            stopPolling();
            return;
        }
        schedulePoll(stateName === "error" ? POLL_ERROR_MS : POLL_ACTIVE_MS);
    }

    function updatePlaceholderNodes() {
        const status = state.indexStatus;
        if (!status) return;
        const columns = state.columns.map((col) => {
            if (!(col.nodes || []).some((n) => n.type === "placeholder")) return col;
            const nodes = col.nodes.map((node) =>
                node.type === "placeholder" ? buildPlaceholderNode(status, col.level) : node
            );
            return { ...col, nodes };
        });
        state.columns = columns;
    }

    async function recoverKeywordColumns() {
        const targets = state.columns.filter((col) =>
            (col.nodes || []).some((node) => node.type === "placeholder")
        );
        if (!targets.length) return;
        const token = navToken;
        const results = await Promise.all(
            targets.map(async (col) => {
                const bookId = parseBookIdKey(col.parentKey);
                if (!bookId) return null;
                try {
                    const data = await fetchDimensions(bookId, { force: true });
                    return { level: col.level, parentKey: col.parentKey, data };
                } catch (err) {
                    console.warn("[book_explore] keyword recover failed", bookId, err);
                    return null;
                }
            })
        );
        if (token !== navToken || state.disposed) return;
        let recovered = false;
        const columns = state.columns.map((col) => {
            const hit = results.find(
                (item) => item && item.level === col.level && item.parentKey === col.parentKey
            );
            if (!hit || !hit.data) return col;
            recovered = true;
            const keywordStatus = normalizeKeywordStatus(hit.data.keyword_status);
            if (keywordStatus && (keywordStatus.available || keywordStatus.state === "ready")) {
                updateIndexStatus(keywordStatus);
            }
            return {
                ...col,
                nodes: buildDimensionNodes(hit.data.dimensions, keywordStatus, col.level),
            };
        });
        if (recovered) {
            state.columns = columns;
            log("keyword columns recovered", { columns: columns.length });
        }
    }

    async function pollTick() {
        if (state.disposed || pollBusy) return;
        if (typeof document !== "undefined" && document.hidden) return;
        pollBusy = true;
        try {
            const res = await requestJson("/book-explore/index/status");
            if (state.disposed) return;
            updateIndexStatus({ ...res, indexed: undefined, total: undefined });
            if (state.indexStatus && state.indexStatus.available) {
                await recoverKeywordColumns();
            } else {
                updatePlaceholderNodes();
            }
        } catch (err) {
            console.warn("[book_explore] index status poll failed", err);
        } finally {
            pollBusy = false;
            if (!state.disposed && hasPlaceholder()) {
                const stateName = (state.indexStatus && state.indexStatus.state) || "disabled";
                if (stateName !== "disabled") {
                    schedulePoll(stateName === "error" ? POLL_ERROR_MS : POLL_ACTIVE_MS);
                } else {
                    stopPolling();
                }
            } else if (!state.disposed) {
                stopPolling();
            }
        }
    }

    function handleVisibility() {
        if (state.disposed) return;
        if (document.hidden) {
            stopPolling();
            return;
        }
        if (!hasPlaceholder()) return;
        const stateName = (state.indexStatus && state.indexStatus.state) || "disabled";
        if (stateName === "disabled") return;
        stopPolling();
        pollTick();
    }

    function bindVisibility() {
        if (visibilityBound || typeof document === "undefined") return;
        document.addEventListener("visibilitychange", handleVisibility);
        visibilityBound = true;
    }

    function unbindVisibility() {
        if (!visibilityBound || typeof document === "undefined") return;
        document.removeEventListener("visibilitychange", handleVisibility);
        visibilityBound = false;
    }

    async function fetchDimensions(bookId, { force = false } = {}) {
        const cacheable = !force && !(state.indexStatus && state.indexStatus.available);
        if (cacheable && dimensionsCache.has(bookId)) {
            return dimensionsCache.get(bookId);
        }
        const key = `dimensions:${bookId}`;
        if (inflight.has(key)) return inflight.get(key);
        const promise = (async () => {
            const res = await scheduleExpand(() => requestJson(`/book/${bookId}/explore/dimensions`));
            const keywordStatus = normalizeKeywordStatus(res.keyword_status);
            const data = {
                book: res.book,
                dimensions: res.dimensions || [],
                keyword_status: keywordStatus,
            };
            dimensionsCache.set(bookId, data);
            return data;
        })();
        inflight.set(key, promise);
        try {
            return await promise;
        } finally {
            inflight.delete(key);
        }
    }

    async function fetchBooks(bookId, dimension, value, start, size) {
        const key = `books:${bookId}|${dimension}|${value}|${start}|${size}`;
        if (booksCache.has(key)) return booksCache.get(key);
        if (inflight.has(key)) return inflight.get(key);
        const query = new URLSearchParams({
            dimension,
            value,
            start: String(start),
            size: String(size),
        });
        const promise = (async () => {
            const res = await scheduleExpand(() => requestJson(`/book/${bookId}/explore/books?${query.toString()}`));
            const data = {
                books: res.books || [],
                total: res.total || 0,
                has_more: !!res.has_more,
                start: res.start ?? start,
                size: res.size ?? size,
            };
            booksCache.set(key, data);
            return data;
        })();
        inflight.set(key, promise);
        try {
            return await promise;
        } finally {
            inflight.delete(key);
        }
    }

    function setLoading(key, loading) {
        const set = new Set(state.loadingKeys);
        if (loading) set.add(key);
        else set.delete(key);
        state.loadingKeys = [...set];
    }

    function clearLoading() {
        if (state.loadingKeys.length) state.loadingKeys = [];
    }

    function truncateTo(level) {
        state.columns = state.columns.slice(0, level + 1);
        state.currentLevel = level;
        clearLoading();
        state.error = null;
    }

    async function expandBookNode(node, level) {
        const parentKey = node.key;
        const targetLevel = level + 1;
        const token = ++navToken;
        setLoading(parentKey, true);
        state.error = null;
        setNodeError(parentKey, null);
        try {
            log("expand book", { bookId: node.bookId, level: targetLevel });
            const data = await fetchDimensions(node.bookId);
            if (token !== navToken || state.disposed) return;
            const keywordStatus = normalizeKeywordStatus(data.keyword_status);
            const nodes = buildDimensionNodes(data.dimensions, keywordStatus, targetLevel);
            const base = state.columns.slice(0, targetLevel);
            if (totalNodeCount(base) + nodes.length > MAX_TOTAL_NODES) {
                console.warn("[book_explore] node limit exceeded", { level: targetLevel, limit: MAX_TOTAL_NODES });
                const message = translate("book.explore.tooManyNodes");
                state.error = {
                    nodeKey: parentKey,
                    message,
                    retry: false,
                };
                setNodeError(parentKey, message, false);
                return;
            }
            state.columns = [...base, { level: targetLevel, parentKey, nodes }];
            state.currentLevel = targetLevel;
            if (keywordStatus) updateIndexStatus(keywordStatus);
            ensurePolling();
            onAnnounce?.(translate("book.explore.levelAria", { level: targetLevel, count: nodes.length }));
            onCamera?.({ mode: "fit", level: targetLevel });
        } catch (err) {
            if (token !== navToken || state.disposed) return;
            console.warn("[book_explore] expand book failed", err);
            const message = messageForError(err);
            const retry = retryableForError(err);
            state.error = { nodeKey: parentKey, message, retry };
            setNodeError(parentKey, message, retry);
        } finally {
            setLoading(parentKey, false);
        }
    }

    async function expandDimensionNode(node, level, column) {
        const parentKey = node.key;
        const targetLevel = level + 1;
        const bookId = parseBookIdKey(column && column.parentKey);
        if (!bookId) return;
        const token = ++navToken;
        setLoading(parentKey, true);
        state.error = null;
        setNodeError(parentKey, null);
        try {
            log("expand dimension", { bookId, dimension: node.dimension, level: targetLevel });
            const data = await fetchBooks(bookId, node.dimension, node.value, 0, PAGE_SIZE);
            if (token !== navToken || state.disposed) return;
            const nodes = data.books.map((item) => buildBookNode(item, targetLevel));
            if (data.has_more) {
                nodes.push(
                    buildMoreNode(
                        node,
                        {
                            bookId,
                            nextStart: data.start + data.size,
                            pageSize: data.size,
                            total: data.total,
                        },
                        targetLevel
                    )
                );
            }
            const base = state.columns.slice(0, targetLevel);
            if (totalNodeCount(base) + nodes.length > MAX_TOTAL_NODES) {
                console.warn("[book_explore] node limit exceeded", { level: targetLevel, limit: MAX_TOTAL_NODES });
                const message = translate("book.explore.tooManyNodes");
                state.error = {
                    nodeKey: parentKey,
                    message,
                    retry: false,
                };
                setNodeError(parentKey, message, false);
                return;
            }
            state.columns = [...base, { level: targetLevel, parentKey, nodes }];
            state.currentLevel = targetLevel;
            onAnnounce?.(translate("book.explore.levelAria", { level: targetLevel, count: data.books.length }));
            onCamera?.({ mode: "fit", level: targetLevel });
        } catch (err) {
            if (token !== navToken || state.disposed) return;
            console.warn("[book_explore] expand dimension failed", err);
            const message = messageForError(err);
            const retry = retryableForError(err);
            state.error = { nodeKey: parentKey, message, retry };
            setNodeError(parentKey, message, retry);
        } finally {
            setLoading(parentKey, false);
        }
    }

    async function loadMoreNode(node, level) {
        const column = state.columns.find((col) => col.level === level);
        if (!column) return;
        const token = ++navToken;
        const loadingKey = node.key;
        setLoading(loadingKey, true);
        state.error = null;
        setNodeError(loadingKey, null);
        try {
            log("load more", { level, start: node.nextStart });
            const data = await fetchBooks(
                node.bookId,
                node.dimension,
                node.value,
                node.nextStart,
                node.pageSize
            );
            if (token !== navToken || state.disposed) return;
            const columns = state.columns.map((col) => {
                if (col.level !== level) return col;
                const nodes = (col.nodes || []).filter((n) => n.key !== node.key);
                for (const item of data.books) {
                    nodes.push(buildBookNode(item, level));
                }
                const dimNode = {
                    key: col.parentKey,
                    dimension: node.dimension,
                    value: node.value,
                };
                if (data.has_more) {
                    nodes.push(
                        buildMoreNode(
                            dimNode,
                            {
                                bookId: node.bookId,
                                nextStart: data.start + data.size,
                                pageSize: data.size,
                                total: data.total,
                            },
                            level
                        )
                    );
                }
                return { ...col, nodes };
            });
            if (totalNodeCount(columns) > MAX_TOTAL_NODES) {
                console.warn("[book_explore] node limit exceeded", { level, limit: MAX_TOTAL_NODES });
                const message = translate("book.explore.tooManyNodes");
                state.error = {
                    nodeKey: loadingKey,
                    message,
                    retry: false,
                };
                setNodeError(loadingKey, message, false);
                return;
            }
            state.columns = columns;
        } catch (err) {
            if (token !== navToken || state.disposed) return;
            console.warn("[book_explore] load more failed", err);
            const message = messageForError(err);
            const retry = retryableForError(err);
            state.error = { nodeKey: loadingKey, message, retry };
            setNodeError(loadingKey, message, retry);
        } finally {
            setLoading(loadingKey, false);
        }
    }

    async function handleNodeClick(nodeKey) {
        if (state.loadingKeys.includes(nodeKey)) return;
        const found = findNode(nodeKey);
        if (!found) return;
        const { node, level, column } = found;
        if (node.error && node.errorRetryable === false) return;
        if (level === state.currentLevel - 1) {
            const nextCol = state.columns.find((col) => col.level === state.currentLevel);
            if (nextCol && nextCol.parentKey === nodeKey) return;
        }
        if (level < state.currentLevel) {
            truncateTo(level);
            navToken++;
            if (state.columns.some((col) => col.level > level)) return;
        }
        if (node.type === "book") {
            await expandBookNode(node, level);
        } else if (node.type === "dimension") {
            await expandDimensionNode(node, level, column);
        } else if (node.type === "more") {
            await loadMoreNode(node, level);
        }
    }

    function retry() {
        const err = state.error;
        if (!err || !err.nodeKey || err.retry === false) return;
        const found = findNode(err.nodeKey);
        state.error = null;
        if (found) {
            handleNodeClick(found.node.key);
        }
    }

    function back() {
        if (state.columns.length <= 1) return;
        navToken++;
        const level = state.currentLevel - 1;
        state.columns = state.columns.slice(0, level + 1);
        state.currentLevel = level;
        state.error = null;
        clearLoading();
        onAnnounce?.(translate("book.explore.backAria"));
        onCamera?.({ mode: "restore", level });
    }

    function jumpToLevel(level) {
        if (level === state.currentLevel) return;
        if (level < 0 || level > state.currentLevel) return;
        navToken++;
        state.columns = state.columns.slice(0, level + 1);
        state.currentLevel = level;
        state.error = null;
        clearLoading();
        onAnnounce?.(translate("book.explore.levelAria", { level, count: 0 }));
        onCamera?.({ mode: "restore", level });
    }

    function buildRootSummary(source) {
        return {
            publisher: source.publisher || "",
            category: source.category || "",
            rating: source.rating,
            series: source.series || "",
            series_index: source.series_index,
            tags: Array.isArray(source.tags) ? source.tags : [],
            translators: Array.isArray(source.translators) ? source.translators : [],
            isbn: source.isbn || "",
            pubdate: source.pubdate || "",
            languages: source.languages || "",
            comments: source.comments || "",
            formats: Array.isArray(source.files)
                ? source.files.map((f) => f && f.format).filter(Boolean)
                : Array.isArray(source.formats)
                  ? source.formats
                  : [],
            files: Array.isArray(source.files)
                ? source.files.map((f) => ({ format: f.format, size: f.size || 0 }))
                : [],
        };
    }

    async function init() {
        navToken++;
        const token = navToken;
        state.columns = [];
        state.error = null;
        state.currentLevel = 0;
        clearLoading();
        const rootNode = buildBookNode(
            {
                ...book,
                thumb: coverUrlFor(book),
            },
            0
        );
        rootNode.summary = buildRootSummary(book);
        state.columns = [{ level: 0, parentKey: null, nodes: [rootNode] }];
        bindVisibility();
        try {
            log("init explore", { bookId: book.id });
            const data = await fetchDimensions(book.id, { force: true });
            if (token !== navToken || state.disposed) return;
            const keywordStatus = normalizeKeywordStatus(data.keyword_status);
            const nodes = buildDimensionNodes(data.dimensions, keywordStatus, 1);
            state.columns = [
                { level: 0, parentKey: null, nodes: [rootNode] },
                { level: 1, parentKey: rootNode.key, nodes },
            ];
            state.currentLevel = 1;
            if (keywordStatus) updateIndexStatus(keywordStatus);
            ensurePolling();
            onAnnounce?.(translate("book.explore.levelAria", { level: 1, count: nodes.length }));
            onCamera?.({ mode: "fit", level: 1 });
        } catch (err) {
            if (token !== navToken || state.disposed) return;
            console.warn("[book_explore] init failed", err);
            const message = messageForError(err);
            const retry = retryableForError(err);
            if (retry) {
                state.error = {
                    nodeKey: rootNode.key,
                    message,
                    retryInit: true,
                };
            } else {
                state.error = {
                    nodeKey: rootNode.key,
                    message,
                    retryInit: false,
                    retry: false,
                };
            }
            setNodeError(rootNode.key, message, retry);
        }
    }

    function retryInitial() {
        if (state.error && state.error.retryInit) {
            state.error = null;
            init();
        }
    }

    async function openInfo(node, anchor) {
        if (!node || !node.bookId) return;
        const bookId = node.bookId;
        const token = ++infoToken;
        const base = node.summary || {};
        const summary = {
            ...base,
            title: node.title || base.title || "",
            author: node.author || base.author || "",
            thumb: node.coverThumb || base.thumb || "",
        };
        state.infoTarget = {
            nodeKey: node.key,
            bookId,
            x: anchor.x,
            y: anchor.y,
            summary,
        };
        state.infoLoading = true;
        state.infoError = false;
        state.infoErrorMessage = "";
        state.infoErrorRetryable = true;
        const cached = infoCache.get(bookId);
        state.infoBook = cached || null;
        try {
            const res = await requestJson(`/book/${bookId}/explore/info`);
            if (token !== infoToken) return;
            const info = res.book || null;
            if (info) infoCache.set(bookId, info);
            state.infoBook = info;
        } catch (err) {
            if (token !== infoToken) return;
            console.warn("[book_explore] load info failed", bookId, err);
            state.infoError = true;
            state.infoErrorMessage = messageForError(err);
            state.infoErrorRetryable = retryableForError(err);
        } finally {
            if (token === infoToken) state.infoLoading = false;
        }
    }

    function retryInfo() {
        if (!state.infoTarget || state.infoErrorRetryable === false) return;
        const target = state.infoTarget;
        const node = {
            bookId: target.bookId,
            key: target.nodeKey,
            title: target.summary && target.summary.title,
            author: target.summary && target.summary.author,
            coverThumb: target.summary && target.summary.thumb,
            summary: target.summary,
        };
        openInfo(node, { x: target.x, y: target.y });
    }

    function closeInfo() {
        infoToken++;
        state.infoTarget = null;
        state.infoBook = null;
        state.infoLoading = false;
        state.infoError = false;
        state.infoErrorMessage = "";
        state.infoErrorRetryable = true;
    }

    function dispose() {
        state.disposed = true;
        navToken++;
        infoToken++;
        stopPolling();
        unbindVisibility();
        cancelExpandQueue();
    }

    return {
        state,
        init,
        retryInitial,
        retry,
        handleNodeClick,
        back,
        jumpToLevel,
        openInfo,
        retryInfo,
        closeInfo,
        dispose,
        parseBookIdKey,
        getNode: (key) => {
            const found = findNode(key);
            return found ? found.node : null;
        },
    };
}

export default useBookExplore;
