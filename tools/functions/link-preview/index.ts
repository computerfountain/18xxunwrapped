// Supabase Edge Function: link-preview
// Given {url}, fetches the page and returns its preview card details (title, description, image, site).
// Only signed-in users may call it (the platform checks the token; we also require the "authenticated" role),
// and it only fetches public web addresses, so it can't be used to reach private networks.
import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { parse } from "./parse.js";
import { bggId, parseThing } from "./bgg.js";

const ORIGINS = new Set(["https://18xxunwrapped.com", "https://www.18xxunwrapped.com"]);
const cors = (origin: string | null) => ({
  "Access-Control-Allow-Origin": origin && ORIGINS.has(origin) ? origin : "https://18xxunwrapped.com",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Vary": "Origin",
});
const json = (body: unknown, status: number, origin: string | null) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors(origin), "Content-Type": "application/json" } });

function role(req: Request): string | null {
  const t = (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  const p = t.split(".")[1];
  if (!p) return null;
  try { return JSON.parse(atob(p.replace(/-/g, "+").replace(/_/g, "/"))).role ?? null; } catch { return null; }
}

function privateV4(ip: string) {
  const o = ip.split(".").map(Number);
  if (o.length !== 4 || o.some((n) => isNaN(n))) return true;
  const [a, b] = o;
  return a === 0 || a === 10 || a === 127 || (a === 100 && b >= 64 && b <= 127) || (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 192 && b === 0) || (a === 198 && (b === 18 || b === 19)) || a >= 224;
}
function privateV6(ip: string) {
  const s = ip.toLowerCase();
  if (s === "::" || s === "::1") return true;
  const m = s.match(/::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (m) return privateV4(m[1]);
  return /^(fc|fd|fe8|fe9|fea|feb|ff)/.test(s);
}
async function publicHost(host: string): Promise<boolean> {
  const h = host.replace(/^\[|\]$/g, "").toLowerCase();
  if (!h || h === "localhost" || /\.(localhost|local|internal|lan|home|corp)$/.test(h)) return false;
  if (/^\d+\.\d+\.\d+\.\d+$/.test(h)) return !privateV4(h);
  if (h.includes(":")) return !privateV6(h);
  const found: string[] = [];
  for (const t of ["A", "AAAA"] as const) {
    try { found.push(...(await Deno.resolveDns(h, t))); } catch { /* no records of this type */ }
  }
  if (!found.length) return false;
  return found.every((ip) => (ip.includes(":") ? !privateV6(ip) : !privateV4(ip)));
}

async function fetchPage(start: string): Promise<{ url: string; html: string } | null> {
  let url = start;
  for (let hop = 0; hop < 5; hop++) {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol) || (u.port && !["80", "443"].includes(u.port))) return null;
    if (!(await publicHost(u.hostname))) return null;
    const r = await fetch(url, {
      redirect: "manual",
      signal: AbortSignal.timeout(6000),
      headers: {
        "User-Agent": "Mozilla/5.0 (compatible; 18xxUnwrappedPreview/1.0; +https://18xxunwrapped.com)",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.8",
      },
    });
    if (r.status >= 300 && r.status < 400 && r.headers.get("location")) {
      url = new URL(r.headers.get("location")!, url).href;
      await r.body?.cancel();
      continue;
    }
    if (!r.ok || !/html/i.test(r.headers.get("content-type") || "")) { await r.body?.cancel(); return null; }
    const reader = r.body!.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    while (size < 600_000) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      size += value.length;
      if (new TextDecoder().decode(value).toLowerCase().includes("</head>")) break;
    }
    await reader.cancel().catch(() => {});
    const buf = new Uint8Array(size);
    let o = 0;
    for (const c of chunks) { buf.set(c, o); o += c.length; }
    return { url, html: new TextDecoder().decode(buf) };
  }
  return null;
}

async function bggPreview(id: string, pageUrl: string) {
  const token = Deno.env.get("BGG_TOKEN");
  if (!token) return null;
  for (let attempt = 0; attempt < 2; attempt++) {
    const r = await fetch(`https://boardgamegeek.com/xmlapi2/thing?id=${id}`, {
      signal: AbortSignal.timeout(8000),
      headers: { "Authorization": `Bearer ${token}`, "User-Agent": "18xxUnwrapped/1.0 (+https://18xxunwrapped.com)" },
    });
    if (r.status === 202) { await r.body?.cancel(); await new Promise((s) => setTimeout(s, 1500)); continue; }
    if (!r.ok) { await r.body?.cancel(); return null; }
    return parseThing(await r.text(), pageUrl);
  }
  return null;
}

Deno.serve(async (req) => {
  const origin = req.headers.get("origin");
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors(origin) });
  if (req.method !== "POST") return json({ error: "POST only" }, 405, origin);
  if (role(req) !== "authenticated") return json({ error: "Sign in first" }, 401, origin);
  let url = "";
  try { url = String((await req.json()).url || ""); } catch { /* bad body */ }
  if (!/^https?:\/\//i.test(url) || url.length > 2000) return json({ error: "Not a web address" }, 400, origin);
  try {
    const id = bggId(url);
    if (id) {
      const b = await bggPreview(id, url);
      if (b) return json(b, 200, origin);
    }
    const page = await fetchPage(url);
    if (!page) return json({ error: "No preview" }, 422, origin);
    const p = parse(page.html, page.url);
    if (!p.title && !p.image) return json({ error: "No preview" }, 422, origin);
    return json(p, 200, origin);
  } catch {
    return json({ error: "No preview" }, 422, origin);
  }
});
