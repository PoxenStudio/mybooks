// Zero-dependency behavior test for desktop/src/desktop-init.js.
// Usage: node desktop-init.test.cjs <path-to-desktop-init.js>
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const scriptPath = process.argv[2];
if (!scriptPath) {
  console.error("usage: node desktop-init.test.cjs <desktop-init.js>");
  process.exit(2);
}
const SCRIPT = fs.readFileSync(scriptPath, "utf8");

function makeEnv() {
  const opened = [];
  const pushes = [];
  const listeners = {};
  const loc = {
    protocol: "http:",
    origin: "http://127.0.0.1:8080",
    href: "http://127.0.0.1:8080/admin/books",
  };
  const doc = {
    readyState: "complete",
    body: null,
    addEventListener(type, fn) {
      (listeners[type] || (listeners[type] = [])).push(fn);
    },
    querySelector() {
      return null;
    },
    getElementById() {
      return null;
    },
  };
  const win = {
    location: loc,
    $nuxt: {
      $router: {
        push(target) {
          pushes.push(target);
          return Promise.resolve();
        },
      },
    },
    open(href, target) {
      opened.push({ href, target, args: Array.from(arguments) });
      return { marker: "native-window" };
    },
    addEventListener(type, fn) {
      (listeners["win:" + type] || (listeners["win:" + type] = [])).push(fn);
    },
  };
  const context = vm.createContext({
    window: win,
    document: doc,
    location: loc,
    history: { back() {}, forward() {} },
    URL,
    console: { log() {}, error() {}, warn() {} },
    Promise,
  });
  vm.runInContext(SCRIPT, context);
  return { win, doc, context, opened, pushes, listeners, loc };
}

function makeAnchor(href, target) {
  return {
    nodeType: 1,
    tagName: "A",
    parentNode: null,
    getAttribute(name) {
      if (name === "href") return href;
      if (name === "target") return target;
      return null;
    },
  };
}

function clickTarget(env, href, target = "_blank") {
  const event = {
    target: makeAnchor(href, target),
    defaultPrevented: false,
    stopped: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
    stopPropagation() {
      this.stopped = true;
    },
  };
  for (const fn of env.listeners.click || []) fn(event);
  return event;
}

// --- target="_blank" SPA links stay inside the SPA ---
let env = makeEnv();
let ev = clickTarget(env, "/book/5");
assert.ok(ev.defaultPrevented && ev.stopped, "SPA link should be intercepted");
assert.deepStrictEqual(env.pushes, ["/book/5"]);
assert.strictEqual(env.opened.length, 0);
assert.strictEqual(env.loc.href, "http://127.0.0.1:8080/admin/books");

// --- target="_blank" backend assets (admin books cover) must NOT navigate main window ---
// Leave the native anchor default so WebView2 fires new-window; Rust opens a
// preview window instead of replacing the main window with the raw image.
env = makeEnv();
ev = clickTarget(env, "/get/cover/5.jpg?t=1");
assert.ok(!ev.defaultPrevented, "cover link should reach native new-window handling");
assert.ok(!ev.stopped, "cover link should not be stopped");
assert.strictEqual(env.opened.length, 0, "click handler should not route cover via go()");
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.loc.href, "http://127.0.0.1:8080/admin/books");

// --- target="_blank" /api/ download links keep the legacy main-window navigation ---
// WebView2 handles Content-Disposition downloads without unloading the SPA; the
// only regression risk is opening a blank preview window for attachment URLs.
env = makeEnv();
ev = clickTarget(env, "/api/book/1.epub?variant=current");
assert.ok(ev.defaultPrevented && ev.stopped, "/api/ download should be handled by go()");
assert.strictEqual(env.opened.length, 0, "download should not open a preview window");
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.loc.href, "/api/book/1.epub?variant=current");

// --- target="_blank" reader link still goes through main-window navigation ---
// on_navigation in Rust turns /read/* into a reader window.
env = makeEnv();
ev = clickTarget(env, "/read/5?format=epub");
assert.ok(ev.defaultPrevented && ev.stopped, "reader link handled synchronously");
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.opened.length, 0);
assert.strictEqual(env.loc.href, "/read/5?format=epub");

// --- external target="_blank" is not intercepted ---
env = makeEnv();
ev = clickTarget(env, "https://example.com/page");
assert.ok(!ev.defaultPrevented && !ev.stopped);
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.opened.length, 0);

// --- window.open: backend asset -> native new window (Rust preview window) ---
env = makeEnv();
let result = env.win.open("/get/cover/5.jpg?t=1", "_blank", "noopener");
assert.deepStrictEqual(result, { marker: "native-window" });
assert.strictEqual(env.opened.length, 1);
assert.strictEqual(env.opened[0].href, "/get/cover/5.jpg?t=1");
assert.deepStrictEqual(env.opened[0].args, ["/get/cover/5.jpg?t=1", "_blank", "noopener"]);
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.loc.href, "http://127.0.0.1:8080/admin/books");

// default window.open target must also reach the native new-window path
env = makeEnv();
result = env.win.open("/get/cover/7.png");
assert.deepStrictEqual(result, { marker: "native-window" });
assert.strictEqual(env.opened.length, 1);
assert.deepStrictEqual(env.opened[0].args, ["/get/cover/7.png"]);
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.loc.href, "http://127.0.0.1:8080/admin/books");

// --- window.open: /api/ download keeps legacy full navigation (no preview window) ---
env = makeEnv();
result = env.win.open("/api/book/1.epub?variant=current");
assert.strictEqual(result, null);
assert.strictEqual(env.opened.length, 0);
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.loc.href, "/api/book/1.epub?variant=current");

// --- window.open: SPA route -> router push ---
env = makeEnv();
result = env.win.open("/admin/books");
assert.strictEqual(result, null);
assert.deepStrictEqual(env.pushes, ["/admin/books"]);
assert.strictEqual(env.opened.length, 0);

// --- window.open: reader path -> full navigation to let on_navigation catch it ---
env = makeEnv();
result = env.win.open("/read/5");
assert.strictEqual(result, null);
assert.strictEqual(env.loc.href, "/read/5");
assert.deepStrictEqual(env.pushes, []);
assert.strictEqual(env.opened.length, 0);

// --- window.open: external URL -> native open ---
env = makeEnv();
result = env.win.open("https://example.com/x", "_blank");
assert.deepStrictEqual(result, { marker: "native-window" });
assert.strictEqual(env.opened.length, 1);
assert.strictEqual(env.opened[0].href, "https://example.com/x");
assert.deepStrictEqual(env.pushes, []);

console.log("desktop-init.test: ok");
