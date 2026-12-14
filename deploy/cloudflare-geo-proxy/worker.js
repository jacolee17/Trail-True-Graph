/**
 * Trail-True-Graph Cloudflare Worker Geo Proxy
 *
 * Strict allowlist reverse proxy for overseas open-geospatial APIs:
 *   GET  /health                           -> health check
 *   GET  /osm/api/0.6/*                    -> https://api.openstreetmap.org/api/0.6/*
 *   GET  /dem/v1/elevation                 -> https://api.open-meteo.com/v1/elevation
 *   POST/GET /overpass/api/interpreter     -> https://overpass-api.de/api/interpreter
 *   POST/GET /overpass-coffee/api/interpreter -> https://overpass.private.coffee/api/interpreter
 *   GET  /nominatim/reverse                -> https://nominatim.openstreetmap.org/reverse
 *
 * Deployment:
 *   1. Create a Cloudflare Worker and paste this file.
 *   2. Add Secret/Variable `PROXY_KEY` (e.g. a 24+ char random string) in Worker Settings -> Variables.
 *   3. Bind a Custom Domain on your Cloudflare-managed zone (e.g. `geo-proxy.youlume.cn`).
 *   4. In server.env on Tencent Cloud set:
 *        TRAIL_GEO_PROXY_BASE=https://geo-proxy.youlume.cn
 *        TRAIL_GEO_PROXY_KEY=<same value as PROXY_KEY>
 */

const USER_AGENT = "TrailTrueGraph/2.0 (open geospatial outdoor route risk analyzer)";

const ROUTES = [
  {
    prefix: "/osm/api/0.6/",
    upstream: "https://api.openstreetmap.org/api/0.6/",
    methods: new Set(["GET"]),
  },
  {
    prefix: "/dem/v1/elevation",
    upstream: "https://api.open-meteo.com/v1/elevation",
    methods: new Set(["GET"]),
    exact: true,
  },
  {
    prefix: "/overpass/api/interpreter",
    upstream: "https://overpass-api.de/api/interpreter",
    methods: new Set(["GET", "POST"]),
    exact: true,
  },
  {
    prefix: "/overpass-coffee/api/interpreter",
    upstream: "https://overpass.private.coffee/api/interpreter",
    methods: new Set(["GET", "POST"]),
    exact: true,
  },
  {
    prefix: "/nominatim/reverse",
    upstream: "https://nominatim.openstreetmap.org/reverse",
    methods: new Set(["GET"]),
    exact: true,
  },
];

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/health") {
      return new Response(
        JSON.stringify({
          ok: true,
          service: "trail-true-graph-geo-proxy",
          auth_enabled: Boolean(env && env.PROXY_KEY),
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
        }
      );
    }

    const expectedKey = env && typeof env.PROXY_KEY === "string" ? env.PROXY_KEY.trim() : "";
    if (expectedKey) {
      const providedKey = (request.headers.get("X-Proxy-Key") || "").trim();
      if (!constantTimeEqual(providedKey, expectedKey)) {
        return new Response(JSON.stringify({ error: "FORBIDDEN" }), {
          status: 403,
          headers: { "Content-Type": "application/json; charset=utf-8" },
        });
      }
    }

    const matched = ROUTES.find((r) =>
      r.exact ? url.pathname === r.prefix : url.pathname.startsWith(r.prefix)
    );
    if (!matched) {
      return new Response(JSON.stringify({ error: "NOT_FOUND" }), {
        status: 404,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      });
    }

    if (!matched.methods.has(request.method.toUpperCase())) {
      return new Response(JSON.stringify({ error: "METHOD_NOT_ALLOWED" }), {
        status: 405,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      });
    }

    const suffix = matched.exact ? "" : url.pathname.slice(matched.prefix.length);
    const targetUrl = matched.upstream + suffix + url.search;

    const fwdHeaders = new Headers();
    fwdHeaders.set("User-Agent", USER_AGENT);
    const accept = request.headers.get("Accept");
    if (accept) fwdHeaders.set("Accept", accept);
    const contentType = request.headers.get("Content-Type");
    if (contentType && request.method.toUpperCase() === "POST") {
      fwdHeaders.set("Content-Type", contentType);
    }

    const init = {
      method: request.method,
      headers: fwdHeaders,
      redirect: "follow",
    };
    if (request.method.toUpperCase() === "POST") {
      init.body = await request.arrayBuffer();
    }

    const upstreamResp = await fetch(targetUrl, init);
    const outHeaders = new Headers();
    const ct = upstreamResp.headers.get("Content-Type");
    if (ct) outHeaders.set("Content-Type", ct);
    const retryAfter = upstreamResp.headers.get("Retry-After");
    if (retryAfter) outHeaders.set("Retry-After", retryAfter);
    outHeaders.set("Cache-Control", "no-store");
    outHeaders.set("X-Geo-Proxy-Upstream", new URL(targetUrl).hostname);

    return new Response(upstreamResp.body, {
      status: upstreamResp.status,
      statusText: upstreamResp.statusText,
      headers: outHeaders,
    });
  },
};
