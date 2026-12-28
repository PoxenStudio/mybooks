import { MIN_SCALE, MAX_SCALE } from "./exploreLayout";

export function clampScale(scale) {
    if (!Number.isFinite(scale)) return 1;
    return Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
}

export function worldToScreen(camera, x, y) {
    return { x: x * camera.scale + camera.tx, y: y * camera.scale + camera.ty };
}

export function screenToWorld(camera, x, y) {
    return { x: (x - camera.tx) / camera.scale, y: (y - camera.ty) / camera.scale };
}

export function zoomAtPoint(camera, px, py, nextScale) {
    const scale = clampScale(nextScale);
    const ratio = scale / camera.scale;
    return {
        tx: px - (px - camera.tx) * ratio,
        ty: py - (py - camera.ty) * ratio,
        scale,
    };
}

export function panCamera(camera, dx, dy) {
    return { tx: camera.tx + dx, ty: camera.ty + dy, scale: camera.scale };
}

export function easeOutCubic(t) {
    return 1 - Math.pow(1 - t, 3);
}

export function prefersReducedMotion() {
    if (typeof window === "undefined" || !window.matchMedia) return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function tweenCamera(from, to, duration, onUpdate, onDone) {
    if (duration <= 0 || prefersReducedMotion() || typeof requestAnimationFrame === "undefined") {
        onUpdate({ ...to });
        if (onDone) onDone();
        return () => {};
    }
    let raf = 0;
    let cancelled = false;
    const start = performance.now();
    const step = (now) => {
        if (cancelled) return;
        const t = Math.min(1, (now - start) / duration);
        const k = easeOutCubic(t);
        onUpdate({
            tx: from.tx + (to.tx - from.tx) * k,
            ty: from.ty + (to.ty - from.ty) * k,
            scale: from.scale + (to.scale - from.scale) * k,
        });
        if (t < 1) {
            raf = requestAnimationFrame(step);
        } else if (onDone) {
            onDone();
        }
    };
    raf = requestAnimationFrame(step);
    return () => {
        cancelled = true;
        cancelAnimationFrame(raf);
    };
}
