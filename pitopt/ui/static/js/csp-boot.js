// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (c) 2026 Orebit (Ghozian Islam Karami)
// Synchronous CSP bootstrapper for optional single-host AI Chat.
// Runs before module scripts so baseline connect-src 'self' is always enforced
// unless the user explicitly enabled and approved one HTTPS or loopback origin.
(function () {
  "use strict";

  var BASE_CSP =
    "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; " +
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'";

  var origin = null;
  try {
    if (localStorage.getItem("pitopt.aiChat.enabled.v1") === "1") {
      var raw = String(localStorage.getItem("pitopt.aiChat.cspOrigin.v1") || "").trim();
      if (raw && !/[\s;,*'"\\]/.test(raw)) {
        var u = new URL(raw);
        var isHttps = u.protocol === "https:";
        var isLoopback = u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost");
        if (!u.username && !u.password && u.origin && u.origin !== "null" && u.origin === raw && (isHttps || isLoopback)) {
          origin = u.origin;
        }
      }
    }
  } catch (e) {
    origin = null;
  }

  try {
    Object.defineProperty(window, "__PITOPT_CSP_CHAT_ORIGIN__", {
      value: origin,
      writable: false,
      configurable: false,
      enumerable: true,
    });
  } catch (e) {
    window.__PITOPT_CSP_CHAT_ORIGIN__ = origin;
  }

  var csp = origin
    ? BASE_CSP.replace(/(\bconnect-src\s+[^;]*)/, function (m) { return m + " " + origin; })
    : BASE_CSP;
  var meta = document.createElement("meta");
  meta.httpEquiv = "Content-Security-Policy";
  meta.content = csp;
  document.head.appendChild(meta);
})();
