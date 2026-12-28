import { CARD_W, CARD_H, DIM_W, DIM_H, PLACEHOLDER_H, MORE_H } from "./exploreLayout";

export const COVER_W = CARD_W;
export const COVER_H = 180;

export const EXPLORE_ICONS = {
    info: "M11,9H13V7H11M12,20C7.59,20 4,16.41 4,12C4,7.59 7.59,4 12,4C16.41,4 20,7.59 20,12C20,16.41 16.41,20 12,20M12,2A10,10 0 0,0 2,12A10,10 0 0,0 12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2M11,17H13V11H11V17Z",
    open: "M14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3m-2 16H5V5h7V3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7h-2v7Z",
    author: "M12 4a4 4 0 0 1 4 4 4 4 0 0 1-4 4 4 4 0 0 1-4-4 4 4 0 0 1 4-4m0 10c4.42 0 8 1.79 8 4v2H4v-2c0-2.21 3.58-4 8-4Z",
    publisher: "M4 6V4h16v2H4m0 4V8h16v2H4m0 4v-2h10v2H4m0 4v-2h10v2H4Z",
    category: "M20 18H4V8h16m0-2h-8l-2-2H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2Z",
    tag: "M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82M6.5 7A1.5 1.5 0 0 0 8 5.5 1.5 1.5 0 0 0 6.5 4 1.5 1.5 0 0 0 5 5.5 1.5 1.5 0 0 0 6.5 7Z",
    series: "M4 4h2v16H4V4m4 0h2v16H8V4m4 1h2v15h-2V5m4.2-.7l1.9.6L14 20l-1.9-.6 4.1-15Z",
    translator: "M12.87 15.07l-2.54-2.51.03-.03A17.52 17.52 0 0 0 14.07 6H17V4h-7V2H8v2H1v2h11.17C11.5 7.92 10.44 9.75 9 11.35 8.07 10.32 7.3 9.19 6.69 8h-2c.73 1.63 1.73 3.17 2.98 4.56l-5.09 5.02L4 19l5-5 3.11 3.11.76-2.04M18.5 10h-2L12 22h2l1.12-3h4.75L21 22h2l-4.5-12m-2.62 7l1.62-4.33L19.12 17h-3.24Z",
    keyword: "M9.5 3A6.5 6.5 0 0 1 16 9.5c0 1.61-.59 3.09-1.56 4.23l.27.27h.79l5 5-1.5 1.5-5-5v-.79l-.27-.27A6.52 6.52 0 0 1 9.5 16 6.5 6.5 0 0 1 3 9.5 6.5 6.5 0 0 1 9.5 3m0 2A4.5 4.5 0 0 0 5 9.5 4.5 4.5 0 0 0 9.5 14 4.5 4.5 0 0 0 14 9.5 4.5 4.5 0 0 0 9.5 5Z",
    lock: "M12 17a2 2 0 0 0 2-2 2 2 0 0 0-2-2 2 2 0 0 0-2 2 2 2 0 0 0 2 2m6-9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2h1V6a5 5 0 0 1 5-5 5 5 0 0 1 5 5v2h1m-6-5a3 3 0 0 0-3 3v2h6V6a3 3 0 0 0-3-3Z",
    bookCover: "M18 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2m0 18H6V4h2v8l2.5-1.5L13 12V4h5Z",
};

function parsePx(value, fallback) {
    const n = parseFloat(value);
    return Number.isFinite(n) ? n : fallback;
}

export function parseColor(value) {
    if (!value) return null;
    const str = String(value).trim();
    if (str.startsWith("#")) {
        const hex = str.slice(1);
        if (hex.length === 3) {
            return {
                r: parseInt(hex[0] + hex[0], 16),
                g: parseInt(hex[1] + hex[1], 16),
                b: parseInt(hex[2] + hex[2], 16),
                a: 1,
            };
        }
        if (hex.length === 6 || hex.length === 8) {
            return {
                r: parseInt(hex.slice(0, 2), 16),
                g: parseInt(hex.slice(2, 4), 16),
                b: parseInt(hex.slice(4, 6), 16),
                a: hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1,
            };
        }
        return null;
    }
    const match = str.match(/rgba?\(([^)]+)\)/i);
    if (!match) return null;
    const parts = match[1].split(/[\s,/]+/).filter(Boolean).map(parseFloat);
    if (parts.length < 3 || parts.some((n) => !Number.isFinite(n))) return null;
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
}

export function mixColor(a, b, ratioA) {
    const ca = parseColor(a);
    const cb = parseColor(b);
    if (!ca || !cb) return b || a || "#808080";
    const r = Math.round(ca.r * ratioA + cb.r * (1 - ratioA));
    const g = Math.round(ca.g * ratioA + cb.g * (1 - ratioA));
    const bl = Math.round(ca.b * ratioA + cb.b * (1 - ratioA));
    const alpha = ca.a * ratioA + cb.a * (1 - ratioA);
    return `rgba(${r}, ${g}, ${bl}, ${Number(alpha.toFixed(3))})`;
}

export function withAlpha(color, alpha) {
    const c = parseColor(color);
    if (!c) return color;
    return `rgba(${c.r}, ${c.g}, ${c.b}, ${alpha})`;
}

export function readExplorePalette(theme) {
    const dark = theme === "dark";
    const probe = document.createElement("div");
    probe.className = dark ? "v-theme--dark" : "v-theme--light";
    probe.style.cssText =
        "position:fixed;left:-10000px;top:0;width:1px;height:1px;opacity:0;pointer-events:none;";
    document.body.appendChild(probe);
    const cs = getComputedStyle(probe);
    const read = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
    const bgPage = read("--at-bg-page", dark ? "#191919" : "#ffffff");
    const surface = read("--at-bg-surface", dark ? "#202020" : "#ffffff");
    const elevated = read("--at-bg-elevated", surface);
    const subtle = read("--at-bg-subtle", dark ? "#202020" : "#f6f5f4");
    const border = read("--at-border", dark ? "rgba(255,255,255,0.11)" : "#e5e3df");
    const borderStrong = read("--at-border-strong", dark ? "rgba(255,255,255,0.2)" : "#c8c4be");
    const textPrimary = read("--at-text-primary", dark ? "#ededed" : "#1a1a1a");
    const textSecondary = read("--at-text-secondary", dark ? "#b5b2ab" : "#5d5b54");
    const textMuted = read("--at-text-muted", dark ? "#8a8780" : "#a4a097");
    const primary = read("--at-color-primary", "#1976D2");
    const primaryText = read("--at-color-primary-text", primary);
    const danger = read("--at-color-danger", dark ? "#ff6b6b" : "#e03131");
    const radiusCard = parsePx(read("--at-radius-card", read("--at-radius-lg", "12px")), 12);
    const radiusControl = parsePx(read("--at-radius-control", read("--at-radius-md", "8px")), 8);
    const fontFamily = getComputedStyle(document.body).fontFamily || "system-ui, sans-serif";
    probe.remove();
    return {
        bgPage,
        surface,
        elevated,
        subtle,
        border,
        borderStrong,
        textPrimary,
        textSecondary,
        textMuted,
        primary,
        primaryText,
        danger,
        dimBg: mixColor(primary, surface, 0.1),
        dimBorder: mixColor(primary, surface, 0.3),
        dimHoverBorder: mixColor(primary, surface, 0.75),
        placeholderBg: subtle,
        placeholderBorder: borderStrong,
        placeholderText: textSecondary,
        placeholderHint: mixColor(textSecondary, subtle, 0.75),
        edge: borderStrong,
        actionBg: withAlpha(surface, 0.92),
        actionBorder: border,
        hoverStroke: primary,
        fontFamily,
        radiusCard,
        radiusControl,
    };
}

let measureCtx = null;
const lineCache = new Map();

function getMeasureCtx() {
    if (!measureCtx) {
        const canvas = document.createElement("canvas");
        measureCtx = canvas.getContext("2d");
    }
    return measureCtx;
}

function tokenize(text) {
    const tokens = [];
    let buf = "";
    const flush = () => {
        if (buf) {
            tokens.push(buf);
            buf = "";
        }
    };
    for (const ch of text) {
        if (/\s/.test(ch)) {
            flush();
            tokens.push(" ");
        } else if (/[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/.test(ch)) {
            flush();
            tokens.push(ch);
        } else {
            buf += ch;
        }
    }
    flush();
    return tokens;
}

function breakLongToken(ctx, token, maxWidth, lines, lineRef) {
    let line = lineRef.value;
    for (const ch of token) {
        const next = line + ch;
        if (line && ctx.measureText(next).width > maxWidth) {
            lines.push(line.trimEnd());
            line = ch;
        } else {
            line = next;
        }
    }
    lineRef.value = line;
}

export function fitLines(text, { fontSize, fontWeight = 400, fontFamily, maxWidth, maxLines = 1 }) {
    const clean = String(text ?? "")
        .replace(/\s+/g, " ")
        .trim();
    if (!clean || maxWidth <= 0) return "";
    const cacheKey = `${fontWeight}|${fontSize}|${maxWidth}|${maxLines}|${clean}`;
    if (lineCache.has(cacheKey)) return lineCache.get(cacheKey);
    const ctx = getMeasureCtx();
    ctx.font = `${fontWeight} ${fontSize}px ${fontFamily}`;
    const tokens = tokenize(clean);
    const lines = [];
    const lineRef = { value: "" };
    for (const token of tokens) {
        if (lineRef.value === "" && token === " ") continue;
        const candidate = lineRef.value + token;
        if (ctx.measureText(candidate).width <= maxWidth) {
            lineRef.value = candidate;
        } else if (lineRef.value === "") {
            breakLongToken(ctx, token, maxWidth, lines, lineRef);
        } else {
            lines.push(lineRef.value.trimEnd());
            lineRef.value = "";
            if (token !== " ") {
                if (ctx.measureText(token).width <= maxWidth) {
                    lineRef.value = token;
                } else {
                    breakLongToken(ctx, token, maxWidth, lines, lineRef);
                }
            }
        }
    }
    if (lineRef.value.trim() || !lines.length) lines.push(lineRef.value.trimEnd());
    const kept = lines.slice(0, maxLines);
    if (lines.length > maxLines) {
        let last = kept[maxLines - 1] || "";
        const rest = lines.slice(maxLines).join("");
        const cjk = /[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/;
        if (last && rest && !cjk.test(last.slice(-1)) && !cjk.test(rest.charAt(0))) {
            last += " ";
        }
        for (const ch of rest) {
            if (ctx.measureText(last + ch + "…").width > maxWidth) break;
            last += ch;
        }
        while (last.length && ctx.measureText(last + "…").width > maxWidth) last = last.slice(0, -1);
        kept[maxLines - 1] = last.trimEnd() + "…";
    }
    const result = kept.join("\n");
    if (lineCache.size >= 1000) lineCache.delete(lineCache.keys().next().value);
    lineCache.set(cacheKey, result);
    return result;
}

export function createCoverStore(onLoad, { maxSize = 120, concurrency = 4 } = {}) {
    const cache = new Map();
    const queue = [];
    const queued = new Set();
    const activeImages = new Set();
    let active = 0;
    let disposed = false;

    function touch(url, rec) {
        cache.delete(url);
        cache.set(url, rec);
    }

    function evictOne() {
        for (const [key, rec] of cache) {
            if (rec.state === "loading") continue;
            cache.delete(key);
            return true;
        }
        return false;
    }

    function pump() {
        if (disposed) return;
        while (active < concurrency && queue.length) {
            if (cache.size >= maxSize && !evictOne()) break;
            const url = queue.shift();
            queued.delete(url);
            if (cache.has(url)) continue;
            cache.set(url, { state: "loading", img: null });
            active++;
            const img = new Image();
            activeImages.add(img);
            img.decoding = "async";
            img.onload = () => {
                active--;
                activeImages.delete(img);
                if (disposed) {
                    pump();
                    return;
                }
                const cur = cache.get(url);
                if (cur) {
                    cur.state = "loaded";
                    cur.img = img;
                    touch(url, cur);
                    if (onLoad) onLoad(url, img);
                }
                pump();
            };
            img.onerror = () => {
                active--;
                activeImages.delete(img);
                if (disposed) {
                    pump();
                    return;
                }
                const cur = cache.get(url);
                if (cur) {
                    cur.state = "error";
                    cur.img = null;
                    touch(url, cur);
                }
                console.warn("[book_explore] cover load failed", url);
                pump();
            };
            img.src = url;
        }
    }

    function request(url) {
        if (!url || disposed) return null;
        if (cache.has(url)) {
            const rec = cache.get(url);
            touch(url, rec);
            return rec.state === "loaded" ? rec.img : null;
        }
        if (queued.has(url)) return null;
        queued.add(url);
        queue.push(url);
        pump();
        return null;
    }

    function size() {
        return cache.size;
    }

    function dispose() {
        disposed = true;
        queue.length = 0;
        queued.clear();
        for (const img of activeImages) {
            img.onload = null;
            img.onerror = null;
            img.src = "";
        }
        activeImages.clear();
        active = 0;
        cache.clear();
    }

    return { request, size, dispose };
}

function roundedRectPath(ctx, x, y, w, h, radii) {
    const [tl, tr, br, bl] = radii;
    ctx.beginPath();
    ctx.moveTo(x + tl, y);
    ctx.lineTo(x + w - tr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + tr);
    ctx.lineTo(x + w, y + h - br);
    ctx.quadraticCurveTo(x + w, y + h, x + w - br, y + h);
    ctx.lineTo(x + bl, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - bl);
    ctx.lineTo(x, y + tl);
    ctx.quadraticCurveTo(x, y, x + tl, y);
    ctx.closePath();
}

function createIcon(Konva, name, cx, cy, size, fill) {
    return new Konva.Path({
        data: EXPLORE_ICONS[name] || EXPLORE_ICONS.info,
        fill,
        x: cx - size / 2,
        y: cy - size / 2,
        scaleX: size / 24,
        scaleY: size / 24,
        listening: false,
    });
}

function createSpinner(Konva, palette, w, h) {
    const group = new Konva.Group({ x: w / 2, y: h / 2, visible: false, listening: false });
    const backdrop = new Konva.Circle({ radius: 16, fill: withAlpha(palette.surface, 0.86), stroke: palette.border, strokeWidth: 1 });
    const arc = new Konva.Arc({
        innerRadius: 8,
        outerRadius: 10,
        angle: 260,
        fill: palette.primary,
        rotation: 0,
    });
    group.add(backdrop, arc);
    return { group, arc };
}

function createActionButton(Konva, action, palette, x, y) {
    const group = new Konva.Group({ x, y, exploreAction: action });
    const circle = new Konva.Circle({
        radius: 12,
        fill: palette.actionBg,
        stroke: palette.actionBorder,
        strokeWidth: 1,
    });
    const icon = createIcon(Konva, action, 0, 0, 14, palette.textSecondary);
    group.add(circle, icon);
    return { group, circle, icon, action, palette };
}

function createText(Konva, text, options) {
    const {
        x = 0,
        y = 0,
        width,
        height,
        fontSize,
        fontWeight = 400,
        lineHeight = 1.25,
        fill,
        palette,
        align,
        verticalAlign,
    } = options;
    return new Konva.Text({
        x,
        y,
        width,
        height,
        text,
        fontSize,
        fontStyle: String(fontWeight),
        fontFamily: palette.fontFamily,
        fill,
        lineHeight,
        align,
        verticalAlign,
        wrap: "none",
        listening: false,
    });
}

export function createBookNode(Konva, node, palette) {
    const group = new Konva.Group({ nodeKey: node.key, exploreType: "book" });
    const bg = new Konva.Rect({
        width: CARD_W,
        height: CARD_H,
        cornerRadius: palette.radiusCard,
        fill: palette.surface,
        stroke: palette.border,
        strokeWidth: 1,
    });
    const coverGroup = new Konva.Group({
        clipFunc: (ctx) =>
            roundedRectPath(ctx, 0, 0, COVER_W, COVER_H, [
                palette.radiusCard,
                palette.radiusCard,
                0,
                0,
            ]),
    });
    const coverBg = new Konva.Rect({ width: COVER_W, height: COVER_H, fill: palette.subtle });
    const coverGlyph = createIcon(Konva, "bookCover", COVER_W / 2, COVER_H / 2, 34, palette.textMuted);
    const coverImage = new Konva.Image({
        x: 0,
        y: 0,
        width: COVER_W,
        height: COVER_H,
        visible: false,
    });
    coverGroup.add(coverBg, coverGlyph, coverImage);

    const title = createText(
        Konva,
        fitLines(node.title, {
            fontSize: 13,
            fontWeight: 600,
            fontFamily: palette.fontFamily,
            maxWidth: CARD_W - 16,
            maxLines: 2,
        }),
        {
            x: 8,
            y: COVER_H + 5,
            width: CARD_W - 16,
            height: 34,
            fontSize: 13,
            fontWeight: 600,
            lineHeight: 1.25,
            fill: palette.textPrimary,
            palette,
        }
    );
    const author = createText(
        Konva,
        fitLines(node.author, {
            fontSize: 11,
            fontWeight: 400,
            fontFamily: palette.fontFamily,
            maxWidth: CARD_W - 16,
            maxLines: 1,
        }),
        {
            x: 8,
            y: COVER_H + 40,
            width: CARD_W - 16,
            height: 14,
            fontSize: 11,
            fontWeight: 400,
            lineHeight: 1.2,
            fill: palette.textSecondary,
            palette,
        }
    );
    const infoAction = createActionButton(Konva, "info", palette, CARD_W - 44, 16);
    const openAction = createActionButton(Konva, "open", palette, CARD_W - 16, 16);
    const spinner = createSpinner(Konva, palette, CARD_W, COVER_H);

    group.add(bg, coverGroup, title, author, infoAction.group, openAction.group, spinner.group);
    return {
        group,
        bg,
        title,
        author,
        coverImage,
        coverGlyph,
        actions: { info: infoAction, open: openAction },
        spinner,
        coverUrl: null,
        node,
    };
}

export function createDimensionNode(Konva, node, palette) {
    const group = new Konva.Group({ nodeKey: node.key, exploreType: "dimension" });
    const bg = new Konva.Rect({
        width: DIM_W,
        height: DIM_H,
        cornerRadius: palette.radiusControl,
        fill: palette.dimBg,
        stroke: palette.dimBorder,
        strokeWidth: 1,
    });
    const icon = createIcon(Konva, node.dimension || "keyword", 22, DIM_H / 2, 16, palette.primaryText);
    const label = createText(
        Konva,
        fitLines(`${node.label} · ${node.value}`, {
            fontSize: 13,
            fontWeight: 500,
            fontFamily: palette.fontFamily,
            maxWidth: DIM_W - 52,
            maxLines: 1,
        }),
        {
            x: 40,
            y: 0,
            width: DIM_W - 52,
            height: DIM_H,
            fontSize: 13,
            fontWeight: 500,
            fill: palette.primaryText,
            verticalAlign: "middle",
            palette,
        }
    );
    const spinner = createSpinner(Konva, palette, DIM_W, DIM_H);
    group.add(bg, icon, label, spinner.group);
    return { group, bg, label, icon, spinner, node };
}

export function createPlaceholderNode(Konva, node, palette) {
    const group = new Konva.Group({ nodeKey: node.key, exploreType: "placeholder" });
    const bg = new Konva.Rect({
        width: DIM_W,
        height: PLACEHOLDER_H,
        cornerRadius: palette.radiusControl,
        fill: palette.placeholderBg,
        stroke: palette.placeholderBorder,
        strokeWidth: 1,
        dash: [4, 4],
    });
    const icon = createIcon(Konva, "lock", 22, 23, 14, palette.placeholderText);
    const label = createText(
        Konva,
        fitLines(node.label, {
            fontSize: 13,
            fontWeight: 500,
            fontFamily: palette.fontFamily,
            maxWidth: DIM_W - 52,
            maxLines: 1,
        }),
        {
            x: 40,
            y: 9,
            width: DIM_W - 52,
            height: 18,
            fontSize: 13,
            fontWeight: 500,
            fill: palette.placeholderText,
            palette,
        }
    );
    const hint = createText(
        Konva,
        fitLines(node.hint, {
            fontSize: 11,
            fontWeight: 400,
            fontFamily: palette.fontFamily,
            maxWidth: DIM_W - 52,
            maxLines: 1,
        }),
        {
            x: 40,
            y: 32,
            width: DIM_W - 52,
            height: 15,
            fontSize: 11,
            fontWeight: 400,
            fill: palette.placeholderHint,
            palette,
        }
    );
    group.add(bg, icon, label, hint);
    return { group, bg, label, hint, icon, node };
}

export function createMoreNode(Konva, node, palette) {
    const group = new Konva.Group({ nodeKey: node.key, exploreType: "more" });
    const bg = new Konva.Rect({
        width: CARD_W,
        height: MORE_H,
        cornerRadius: palette.radiusControl,
        fill: palette.subtle,
        stroke: palette.borderStrong,
        strokeWidth: 1,
        dash: [4, 4],
    });
    const label = createText(
        Konva,
        fitLines(node.label || "", {
            fontSize: 13,
            fontWeight: 500,
            fontFamily: palette.fontFamily,
            maxWidth: CARD_W - 20,
            maxLines: 1,
        }),
        {
            x: 0,
            y: 0,
            width: CARD_W,
            height: MORE_H,
            fontSize: 13,
            fontWeight: 500,
            fill: palette.textPrimary,
            align: "center",
            verticalAlign: "middle",
            palette,
        }
    );
    const spinner = createSpinner(Konva, palette, CARD_W, MORE_H);
    group.add(bg, label, spinner.group);
    return { group, bg, label, spinner, node };
}

export function createNodeRecord(Konva, node, palette) {
    switch (node.type) {
        case "dimension":
            return createDimensionNode(Konva, node, palette);
        case "placeholder":
            return createPlaceholderNode(Konva, node, palette);
        case "more":
            return createMoreNode(Konva, node, palette);
        default:
            return createBookNode(Konva, node, palette);
    }
}

export function applyBookCover(record, img) {
    const { coverImage, coverGlyph } = record;
    if (!coverImage || !img) return;
    const iw = img.naturalWidth || img.width || 0;
    const ih = img.naturalHeight || img.height || 0;
    if (!iw || !ih) return;
    const targetRatio = COVER_W / COVER_H;
    const srcRatio = iw / ih;
    let crop;
    if (srcRatio > targetRatio) {
        const cw = ih * targetRatio;
        crop = { x: (iw - cw) / 2, y: 0, width: cw, height: ih };
    } else {
        const ch = iw / targetRatio;
        crop = { x: 0, y: (ih - ch) / 2, width: iw, height: ch };
    }
    coverImage.setAttrs({ image: img, crop, visible: true, width: COVER_W, height: COVER_H });
    if (coverGlyph) coverGlyph.visible(false);
}
