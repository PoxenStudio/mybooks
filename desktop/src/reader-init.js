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
})();
