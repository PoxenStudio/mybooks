import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const sourcePath = path.join(root, "src", "utils", "routePath.js");
const source = fs.readFileSync(sourcePath, "utf8");
const mod = await import(
  "data:text/javascript;base64," + Buffer.from(source).toString("base64")
);

assert.equal(mod.normalizeRoutePath("/all/"), "/all");
assert.equal(mod.normalizeRoutePath("/all///"), "/all");
assert.equal(mod.normalizeRoutePath("/all"), "/all");
assert.equal(mod.normalizeRoutePath("/"), "/");
assert.equal(mod.normalizeRoutePath(""), "/");
assert.equal(mod.normalizeRoutePath("/tag/中文/"), "/tag/中文");

assert.equal(mod.normalizeRouteFullPath("/all/"), "/all");
assert.equal(mod.normalizeRouteFullPath("/all/?start=60&size=60"), "/all?start=60&size=60");
assert.equal(mod.normalizeRouteFullPath("/all?start=0"), "/all?start=0");
assert.equal(mod.normalizeRouteFullPath("/all/#top"), "/all#top");
assert.equal(mod.normalizeRouteFullPath("/tag/100%25/"), "/tag/100%25");
assert.equal(mod.normalizeRouteFullPath("/?x=1"), "/?x=1");

console.log("route-path tests passed");
