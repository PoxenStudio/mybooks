// 路由 path / fullPath 归一化：去掉路径末尾斜杠，保留查询串和 hash。
// 桌面端等 Tornado 直出前端的环境会把 /all 301 到 /all/，此时
// $route.fullPath 带尾斜杠，直接拼 /api 会请求到未注册的 /api/all/。

export function normalizeRoutePath(path) {
  const normalized = (path || "/").replace(/\/+$/, "");
  return normalized || "/";
}

export function normalizeRouteFullPath(fullPath) {
  const value = fullPath || "/";
  const index = value.search(/[?#]/);
  const path = index === -1 ? value : value.slice(0, index);
  const suffix = index === -1 ? "" : value.slice(index);
  return normalizeRoutePath(path) + suffix;
}
