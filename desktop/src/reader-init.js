// Injected by the Tauri shell into every frame of a reader window.
//
// MyReader's static export is built with NEXT_PUBLIC_APP_PLATFORM=web, so its
// own fullscreen shortcut is compiled out, and WebView2 has no browser UI to
// handle F11. Use the HTML5 Fullscreen API instead: on Windows Tauri/wry maps
// a fullscreen element to a native borderless window and restores it on exit;
// macOS/Linux leave the presentation to the system WebView.
//
// TEMPORARY SHIM: if MyReader starts handling web fullscreen itself, it can set
// window.__MYBOOKS_READER_OWNS_FULLSCREEN__ = true and this script backs off.
(function () {
  if (window.__mybooksReaderInit) return;
  window.__mybooksReaderInit = true;

  var isTop = window.top === window;
  var BUTTON_ATTR = "data-mybooks-fullscreen";
  var ICON_EXPAND =
    '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" ' +
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M4 9V4h5"/><path d="M15 4h5v5"/>' +
    '<path d="M20 15v5h-5"/><path d="M9 20H4v-5"/></svg>';
  var ICON_COMPRESS =
    '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" ' +
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M9 4v5H4"/><path d="M15 4v5h5"/>' +
    '<path d="M20 15h-5v5"/><path d="M4 15h5v5"/></svg>';

  function requestOrExit(doc) {
    try {
      var fsElement = doc.fullscreenElement || doc.webkitFullscreenElement;
      if (fsElement) {
        var exit = doc.exitFullscreen || doc.webkitExitFullscreen;
        if (!exit) return false;
        var exiting = exit.call(doc);
        if (exiting && exiting.catch) exiting.catch(function () {});
        return true;
      }
      var element = doc.documentElement;
      var request = element.requestFullscreen || element.webkitRequestFullscreen;
      if (!request) return false;
      var requesting = request.call(element);
      if (requesting && requesting.catch) {
        requesting.catch(function (err) {
          console.warn("[MyBooks] fullscreen request failed", err);
        });
      }
      return true;
    } catch (err) {
      console.warn("[MyBooks] fullscreen toggle failed", err);
      return false;
    }
  }

  function toggleFromFrame() {
    // Book iframes are same-origin srcdoc/blob documents. Driving the top
    // document synchronously keeps the keydown's transient activation.
    try {
      if (window.top.document) requestOrExit(window.top.document);
    } catch (err) {
      // Cross-origin/opaque-origin frame: fullscreen is not available there.
      console.warn("[MyBooks] cannot reach the top document for fullscreen", err);
    }
  }

  function isToggleKey(e) {
    if (e.ctrlKey || e.metaKey) return false;
    if (e.key === "F11") return !e.altKey && !e.shiftKey;
    return e.altKey && !e.shiftKey && e.key === "Enter";
  }

  // ---- fullscreen button in MyReader's reader header ----

  function isChinese() {
    var lang = "";
    if (typeof navigator !== "undefined") {
      lang = navigator.language || (navigator.languages && navigator.languages[0]) || "";
    }
    return /^zh/i.test(lang);
  }

  function buttonLabel(fullscreen) {
    if (isChinese()) return fullscreen ? "退出全屏 (F11)" : "全屏 (F11)";
    return fullscreen ? "Exit Fullscreen (F11)" : "Fullscreen (F11)";
  }

  function updateButton(button) {
    var fullscreen = !!(document.fullscreenElement || document.webkitFullscreenElement);
    button.innerHTML = fullscreen ? ICON_COMPRESS : ICON_EXPAND;
    var label = buttonLabel(fullscreen);
    button.title = label;
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-pressed", fullscreen ? "true" : "false");
  }

  function findHeaderTools() {
    return document.querySelector(".header-tools-end");
  }

  function attachButton(host) {
    var button = document.createElement("button");
    button.type = "button";
    button.setAttribute(BUTTON_ATTR, "1");
    // Match the ghost icon buttons MyReader renders next to the view menu.
    button.className = "btn btn-ghost h-8 min-h-8 w-8 p-0";
    button.style.flex = "0 0 auto";
    button.addEventListener("click", function (e) {
      e.preventDefault();
      e.stopPropagation();
      requestOrExit(document);
    });
    button.addEventListener("mousedown", function (e) {
      e.stopPropagation();
    });
    button.addEventListener("pointerdown", function (e) {
      e.stopPropagation();
    });
    updateButton(button);
    if (host.lastElementChild) host.insertBefore(button, host.lastElementChild);
    else host.appendChild(button);
  }

  function ensureButton() {
    if (!isTop) return;
    if (typeof document.querySelector !== "function") return;
    if (typeof document.createElement !== "function") return;
    var host = findHeaderTools();
    if (!host) return;
    var button = document.querySelector("[" + BUTTON_ATTR + "]");
    if (button) {
      if (button.parentElement === host) return;
      if (button.parentElement) button.parentElement.removeChild(button);
    }
    attachButton(host);
  }

  function refreshButton() {
    if (typeof document.querySelector !== "function") return;
    var button = document.querySelector("[" + BUTTON_ATTR + "]");
    if (button) updateButton(button);
  }

  function startButton() {
    ensureButton();
    if (typeof MutationObserver === "function" && document.documentElement) {
      // The header is React-rendered after hydration and can be replaced on
      // re-render; re-attach the button when it disappears.
      new MutationObserver(ensureButton).observe(document.documentElement, {
        childList: true,
        subtree: true,
      });
    }
  }

  window.addEventListener(
    "keydown",
    function (e) {
      if (!e.isTrusted) return;
      if (window.__MYBOOKS_READER_OWNS_FULLSCREEN__) return;
      if (!isToggleKey(e) || e.repeat) return;
      e.preventDefault();
      // The static MyReader build has no working F11 handler; own the key so
      // it cannot fall through to page handlers as well.
      e.stopImmediatePropagation();
      if (isTop) requestOrExit(document);
      else toggleFromFrame();
    },
    true,
  );

  if (isTop && typeof document.addEventListener === "function") {
    document.addEventListener("fullscreenchange", refreshButton);
    document.addEventListener("webkitfullscreenchange", refreshButton);
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", startButton);
    } else {
      startButton();
    }
  }
})();
