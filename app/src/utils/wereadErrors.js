const ERROR_KEYS = {
  "weread.disabled": "annotations.errors.wereadDisabled",
  "sync.disabled": "annotations.errors.syncDisabled",
  "weread.not_configured": "annotations.errors.notConfigured",
  "weread.invalid_key": "annotations.errors.invalidKey",
  "weread.auth_failed": "annotations.errors.authFailed",
  "weread.rate_limited": "annotations.errors.rateLimited",
  "weread.upstream_timeout": "annotations.errors.upstreamTimeout",
  "weread.upstream_error": "annotations.errors.upstreamError",
  "weread.invalid_response": "annotations.errors.invalidResponse",
  "weread.cursor_stalled": "annotations.errors.cursorStalled",
  "weread.no_item": "annotations.errors.noItem",
  "weread.match_required": "annotations.errors.matchRequired",
  "weread.session_expired": "annotations.errors.sessionExpired",
  "weread.busy": "annotations.errors.busy",
  "weread.nothing_to_import": "annotations.errors.nothingToImport",
  "weread.too_many_notes": "annotations.errors.tooManyNotes",
  "weread.timeout": "annotations.errors.timeout",
  "book.no_epub": "annotations.errors.noEpub",
  "params.book.invalid": "annotations.errors.bookInvalid",
  "params.invalid": "annotations.errors.paramsInvalid",
  "annotations.no_notes": "annotations.errors.noNotes",
  "annotations.too_many": "annotations.errors.tooManyExport",
  "sync.import.failed": "annotations.errors.syncImportFailed",
  "sync.failed": "annotations.errors.syncFailed",
  "user.need_login": "annotations.errors.needLogin",
};

export function errorText(vm, rsp, fallbackKey = "annotations.errors.generic") {
  const code = rsp && rsp.err;
  const key = code && ERROR_KEYS[code];
  if (key && vm.$te && vm.$te(key)) {
    return vm.$t(key);
  }
  if (rsp && rsp.msg) {
    return rsp.msg;
  }
  return vm.$t(fallbackKey);
}
