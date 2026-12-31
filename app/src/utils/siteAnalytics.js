const CONTAINER_ID = "mybooks-site-analytics";
const MAX_SCRIPTS = 10;
const ALLOWED_SCRIPT_TYPES = new Set([
  "",
  "text/javascript",
  "application/javascript",
  "application/ecmascript",
  "text/ecmascript",
  "module",
]);

let lastAppliedSignature = null;

function normalizeConfig(config) {
  if (!config || typeof config !== "object") {
    return { enabled: false, code: "" };
  }
  return {
    enabled: !!config.enabled,
    code: typeof config.code === "string" ? config.code : "",
  };
}

function isAllowedScriptSrc(src) {
  const value = String(src || "").trim();
  if (!value) return false;
  if (value.startsWith("/") || value.startsWith("//")) return true;
  try {
    const parsed = new URL(value, window.location.href);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (e) {
    return false;
  }
}

function buildScriptElement(source) {
  const type = String(source.getAttribute("type") || "").trim().toLowerCase();
  if (!ALLOWED_SCRIPT_TYPES.has(type)) return null;
  const src = source.getAttribute("src");
  if (src && !isAllowedScriptSrc(src)) return null;

  const script = document.createElement("script");
  if (type) script.setAttribute("type", type);
  if (src) {
    script.src = src;
    script.async = source.hasAttribute("async");
  }
  for (const attr of ["crossorigin", "integrity", "referrerpolicy"]) {
    if (source.hasAttribute(attr)) {
      script.setAttribute(attr, source.getAttribute(attr));
    }
  }
  for (const attr of Array.from(source.attributes)) {
    if (attr.name.toLowerCase().startsWith("data-")) {
      script.setAttribute(attr.name, attr.value);
    }
  }
  if (!src) {
    const inlineCode = source.textContent || "";
    if (!inlineCode.trim()) return null;
    script.textContent = inlineCode;
  }
  return script;
}

export function applySiteAnalytics(rawConfig) {
  if (typeof document === "undefined" || !document.body) return;
  const config = normalizeConfig(rawConfig);
  const code = config.enabled ? config.code.trim() : "";
  const signature = config.enabled ? code : "";
  if (signature === lastAppliedSignature) return;
  lastAppliedSignature = signature;

  const existing = document.getElementById(CONTAINER_ID);
  if (existing) existing.remove();
  if (!code) return;

  const parsed = new DOMParser().parseFromString(code, "text/html");
  const sources = Array.from(parsed.querySelectorAll("script")).slice(
    0,
    MAX_SCRIPTS,
  );
  if (!sources.length) return;

  const container = document.createElement("div");
  container.id = CONTAINER_ID;
  container.hidden = true;
  container.setAttribute("aria-hidden", "true");
  container.style.display = "none";
  document.body.appendChild(container);

  sources.forEach((source) => {
    const script = buildScriptElement(source);
    if (script) container.appendChild(script);
  });
}
