<template>
  <div
    ref="rootRef"
    class="explore-canvas"
    :data-level="currentLevel"
    :data-scale="scaleDisplay"
    :data-node-count="nodeCount"
    :data-error-count="errorCount"
    :data-theme="theme"
    :data-placeholder-state="placeholderAttrs ? placeholderAttrs.state : undefined"
    :data-eta-seconds="placeholderAttrs ? placeholderAttrs.eta : undefined"
    :data-clickable="placeholderAttrs ? 'false' : undefined"
  >
    <div ref="stageRef" class="explore-stage"></div>
    <div v-if="!ready" class="explore-canvas-loading" aria-hidden="true">
      <v-progress-circular indeterminate size="28" width="2" color="primary"></v-progress-circular>
    </div>
  </div>
</template>

<script>
import {
    clampScale,
    easeOutCubic,
    panCamera,
    prefersReducedMotion,
    screenToWorld,
    tweenCamera,
    zoomAtPoint,
} from "./exploreCamera";
import { computeLayout, fitCameraForLevel } from "./exploreLayout";
import { applyBookCover, createCoverStore, createNodeRecord, readExplorePalette } from "./exploreScene";

const NODE_ANIM_MS = 220;
const CAMERA_ANIM_MS = 200;
const VIEWPORT_SAVE_THROTTLE = 100;
const DRAG_THRESHOLD = 4;
const HOVER_DELAY = 400;

export default {
    name: "BookExploreCanvas",
    props: {
        columns: { type: Array, default: () => [] },
        edges: { type: Array, default: () => [] },
        currentLevel: { type: Number, default: 0 },
        theme: { type: String, default: "light" },
        loadingKeys: { type: Array, default: () => [] },
    },
    emits: [
        "node-click",
        "action-click",
        "hover",
        "background-dblclick",
        "scale-change",
        "viewport-change",
        "load-error",
    ],
    data() {
        return {
            ready: false,
            scaleDisplay: "100%",
            placeholderAttrs: null,
        };
    },
    computed: {
        nodeCount() {
            let total = 0;
            for (const col of this.columns) total += (col.nodes || []).length;
            return total;
        },
        errorCount() {
            let total = 0;
            for (const col of this.columns) {
                for (const node of col.nodes || []) if (node.error) total += 1;
            }
            return total;
        },
    },
    watch: {
        columns: {
            handler() {
                this._handleSchemaChange();
            },
        },
        edges: {
            handler() {
                if (!this._Konva) return;
                this._drawEdges();
                this._batchDraw();
            },
        },
        loadingKeys: {
            handler() {
                this._syncLoading();
            },
        },
        theme: {
            handler() {
                this._handleThemeChange();
            },
        },
        currentLevel: {
            handler(level) {
                if (!this._viewports) return;
                for (const key of [...this._viewports.keys()]) {
                    if (key > level) this._viewports.delete(key);
                }
            },
        },
    },
    mounted() {
        this._viewports = new Map();
        this._records = new Map();
        this._columnGroups = new Map();
        this._edgeNodes = new Map();
        this._nodeTweens = new Map();
        this._camera = { tx: 0, ty: 0, scale: 1 };
        this._currentAuto = true;
        this._layout = computeLayout([]);
        this._activePointers = new Map();
        this._pinch = null;
        this._loadingSet = new Set(this.loadingKeys || []);
        this._queued = [];
        this._width = 0;
        this._height = 0;
        this._sceneReady = false;
        this._cameraCancel = null;
        this._tweenRaf = 0;
        this._spinnerAnim = null;
        this._saveTimer = 0;
        this._hoverTimer = 0;
        this._hoverKey = null;
        this._hoverAction = null;
        this._unmounted = false;
        this._initKonva();
    },
    beforeUnmount() {
        this._unmounted = true;
        this._teardown();
    },
    methods: {
        async _initKonva() {
            try {
                const mod = await import("konva");
                if (this._unmounted) return;
                const Konva = mod.default || mod;
                this._Konva = Konva;
                Konva.pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
                this._palette = readExplorePalette(this.theme);
                const root = this.$refs.rootRef;
                const rect = root.getBoundingClientRect();
                this._width = Math.max(1, Math.round(rect.width));
                this._height = Math.max(1, Math.round(rect.height));
                this._stage = new Konva.Stage({
                    container: this.$refs.stageRef,
                    width: this._width,
                    height: this._height,
                });
                this._edgeLayer = new Konva.Layer({ listening: false });
                this._nodeLayer = new Konva.Layer();
                this._stage.add(this._edgeLayer);
                this._stage.add(this._nodeLayer);
                this._coverStore = createCoverStore((url, img) => this._handleCoverLoaded(url, img));
                this._bindPointerEvents();
                this._resizeObserver = new ResizeObserver(() => this._handleResize());
                this._resizeObserver.observe(root);
                this.ready = true;
                this._rebuildScene();
                this._sceneReady = true;
                console.debug("[book_explore] canvas ready", {
                    width: this._width,
                    height: this._height,
                    nodes: this._records.size,
                });
                const queued = this._queued.splice(0);
                for (const fn of queued) fn();
            } catch (err) {
                console.error("[book_explore] canvas init failed", err);
                this.$emit("load-error");
            }
        },
        _teardown() {
            if (this._saveTimer) clearTimeout(this._saveTimer);
            if (this._hoverTimer) clearTimeout(this._hoverTimer);
            if (this._tweenRaf) cancelAnimationFrame(this._tweenRaf);
            if (this._cameraCancel) this._cameraCancel();
            if (this._spinnerAnim) {
                this._spinnerAnim.stop();
                this._spinnerAnim = null;
            }
            if (this._resizeObserver) {
                this._resizeObserver.disconnect();
                this._resizeObserver = null;
            }
            this._unbindPointerEvents();
            if (this._coverStore) {
                this._coverStore.dispose();
                this._coverStore = null;
            }
            if (this._stage) {
                this._stage.destroy();
                this._stage = null;
            }
            this._records = new Map();
            this._columnGroups = new Map();
            this._edgeNodes = new Map();
            this._nodeTweens = new Map();
            this._Konva = null;
        },
        _handleSchemaChange() {
            if (!this._Konva) return;
            this._syncNodes({ animate: this._sceneReady });
        },
        _handleThemeChange() {
            if (!this._Konva) return;
            this._hideHover();
            if (this._cameraCancel) {
                this._cameraCancel();
                this._cameraCancel = null;
            }
            this._palette = readExplorePalette(this.theme);
            this._rebuildScene();
        },
        _rebuildScene() {
            if (!this._Konva) return;
            this._clearScene();
            this._layout = computeLayout(this.columns);
            const levels = [...new Set(this.columns.map((c) => c.level))].sort((a, b) => a - b);
            for (const level of levels) {
                const group = new this._Konva.Group();
                this._nodeLayer.add(group);
                this._columnGroups.set(level, group);
            }
            this._syncNodes({ animate: false });
            console.debug("[book_explore] scene rebuilt", { theme: this.theme, nodes: this._records.size });
        },
        _clearScene() {
            for (const rec of this._records.values()) rec.group.destroy();
            this._records.clear();
            for (const line of this._edgeNodes.values()) line.destroy();
            this._edgeNodes.clear();
            for (const group of this._columnGroups.values()) group.destroy();
            this._columnGroups.clear();
            this._nodeTweens.clear();
        },
        _applyNodeErrorState(rec, node) {
            if (!rec || !rec.bg) return;
            const hasError = !!node.error;
            rec.bg.stroke(hasError ? this._palette.danger : rec.baseStroke);
            rec.bg.strokeWidth(hasError ? 2 : 1);
        },
        _baseStrokeFor(node, palette) {
            switch (node.type) {
                case "dimension":
                    return palette.dimBorder;
                case "placeholder":
                    return palette.placeholderBorder;
                case "more":
                    return palette.borderStrong;
                default:
                    return palette.border;
            }
        },
        _syncNodes({ animate = true } = {}) {
            if (!this._Konva) return;
            this._layout = computeLayout(this.columns);
            this._updatePlaceholderAttrs();
            this._loadingSet = new Set(this.loadingKeys || []);
            const levels = [...new Set(this.columns.map((c) => c.level))].sort((a, b) => a - b);
            for (const [level, group] of [...this._columnGroups]) {
                if (!levels.includes(level)) {
                    group.destroy();
                    this._columnGroups.delete(level);
                }
            }
            for (const level of levels) {
                if (!this._columnGroups.has(level)) {
                    const group = new this._Konva.Group();
                    this._nodeLayer.add(group);
                    this._columnGroups.set(level, group);
                }
            }
            const validKeys = new Set();
            for (const col of this.columns) {
                const colGroup = this._columnGroups.get(col.level);
                for (const node of col.nodes || []) {
                    const pos = this._layout.positions.get(node.key);
                    if (!pos) continue;
                    validKeys.add(node.key);
                    let rec = this._records.get(node.key);
                    const existed = !!rec;
                    if (rec && rec.node !== node) {
                        rec.group.destroy();
                        this._records.delete(node.key);
                        rec = null;
                    }
                    if (!rec) {
                        rec = createNodeRecord(this._Konva, node, this._palette);
                        rec.level = col.level;
                        rec.w = pos.w;
                        rec.h = pos.h;
                        rec.baseStroke = this._baseStrokeFor(node, this._palette);
                        rec.group.position({ x: pos.x, y: pos.y });
                        colGroup.add(rec.group);
                        this._records.set(node.key, rec);
                        if (rec.spinner) rec.spinner.group.visible(this._loadingSet.has(node.key));
                        this._bindCover(rec, node);
                        if (animate && !existed) {
                            const parentPos = col.parentKey
                                ? this._layout.positions.get(col.parentKey)
                                : null;
                            if (parentPos) {
                                rec.group.position({
                                    x: parentPos.x + parentPos.w,
                                    y: parentPos.y + (parentPos.h - pos.h) / 2,
                                });
                                rec.group.opacity(0);
                                this._animateNode(rec, pos);
                            }
                        }
                    } else {
                        const cur = rec.group.position();
                        if (Math.abs(cur.x - pos.x) > 0.5 || Math.abs(cur.y - pos.y) > 0.5) {
                            if (animate && !prefersReducedMotion()) {
                                this._animateNode(rec, pos);
                            } else {
                                rec.group.position({ x: pos.x, y: pos.y });
                            }
                        }
                        if (rec.spinner) rec.spinner.group.visible(this._loadingSet.has(node.key));
                    }
                    this._applyNodeErrorState(rec, node);
                }
            }
            for (const [key, rec] of [...this._records]) {
                if (!validKeys.has(key)) {
                    rec.group.destroy();
                    this._records.delete(key);
                }
            }
            this._drawEdges();
            this._applyCameraToStage();
            this._syncSpinnerAnimation();
            this._batchDraw();
        },
        _syncLoading() {
            if (!this._Konva) return;
            this._loadingSet = new Set(this.loadingKeys || []);
            for (const [key, rec] of this._records) {
                if (rec.spinner) rec.spinner.group.visible(this._loadingSet.has(key));
            }
            this._syncSpinnerAnimation();
            this._batchDraw();
        },
        _syncSpinnerAnimation() {
            let anyLoading = false;
            for (const rec of this._records.values()) {
                if (rec.spinner && rec.spinner.group.visible()) {
                    anyLoading = true;
                    break;
                }
            }
            if (anyLoading && !this._spinnerAnim && this._Konva) {
                this._spinnerAnim = new this._Konva.Animation((frame) => {
                    const angle = (frame.time / 6) % 360;
                    for (const rec of this._records.values()) {
                        if (rec.spinner && rec.spinner.group.visible()) {
                            rec.spinner.arc.rotation(angle);
                        }
                    }
                }, this._nodeLayer);
                this._spinnerAnim.start();
            } else if (!anyLoading && this._spinnerAnim) {
                this._spinnerAnim.stop();
                this._spinnerAnim = null;
            }
        },
        _animateNode(rec, target) {
            const from = {
                x: rec.group.x(),
                y: rec.group.y(),
                opacity: rec.group.opacity(),
            };
            this._nodeTweens.set(rec.group, {
                from,
                to: { x: target.x, y: target.y, opacity: 1 },
                start: performance.now(),
                duration: NODE_ANIM_MS,
            });
            this._startTweenLoop();
        },
        _startTweenLoop() {
            if (this._tweenRaf) return;
            const tick = (now) => {
                let active = false;
                for (const [group, tween] of [...this._nodeTweens]) {
                    const t = Math.min(1, (now - tween.start) / tween.duration);
                    const k = easeOutCubic(t);
                    group.x(tween.from.x + (tween.to.x - tween.from.x) * k);
                    group.y(tween.from.y + (tween.to.y - tween.from.y) * k);
                    group.opacity(tween.from.opacity + (tween.to.opacity - tween.from.opacity) * k);
                    if (t >= 1) {
                        group.position({ x: tween.to.x, y: tween.to.y });
                        group.opacity(1);
                        this._nodeTweens.delete(group);
                    } else {
                        active = true;
                    }
                }
                this._drawEdges();
                this._updateCulling();
                this._batchDraw();
                if (active) {
                    this._tweenRaf = requestAnimationFrame(tick);
                } else {
                    this._tweenRaf = 0;
                }
            };
            this._tweenRaf = requestAnimationFrame(tick);
        },
        _resolveEdges() {
            if (this.edges && this.edges.length) return this.edges;
            const list = [];
            for (const col of this.columns) {
                if (!col.parentKey) continue;
                for (const node of col.nodes || []) {
                    list.push({ from: col.parentKey, to: node.key });
                }
            }
            return list;
        },
        _drawEdges() {
            if (!this._Konva || !this._edgeLayer) return;
            const seen = new Set();
            for (const edge of this._resolveEdges()) {
                const parent = this._records.get(edge.from);
                const child = this._records.get(edge.to);
                if (!parent || !child) continue;
                const x1 = parent.group.x() + parent.w;
                const y1 = parent.group.y() + parent.h / 2;
                const x2 = child.group.x();
                const y2 = child.group.y() + child.h / 2;
                const cx = x1 + (x2 - x1) * 0.5;
                const id = `${edge.from}->${edge.to}`;
                seen.add(id);
                let line = this._edgeNodes.get(id);
                if (!line) {
                    line = new this._Konva.Line({
                        points: [x1, y1, cx, y1, cx, y2, x2, y2],
                        bezier: true,
                        stroke: this._palette.edge,
                        strokeWidth: 1.5,
                        lineCap: "round",
                        listening: false,
                    });
                    this._edgeLayer.add(line);
                    this._edgeNodes.set(id, line);
                } else {
                    line.points([x1, y1, cx, y1, cx, y2, x2, y2]);
                }
            }
            for (const [id, line] of [...this._edgeNodes]) {
                if (!seen.has(id)) {
                    line.destroy();
                    this._edgeNodes.delete(id);
                }
            }
        },
        _bindCover(rec, node) {
            if (node.type !== "book" || !node.coverThumb) return;
            rec.coverUrl = node.coverThumb;
            const img = this._coverStore.request(node.coverThumb);
            if (img) applyBookCover(rec, img);
        },
        _handleCoverLoaded(url, img) {
            let changed = false;
            for (const rec of this._records.values()) {
                if (rec.coverUrl === url) {
                    applyBookCover(rec, img);
                    changed = true;
                }
            }
            if (changed) this._batchDraw();
        },
        _updatePlaceholderAttrs() {
            let placeholder = null;
            for (const col of this.columns) {
                for (const node of col.nodes || []) {
                    if (node.type === "placeholder") {
                        placeholder = node;
                        break;
                    }
                }
                if (placeholder) break;
            }
            if (!placeholder) {
                this.placeholderAttrs = null;
                return;
            }
            const eta = placeholder.etaSeconds;
            this.placeholderAttrs = {
                state: placeholder.status || "disabled",
                eta: eta === null || eta === undefined ? "" : String(eta),
            };
        },
        _applyCameraToStage() {
            if (!this._stage) return;
            const { tx, ty, scale } = this._camera;
            this._stage.position({ x: tx, y: ty });
            this._stage.scale({ x: scale, y: scale });
            const nextDisplay = `${Math.round(clampScale(scale) * 100)}%`;
            if (nextDisplay !== this.scaleDisplay) {
                this.scaleDisplay = nextDisplay;
                this.$emit("scale-change", nextDisplay);
            }
            this.$emit("viewport-change", {
                scale,
                tx,
                ty,
                width: this._width,
                height: this._height,
            });
            this._updateCulling();
        },
        _updateCulling() {
            if (!this._stage || !this._columnGroups) return;
            const cam = this._camera;
            const margin = 80;
            for (const col of this.columns) {
                const group = this._columnGroups.get(col.level);
                if (!group) continue;
                let minX = Infinity;
                let minY = Infinity;
                let maxX = -Infinity;
                let maxY = -Infinity;
                for (const node of col.nodes || []) {
                    const pos = this._layout.positions.get(node.key);
                    if (!pos) continue;
                    minX = Math.min(minX, pos.x);
                    minY = Math.min(minY, pos.y);
                    maxX = Math.max(maxX, pos.x + pos.w);
                    maxY = Math.max(maxY, pos.y + pos.h);
                }
                if (!Number.isFinite(minX)) {
                    group.visible(true);
                    continue;
                }
                const screenMinX = minX * cam.scale + cam.tx;
                const screenMaxX = maxX * cam.scale + cam.tx;
                const screenMinY = minY * cam.scale + cam.ty;
                const screenMaxY = maxY * cam.scale + cam.ty;
                const visible =
                    screenMaxX >= -margin &&
                    screenMinX <= this._width + margin &&
                    screenMaxY >= -margin &&
                    screenMinY <= this._height + margin;
                group.visible(visible);
            }
        },
        _setCamera(cam) {
            this._camera = { tx: cam.tx, ty: cam.ty, scale: cam.scale };
            this._applyCameraToStage();
            this._batchDraw();
        },
        _animateCameraTo(target, duration, onDone) {
            if (this._cameraCancel) {
                this._cameraCancel();
                this._cameraCancel = null;
            }
            this._cameraCancel = tweenCamera(
                this._camera,
                target,
                duration,
                (cam) => this._setCamera(cam),
                () => {
                    this._cameraCancel = null;
                    if (onDone) onDone();
                }
            );
        },
        _layoutSignature(level) {
            const box = this._layout.levelBoxes.get(level);
            const col = this.columns.find((c) => c.level === level);
            if (!box || !col) return "";
            const keys = (col.nodes || []).map((n) => n.key).join(",");
            const nums = [box.minX, box.minY, box.maxX, box.maxY].map((n) => Math.round(n));
            return `${nums.join(",")}|${col.parentKey || ""}|${keys}`;
        },
        _storeViewportFor(level, auto) {
            const cam = this._camera;
            this._viewports.set(level, {
                tx: cam.tx,
                ty: cam.ty,
                scale: cam.scale,
                auto: !!auto,
                viewportW: this._width,
                viewportH: this._height,
                layoutSig: this._layoutSignature(level),
            });
        },
        _storeCurrentViewport() {
            if (this._saveTimer) {
                clearTimeout(this._saveTimer);
                this._saveTimer = 0;
            }
            this._storeViewportFor(this.currentLevel, this._currentAuto);
        },
        _storeCurrentViewportThrottled() {
            if (this._saveTimer) return;
            this._saveTimer = setTimeout(() => {
                this._saveTimer = 0;
                this._storeViewportFor(this.currentLevel, this._currentAuto);
            }, VIEWPORT_SAVE_THROTTLE);
        },
        fitLevel(level = this.currentLevel, { animate = true } = {}) {
            if (!this._Konva || !this._stage) {
                this._queued.push(() => this.fitLevel(level, { animate }));
                return;
            }
            this._layout = computeLayout(this.columns);
            const target = fitCameraForLevel(this._layout, level, this._width, this._height);
            this._currentAuto = true;
            const duration = animate && !prefersReducedMotion() ? CAMERA_ANIM_MS : 0;
            this._animateCameraTo(target, duration, () => {
                this._storeViewportFor(level, true);
                console.debug("[book_explore] fitLevel", {
                    level,
                    scale: Number(this._camera.scale.toFixed(3)),
                    tx: Math.round(this._camera.tx),
                    ty: Math.round(this._camera.ty),
                });
            });
        },
        goToLevel(level, { restore = true } = {}) {
            if (!this._Konva || !this._stage) {
                this._queued.push(() => this.goToLevel(level, { restore }));
                return;
            }
            this._layout = computeLayout(this.columns);
            const sig = this._layoutSignature(level);
            const saved = restore ? this._viewports.get(level) : null;
            if (saved && (!saved.auto || saved.layoutSig === sig)) {
                this._currentAuto = !!saved.auto;
                const duration = prefersReducedMotion() ? 0 : CAMERA_ANIM_MS;
                this._animateCameraTo(
                    { tx: saved.tx, ty: saved.ty, scale: saved.scale },
                    duration,
                    () => this._storeViewportFor(level, saved.auto)
                );
            } else {
                this.fitLevel(level, { animate: true });
            }
            console.debug("[book_explore] goToLevel", { level, restored: !!(saved && (!saved.auto || saved.layoutSig === sig)) });
        },
        zoomBy(factor) {
            if (!this._Konva || !this._stage) {
                this._queued.push(() => this.zoomBy(factor));
                return;
            }
            const next = zoomAtPoint(
                this._camera,
                this._width / 2,
                this._height / 2,
                this._camera.scale * factor
            );
            this._currentAuto = false;
            this._setCamera(next);
            this._storeCurrentViewportThrottled();
        },
        panBy(dx, dy) {
            if (!this._Konva || !this._stage) return;
            this._currentAuto = false;
            this._setCamera(panCamera(this._camera, dx, dy));
            this._storeCurrentViewportThrottled();
        },
        getViewport(level) {
            if (level === undefined || level === null || level === this.currentLevel) {
                return {
                    tx: this._camera.tx,
                    ty: this._camera.ty,
                    scale: this._camera.scale,
                    auto: this._currentAuto,
                    viewportW: this._width,
                    viewportH: this._height,
                };
            }
            const saved = this._viewports.get(level);
            return saved ? { ...saved } : null;
        },
        _handleResize() {
            const root = this.$refs.rootRef;
            if (!root) return;
            const rect = root.getBoundingClientRect();
            const width = Math.max(1, Math.round(rect.width));
            const height = Math.max(1, Math.round(rect.height));
            if (width === this._width && height === this._height) return;
            const prevWidth = this._width;
            const prevHeight = this._height;
            this._width = width;
            this._height = height;
            if (!this._stage) return;
            this._stage.size({ width, height });
            const saved = this._viewports.get(this.currentLevel);
            if (this._currentAuto && saved && saved.auto) {
                this.fitLevel(this.currentLevel, { animate: false });
            } else {
                const center = screenToWorld(
                    { tx: this._camera.tx, ty: this._camera.ty, scale: this._camera.scale },
                    prevWidth / 2,
                    prevHeight / 2
                );
                this._setCamera({
                    scale: this._camera.scale,
                    tx: width / 2 - center.x * this._camera.scale,
                    ty: height / 2 - center.y * this._camera.scale,
                });
                this._storeCurrentViewport();
            }
        },
        _batchDraw() {
            if (!this._stage) return;
            if (this._edgeLayer) this._edgeLayer.batchDraw();
            if (this._nodeLayer) this._nodeLayer.batchDraw();
        },
        _localPoint(e) {
            const rect = this.$refs.rootRef.getBoundingClientRect();
            return { x: e.clientX - rect.left, y: e.clientY - rect.top };
        },
        _hitTargetAt(point) {
            if (!this._stage) return null;
            const shape = this._stage.getIntersection(point);
            if (!shape) return null;
            let cur = shape;
            let nodeKey = null;
            let action = null;
            while (cur && cur !== this._stage) {
                if (!nodeKey) {
                    const key = cur.getAttr ? cur.getAttr("nodeKey") : null;
                    if (key) nodeKey = key;
                }
                if (!action) {
                    const act = cur.getAttr ? cur.getAttr("exploreAction") : null;
                    if (act) action = act;
                }
                if (nodeKey && action) break;
                cur = cur.parent;
            }
            if (!nodeKey) return null;
            return { nodeKey, action };
        },
        _setCursor(cursor) {
            if (this.$refs.rootRef) this.$refs.rootRef.style.cursor = cursor;
        },
        _updateHoverVisuals() {
            if (!this._palette) return;
            for (const [key, rec] of this._records) {
                if (rec.bg && rec.node.type !== "placeholder") {
                    const hovered = key === this._hoverKey;
                    rec.bg.stroke(hovered ? this._palette.hoverStroke : rec.baseStroke);
                    rec.bg.strokeWidth(hovered ? 2 : 1);
                }
                if (rec.actions) {
                    for (const [actionKey, btn] of Object.entries(rec.actions)) {
                        if (!btn || !btn.circle) continue;
                        const active = key === this._hoverKey && actionKey === this._hoverAction;
                        btn.circle.fill(active ? this._palette.primary : btn.palette.actionBg);
                        btn.circle.stroke(active ? this._palette.primary : btn.palette.actionBorder);
                        btn.icon.fill(active ? "#ffffff" : btn.palette.textSecondary);
                    }
                }
            }
            this._batchDraw();
        },
        _hideHover() {
            if (this._hoverTimer) {
                clearTimeout(this._hoverTimer);
                this._hoverTimer = 0;
            }
            if (this._hoverKey || this._hoverAction) {
                this._hoverKey = null;
                this._hoverAction = null;
                this._updateHoverVisuals();
            }
            this.$emit("hover", null);
        },
        _handleHover(e) {
            if (this._activePointers.size > 0 || e.buttons) return;
            const point = this._localPoint(e);
            const target = this._hitTargetAt(point);
            let cursor = "default";
            let hoverKey = null;
            let hoverAction = null;
            if (target) {
                const rec = this._records.get(target.nodeKey);
                if (rec) {
                    if (target.action) {
                        cursor = "pointer";
                        hoverKey = target.nodeKey;
                        hoverAction = target.action;
                    } else if (rec.node.clickable !== false && rec.node.type !== "placeholder") {
                        cursor = "pointer";
                        hoverKey = target.nodeKey;
                    } else {
                        hoverKey = target.nodeKey;
                    }
                }
            }
            this._setCursor(cursor);
            if (hoverKey === this._hoverKey && hoverAction === this._hoverAction) return;
            if (this._hoverTimer) {
                clearTimeout(this._hoverTimer);
                this._hoverTimer = 0;
            }
            this._hoverKey = hoverKey;
            this._hoverAction = hoverAction;
            this._updateHoverVisuals();
            if (!hoverKey) {
                this.$emit("hover", null);
                return;
            }
            const clientX = e.clientX;
            const clientY = e.clientY;
            this._hoverTimer = setTimeout(() => {
                this._hoverTimer = 0;
                const rec = this._records.get(hoverKey);
                if (!rec) return;
                this.$emit("hover", {
                    nodeKey: hoverKey,
                    action: hoverAction,
                    node: rec.node,
                    x: clientX,
                    y: clientY,
                });
            }, HOVER_DELAY);
        },
        _bindPointerEvents() {
            const root = this.$refs.rootRef;
            this._onPointerDown = (e) => this._handlePointerDown(e);
            this._onPointerMove = (e) => this._handlePointerMove(e);
            this._onPointerUp = (e) => this._handlePointerUp(e);
            this._onPointerCancel = (e) => this._handlePointerCancel(e);
            this._onPointerLeave = () => {
                if (this._activePointers.size === 0) {
                    this._hideHover();
                    this._setCursor("default");
                }
            };
            this._onWheel = (e) => this._handleWheel(e);
            this._onDblClick = (e) => this._handleDblClick(e);
            root.addEventListener("pointerdown", this._onPointerDown);
            root.addEventListener("pointermove", this._onPointerMove);
            root.addEventListener("pointerup", this._onPointerUp);
            root.addEventListener("pointercancel", this._onPointerCancel);
            root.addEventListener("pointerleave", this._onPointerLeave);
            root.addEventListener("wheel", this._onWheel, { passive: false });
            root.addEventListener("dblclick", this._onDblClick);
        },
        _unbindPointerEvents() {
            const root = this.$refs.rootRef;
            if (!root || !this._onPointerDown) return;
            root.removeEventListener("pointerdown", this._onPointerDown);
            root.removeEventListener("pointermove", this._onPointerMove);
            root.removeEventListener("pointerup", this._onPointerUp);
            root.removeEventListener("pointercancel", this._onPointerCancel);
            root.removeEventListener("pointerleave", this._onPointerLeave);
            root.removeEventListener("wheel", this._onWheel);
            root.removeEventListener("dblclick", this._onDblClick);
        },
        _handlePointerDown(e) {
            if (!this._stage) return;
            if (e.pointerType === "mouse" && e.button === 2) return;
            this._hideHover();
            const point = this._localPoint(e);
            if (e.pointerType === "mouse" && e.button === 1) {
                const target = this._hitTargetAt(point);
                if (target && target.action) {
                    e.preventDefault();
                    this._emitAction(target, e);
                    return;
                }
                e.preventDefault();
            }
            try {
                this.$refs.rootRef.setPointerCapture(e.pointerId);
            } catch (err) {
                console.debug("[book_explore] setPointerCapture failed", err);
            }
            const pointer = {
                id: e.pointerId,
                x: point.x,
                y: point.y,
                startX: point.x,
                startY: point.y,
                button: e.button,
                pointerType: e.pointerType,
                moved: false,
                panning: false,
                lastX: point.x,
                lastY: point.y,
            };
            this._activePointers.set(e.pointerId, pointer);
            if (this._activePointers.size === 2) {
                const pts = [...this._activePointers.values()];
                const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
                this._pinch = {
                    dist: Math.max(dist, 1),
                    mid: { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 },
                    camera: { ...this._camera },
                };
                for (const p of pts) p.moved = true;
                return;
            }
            if (e.button === 1) {
                pointer.moved = true;
                pointer.panning = true;
                this._setCursor("grabbing");
            }
        },
        _handlePointerMove(e) {
            const pointer = this._activePointers.get(e.pointerId);
            if (!pointer) {
                if (e.pointerType === "mouse") this._handleHover(e);
                return;
            }
            const point = this._localPoint(e);
            pointer.x = point.x;
            pointer.y = point.y;
            if (this._activePointers.size >= 2 && this._pinch) {
                const pts = [...this._activePointers.values()];
                if (pts.length < 2) return;
                const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
                const mid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
                const center = this._pinch.mid;
                let next = zoomAtPoint(
                    this._pinch.camera,
                    center.x,
                    center.y,
                    this._pinch.camera.scale * (dist / this._pinch.dist)
                );
                next = panCamera(next, mid.x - center.x, mid.y - center.y);
                this._currentAuto = false;
                this._setCamera(next);
                this._storeCurrentViewportThrottled();
                return;
            }
            if (!pointer.panning) {
                if (pointer.moved) return;
                const dx = point.x - pointer.startX;
                const dy = point.y - pointer.startY;
                if (Math.hypot(dx, dy) <= DRAG_THRESHOLD) return;
                pointer.moved = true;
                pointer.panning = true;
                pointer.lastX = point.x;
                pointer.lastY = point.y;
                this._setCursor("grabbing");
                return;
            }
            const dx = pointer.x - pointer.lastX;
            const dy = pointer.y - pointer.lastY;
            pointer.lastX = pointer.x;
            pointer.lastY = pointer.y;
            if (!dx && !dy) return;
            this._currentAuto = false;
            this._setCamera(panCamera(this._camera, dx, dy));
            this._storeCurrentViewportThrottled();
        },
        _handlePointerUp(e) {
            const pointer = this._activePointers.get(e.pointerId);
            if (!pointer) return;
            const point = this._localPoint(e);
            this._activePointers.delete(e.pointerId);
            try {
                this.$refs.rootRef.releasePointerCapture(e.pointerId);
            } catch (err) {
                console.debug("[book_explore] releasePointerCapture failed", err);
            }
            if (this._activePointers.size < 2) this._pinch = null;
            if (this._activePointers.size === 1) {
                const remain = [...this._activePointers.values()][0];
                remain.moved = true;
                remain.panning = true;
                remain.lastX = remain.x;
                remain.lastY = remain.y;
                return;
            }
            if (this._activePointers.size > 0) return;
            if (!pointer.moved && e.button === 0) {
                this._handleTap(point, e);
            }
            if (pointer.panning || pointer.moved) {
                this._storeCurrentViewport();
            }
            this._setCursor("default");
        },
        _handlePointerCancel(e) {
            const pointer = this._activePointers.get(e.pointerId);
            if (!pointer) return;
            this._activePointers.delete(e.pointerId);
            if (this._activePointers.size < 2) this._pinch = null;
            if (pointer.panning || pointer.moved) this._storeCurrentViewport();
            this._setCursor("default");
        },
        _handleTap(point, e) {
            const target = this._hitTargetAt(point);
            if (!target) return;
            const rec = this._records.get(target.nodeKey);
            if (!rec) return;
            const node = rec.node;
            if (target.action) {
                this._emitAction(target, e);
                return;
            }
            if (node.type === "placeholder" || node.clickable === false) return;
            console.debug("[book_explore] node click", { key: node.key, type: node.type });
            this.$emit("node-click", { nodeKey: node.key, node });
        },
        _emitAction(target, e) {
            console.debug("[book_explore] action click", target);
            this.$emit("action-click", {
                nodeKey: target.nodeKey,
                action: target.action,
                clientX: e.clientX,
                clientY: e.clientY,
                ctrlKey: !!e.ctrlKey,
                metaKey: !!e.metaKey,
                shiftKey: !!e.shiftKey,
                button: e.button,
            });
        },
        _handleWheel(e) {
            if (!this._stage) return;
            e.preventDefault();
            this._hideHover();
            const point = this._localPoint(e);
            const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
            const next = zoomAtPoint(this._camera, point.x, point.y, this._camera.scale * factor);
            this._currentAuto = false;
            this._setCamera(next);
            this._storeCurrentViewportThrottled();
        },
        _handleDblClick(e) {
            if (!this._stage) return;
            const point = this._localPoint(e);
            const target = this._hitTargetAt(point);
            if (!target) {
                this.$emit("background-dblclick");
            }
        },
    },
};
</script>

<style scoped>
.explore-canvas {
    position: relative;
    flex: 1 1 auto;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    touch-action: none;
    user-select: none;
    -webkit-user-select: none;
}

.explore-stage {
    position: absolute;
    inset: 0;
}

.explore-canvas-loading {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    pointer-events: none;
}
</style>
