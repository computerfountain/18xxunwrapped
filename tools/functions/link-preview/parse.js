// Reads a page's preview details (Open Graph / Twitter / plain HTML). No Deno or Node APIs, so it can be tested anywhere.
export function decode(s) {
  return String(s || "")
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(+d))
    .replace(/&(amp|lt|gt|quot|apos|nbsp);/g, (_, n) => ({ amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " })[n])
    .replace(/\s+/g, " ").trim();
}
function attrs(tag) {
  const out = {};
  for (const m of tag.matchAll(/([a-zA-Z_:.-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s"'>]+))/g)) out[m[1].toLowerCase()] = m[3] ?? m[4] ?? m[5] ?? "";
  return out;
}
export function parse(html, pageUrl) {
  const head = String(html).slice(0, 400000);
  const meta = {};
  for (const m of head.matchAll(/<meta\b[^>]*>/gi)) {
    const a = attrs(m[0]);
    const k = (a.property || a.name || a.itemprop || "").toLowerCase();
    if (k && a.content !== undefined && !(k in meta)) meta[k] = a.content;
  }
  let icon = null;
  for (const m of head.matchAll(/<link\b[^>]*>/gi)) {
    const a = attrs(m[0]);
    if (/\bicon\b/i.test(a.rel || "") && a.href) { icon = a.href; if (/apple-touch/i.test(a.rel)) break; }
  }
  const titleTag = (head.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1];
  const abs = (u) => { if (!u || !String(u).trim()) return null; try { const x = new URL(decode(u), pageUrl); return /^https?:$/.test(x.protocol) ? x.href : null; } catch { return null; } };
  const pick = (...ks) => { for (const k of ks) if (meta[k]) return decode(meta[k]); return ""; };
  const host = new URL(pageUrl).hostname.replace(/^www\./, "");
  const out = {
    url: pageUrl,
    title: (pick("og:title", "twitter:title") || decode(titleTag)).slice(0, 200),
    description: pick("og:description", "twitter:description", "description").slice(0, 300),
    image: abs(pick("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")) || null,
    site: (pick("og:site_name", "application-name") || host).slice(0, 80),
    icon: icon ? abs(icon) : abs("/favicon.ico"),
  };
  if (out.image && out.image.length > 1000) out.image = null;
  return out;
}
