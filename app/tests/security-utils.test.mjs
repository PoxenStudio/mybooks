import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const sourcePath = path.join(root, "src", "utils", "security.js");
const source = fs.readFileSync(sourcePath, "utf8");
const mod = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

Object.defineProperty(globalThis, "navigator", {
    value: {
        userAgent: "Mozilla/5.0 (X11; Linux x86_64) Chrome/120.0.0.0 Safari/537.36",
        platform: "Linux x86_64",
        language: "zh-CN",
    },
    configurable: true,
});
Object.defineProperty(globalThis, "screen", {
    value: { width: 1920, height: 1080 },
    configurable: true,
});

const fp = mod.computeFingerprint();
assert.match(fp, /^v1:[0-9a-f]{32}$/);
assert.equal(fp, mod.computeFingerprint());
Object.defineProperty(globalThis, "screen", {
    value: { width: 412, height: 915 },
    configurable: true,
});
Object.defineProperty(globalThis, "window", {
    value: { devicePixelRatio: 3, location: { origin: "http://localhost" } },
    configurable: true,
});
assert.equal(fp, mod.computeFingerprint());
assert.equal(mod.isValidFp(fp), true);
assert.equal(mod.isValidFp("v1:short"), false);
assert.equal(mod.browserFamily("Mozilla/5.0 Firefox/120.0"), "firefox");
assert.equal(mod.browserFamily("Mozilla/5.0 Chrome/120.0 Safari/537.36"), "chrome");
assert.equal(mod.browserFamily("Mozilla/5.0 Edg/120.0 Chrome/120.0"), "edge");
assert.equal(source.includes("crypto.subtle"), false);

assert.equal(mod.safeNext("/read/1?x=1"), "/read/1?x=1");
for (const bad of ["https://evil.example/x", "//evil.example/x", "/\\evil", "/a\nb"]) {
    assert.equal(mod.safeNext(bad), "/");
}
assert.equal(mod.decodeNextB64(mod.encodeNextB64("/read/2?from=home")), "/read/2?from=home");

console.log("security-utils tests passed");
