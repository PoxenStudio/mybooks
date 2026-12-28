export const CARD_W = 132;
export const CARD_H = 236;
export const DIM_W = 252;
export const DIM_H = 44;
export const PLACEHOLDER_H = 62;
export const MORE_H = 48;
export const COL_GAP = 72;
export const ROW_GAP = 16;
export const PADDING = 48;
export const MIN_SCALE = 0.4;
export const MAX_SCALE = 2;
export const FIT_MIN_SCALE = 0.6;
export const FIT_MAX_SCALE = 1.25;

export function nodeSize(node) {
    switch (node && node.type) {
        case "dimension":
            return { w: DIM_W, h: DIM_H };
        case "placeholder":
            return { w: DIM_W, h: PLACEHOLDER_H };
        case "more":
            return { w: CARD_W, h: MORE_H };
        default:
            return { w: CARD_W, h: CARD_H };
    }
}

export function computeLayout(columns = []) {
    const positions = new Map();
    const columnsByLevel = new Map();
    for (const col of columns) columnsByLevel.set(col.level, col);
    const levels = [...columnsByLevel.keys()].sort((a, b) => a - b);

    let x = 0;
    for (const level of levels) {
        const col = columnsByLevel.get(level);
        const nodes = col.nodes || [];
        let width = 0;
        for (const node of nodes) {
            const size = nodeSize(node);
            width = Math.max(width, size.w);
        }
        const sizes = nodes.map((node) => nodeSize(node));
        const totalHeight = sizes.reduce((sum, s) => sum + s.h, 0) + Math.max(0, nodes.length - 1) * ROW_GAP;
        const parentPos = col.parentKey ? positions.get(col.parentKey) : null;
        const anchorCenter = parentPos ? parentPos.y + parentPos.h / 2 : 0;
        let y = anchorCenter - totalHeight / 2;
        nodes.forEach((node, index) => {
            const size = sizes[index];
            positions.set(node.key, { x, y, w: size.w, h: size.h });
            y += size.h + ROW_GAP;
        });
        x += width + COL_GAP;
    }

    const levelBoxes = new Map();
    for (const level of levels) {
        const col = columnsByLevel.get(level);
        const boxes = (col.nodes || []).map((node) => positions.get(node.key)).filter(Boolean);
        const parent = col.parentKey ? positions.get(col.parentKey) : null;
        if (parent) boxes.push(parent);
        if (!boxes.length) continue;
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        for (const box of boxes) {
            minX = Math.min(minX, box.x);
            minY = Math.min(minY, box.y);
            maxX = Math.max(maxX, box.x + box.w);
            maxY = Math.max(maxY, box.y + box.h);
        }
        levelBoxes.set(level, { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY });
    }

    return { positions, levelBoxes, columnsByLevel, levels };
}

export function fitCameraForLevel(layout, level, viewportW, viewportH, padding = PADDING) {
    const box = layout.levelBoxes.get(level);
    const safeW = Math.max(viewportW || 1, 1);
    const safeH = Math.max(viewportH || 1, 1);
    if (!box) return { tx: safeW / 2, ty: safeH / 2, scale: 1, auto: true };
    const fitScale = Math.min(
        (safeW - 2 * padding) / Math.max(box.width, 1),
        (safeH - 2 * padding) / Math.max(box.height, 1)
    );
    const scale = Math.min(FIT_MAX_SCALE, Math.max(FIT_MIN_SCALE, fitScale));
    const cx = (box.minX + box.maxX) / 2;
    const cy = (box.minY + box.maxY) / 2;
    return {
        tx: safeW / 2 - cx * scale,
        ty: safeH / 2 - cy * scale,
        scale,
        auto: true,
    };
}
