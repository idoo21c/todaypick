/**
 * 오늘의픽 (TodayPick) — Cloudflare Worker (Workers Static Assets + KV)
 *
 * 담당 범위
 *   - POST /api/visit : KST(Asia/Seoul) 날짜 기준 "금일 입장" 1명 증가 (같은 방문자는 하루 1번만)
 *   - GET  /api/visit : 현재 카운트 조회 (증가 없음)
 *   - 그 외 /api/*    : JSON 404
 *   - 나머지 경로      : Workers Static Assets(dist/)가 그대로 서빙
 *                        (wrangler.jsonc assets.run_worker_first: ["/api/*"] — 정적 자산 라우팅은 변경 없음)
 *
 * 저장 구조 (KV 바인딩 TODAYPICK_STATS)
 *   - visitor_stats_v1            : {"date":"YYYY-MM-DD","today":N,"total":N}
 *   - visitor_seen_v1:{date}:{h}  : 같은 날 이미 센 방문자 표시 (IP + User-Agent SHA-256 해시, TTL 48h)
 *
 * 중복 최소화
 *   1) HttpOnly 쿠키 tp_visit_day=YYYY-MM-DD — KST 자정에 만료되어 다음 날 다시 셀 수 있음
 *   2) KV seen 키 — 쿠키가 없는 요청(쿠키 차단·첫 방문)을 IP+UA 해시로 한 번 더 거름
 *   3) 브라우저 sessionStorage — 같은 탭에서 다시 POST하지 않고 GET만 호출 (assets/app.js)
 *
 * 실패 시: HTTP 5xx/4xx JSON을 돌려주고 프론트는 배지를 조용히 숨긴다.
 */

const VISIT_PATH = "/api/visit";
const STATS_KEY = "visitor_stats_v1";
const SEEN_KEY_PREFIX = "visitor_seen_v1:";
const VISITOR_COOKIE = "tp_visit_day";
const KST_TIME_ZONE = "Asia/Seoul";
const SEEN_TTL_SECONDS = 60 * 60 * 48;

// JS를 실행하는 크롤러·스크립트 클라이언트는 카운트하지 않는다 (실제 브라우저 방문자만 집계).
const BOT_UA_RE =
  /\b(bot|crawler|spider|crawling|slurp|curl|wget|python-requests|httpclient|axios|postman|go-http-client|facebookexternalhit|embedly|preview|monitor|uptime|pingdom)\b/i;

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store, no-cache, must-revalidate",
      "X-Content-Type-Options": "nosniff",
      ...extraHeaders,
    },
  });
}

/** KST 기준 연·월·일·시·분·초 (Intl은 Workers 런타임에 내장). */
function kstParts(date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: KST_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const map = {};
  for (const part of parts) map[part.type] = part.value;
  return map;
}

function kstDateKey(date = new Date()) {
  const p = kstParts(date);
  return `${p.year}-${p.month}-${p.day}`;
}

/** 지금부터 KST 다음 자정까지 남은 초 (쿠키 Max-Age). */
function secondsUntilKstMidnight(date = new Date()) {
  const p = kstParts(date);
  const elapsed = Number(p.hour) * 3600 + Number(p.minute) * 60 + Number(p.second);
  return Math.max(60, 86400 - elapsed);
}

function readCookie(request, name) {
  const raw = request.headers.get("Cookie") || "";
  for (const part of raw.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    if (part.slice(0, idx).trim() === name) {
      try {
        return decodeURIComponent(part.slice(idx + 1).trim());
      } catch {
        return part.slice(idx + 1).trim();
      }
    }
  }
  return "";
}

async function visitorFingerprint(request) {
  const ip = request.headers.get("CF-Connecting-IP") || "";
  const ua = request.headers.get("User-Agent") || "";
  const bytes = new TextEncoder().encode(`${ip}\n${ua}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest).slice(0, 16))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function toCount(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.trunc(n) : 0;
}

async function readStats(kv, today) {
  let stored = null;
  try {
    const raw = await kv.get(STATS_KEY);
    if (raw) stored = JSON.parse(raw);
  } catch {
    stored = null;
  }
  const total = stored ? toCount(stored.total) : 0;
  const todayCount = stored && stored.date === today ? toCount(stored.today) : 0;
  return { date: today, today: todayCount, total };
}

function visitCookie(today) {
  const maxAge = secondsUntilKstMidnight();
  return `${VISITOR_COOKIE}=${today}; Path=/; Max-Age=${maxAge}; SameSite=Lax; Secure; HttpOnly`;
}

async function handleVisit(request, env) {
  const kv = env && env.TODAYPICK_STATS;
  if (!kv) {
    return jsonResponse({ ok: false, error: "stats_unavailable" }, 503);
  }

  const method = request.method.toUpperCase();
  if (method !== "GET" && method !== "POST") {
    return jsonResponse({ ok: false, error: "method_not_allowed" }, 405, { Allow: "GET, POST" });
  }

  try {
    const today = kstDateKey(new Date());

    // GET: 현재 값만 조회 (증가 없음) — 캐시된 값이 돌아가지 않도록 no-store.
    if (method === "GET") {
      const stats = await readStats(kv, today);
      return jsonResponse({ ok: true, ...stats });
    }

    // POST: 방문자 1명 집계 시도.
    const userAgent = request.headers.get("User-Agent") || "";
    if (!userAgent || BOT_UA_RE.test(userAgent)) {
      const stats = await readStats(kv, today);
      return jsonResponse({ ok: true, counted: false, reason: "bot", ...stats });
    }

    // 1) 오늘 날짜 쿠키가 이미 있으면 중복 — KV 읽기/쓰기 없이 현재 값만 반환.
    const cookieDay = readCookie(request, VISITOR_COOKIE);
    if (cookieDay === today) {
      const stats = await readStats(kv, today);
      return jsonResponse({ ok: true, counted: false, reason: "cookie", ...stats });
    }

    // 2) 쿠키가 없으면 IP+UA 해시로 같은 날 이미 센 방문자인지 확인.
    const fingerprint = await visitorFingerprint(request);
    const seenKey = `${SEEN_KEY_PREFIX}${today}:${fingerprint}`;
    const alreadySeen = await kv.get(seenKey);
    if (alreadySeen) {
      const stats = await readStats(kv, today);
      return jsonResponse(
        { ok: true, counted: false, reason: "seen", ...stats },
        200,
        { "Set-Cookie": visitCookie(today) },
      );
    }

    // 3) 실제로 집계: 금일 +1, 누적 +1 — 한 JSON 키에 함께 저장.
    const stats = await readStats(kv, today);
    stats.today += 1;
    stats.total += 1;
    await kv.put(STATS_KEY, JSON.stringify(stats));
    await kv.put(seenKey, "1", { expirationTtl: SEEN_TTL_SECONDS });

    return jsonResponse({ ok: true, counted: true, ...stats }, 200, {
      "Set-Cookie": visitCookie(today),
    });
  } catch (error) {
    return jsonResponse({ ok: false, error: "stats_unavailable" }, 500);
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === VISIT_PATH || path === `${VISIT_PATH}/`) {
      return handleVisit(request, env);
    }
    if (path.startsWith("/api/")) {
      return jsonResponse({ ok: false, error: "not_found" }, 404);
    }
    // run_worker_first가 /api/*만 잡으므로 일반 요청은 여기까지 오지 않는다.
    // 설정이 바뀌어 워커로 들어오더라도 정적 자산은 그대로 서빙한다.
    if (env && env.ASSETS) {
      return env.ASSETS.fetch(request);
    }
    return new Response("Not Found", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  },
};
