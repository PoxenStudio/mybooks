// Zero-dependency behavior test for desktop/src/reader-init.js.
// Usage: node reader-init.test.cjs <path-to-reader-init.js>
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const scriptPath = process.argv[2];
if (!scriptPath) {
  console.error("usage: node reader-init.test.cjs <reader-init.js>");
  process.exit(2);
}
const SCRIPT = fs.readFileSync(scriptPath, "utf8");

function makeDoc() {
  const doc = {
    fullscreenElement: null,
    webkitFullscreenElement: null,
    requestCalls: 0,
    exitCalls: 0,
  };
  doc.documentElement = {};
  doc.documentElement.requestFullscreen = function () {
    doc.requestCalls += 1;
    return Promise.resolve();
  };
  doc.exitFullscreen = function () {
    doc.exitCalls += 1;
    doc.fullscreenElement = null;
    return Promise.resolve();
  };
  return doc;
}

function makeWindow(doc, top) {
  const listeners = {};
  return {
    document: doc,
    top: top || undefined,
    location: { origin: "http://127.0.0.1:9100" },
    __listeners: listeners,
    addEventListener(type, fn) {
      (listeners[type] || (listeners[type] = [])).push(fn);
    },
  };
}

function run(win, doc) {
  const context = vm.createContext({
    window: win,
    document: doc,
    console: { warn: function () {} },
  });
  vm.runInContext(SCRIPT, context);
}

function key(win, init) {
  const event = {
    key: init.key || "",
    altKey: !!init.altKey,
    ctrlKey: !!init.ctrlKey,
    metaKey: !!init.metaKey,
    shiftKey: !!init.shiftKey,
    repeat: !!init.repeat,
    isTrusted: init.isTrusted !== false,
    preventDefault() {
      this.defaultPrevented = true;
    },
    stopImmediatePropagation() {
      this.stopped = true;
    },
  };
  for (const fn of win.__listeners.keydown || []) fn(event);
  return event;
}

// --- top window ---
const topDoc = makeDoc();
const topWin = makeWindow(topDoc);
topWin.top = topWin;
run(topWin, topDoc);

let ev = key(topWin, { key: "F11" });
assert.strictEqual(topDoc.requestCalls, 1, "F11 should request fullscreen");
assert.ok(ev.defaultPrevented && ev.stopped, "F11 should be consumed");

ev = key(topWin, { key: "F11", repeat: true });
assert.strictEqual(topDoc.requestCalls, 1, "key repeat should be ignored");

ev = key(topWin, { key: "F11", ctrlKey: true });
assert.strictEqual(topDoc.requestCalls, 1, "Ctrl+F11 should not toggle");
assert.ok(!ev.defaultPrevented && !ev.stopped, "Ctrl+F11 should pass through");

ev = key(topWin, { key: "Enter", altKey: true, shiftKey: true });
assert.strictEqual(topDoc.requestCalls, 1, "Shift+Alt+Enter should not toggle");

ev = key(topWin, { key: "Enter", altKey: true });
assert.strictEqual(topDoc.requestCalls, 2, "Alt+Enter should toggle");

ev = key(topWin, { key: "F11", isTrusted: false });
assert.strictEqual(topDoc.requestCalls, 2, "synthetic F11 should be ignored");
assert.ok(!ev.defaultPrevented && !ev.stopped, "synthetic F11 should pass through");

topDoc.fullscreenElement = topDoc.documentElement;
ev = key(topWin, { key: "F11" });
assert.strictEqual(topDoc.exitCalls, 1, "F11 while fullscreen should exit");

topWin.__MYBOOKS_READER_OWNS_FULLSCREEN__ = true;
ev = key(topWin, { key: "F11" });
assert.strictEqual(topDoc.requestCalls, 2, "opt-out marker should disable the shim");
delete topWin.__MYBOOKS_READER_OWNS_FULLSCREEN__;

// --- EPUB iframe: drives the top document synchronously ---
const frameDoc = makeDoc();
const frameWin = makeWindow(frameDoc, topWin);
run(frameWin, frameDoc);

topDoc.fullscreenElement = null;
ev = key(frameWin, { key: "F11" });
assert.strictEqual(topDoc.requestCalls, 3, "iframe F11 should fullscreen the top document");
assert.strictEqual(frameDoc.requestCalls, 0, "iframe itself should not request fullscreen");
assert.ok(ev.stopped, "iframe F11 should be consumed");

// --- cross-origin iframe: must not throw or toggle ---
const crossDoc = makeDoc();
const crossWin = makeWindow(crossDoc);
const crossTop = makeWindow(makeDoc());
Object.defineProperty(crossTop, "document", {
  get() {
    throw new Error("SecurityError");
  },
});
crossWin.top = crossTop;
run(crossWin, crossDoc);
key(crossWin, { key: "F11" }); // must not throw
assert.strictEqual(crossDoc.requestCalls, 0, "cross-origin iframe should not request fullscreen");

console.log("reader-init.test: ok");
