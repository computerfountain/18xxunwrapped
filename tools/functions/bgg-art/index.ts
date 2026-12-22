// Box art lookup for the title pages: returns BGG's main image URL for up to 20 game ids,
// from BGG's official XML API2 (token in the BGG_TOKEN function secret).
// GET ?ids=421,17405  ->  {"421":"https://cf.geekdo-images.com/...", ...}
// Called with the project's key when a title is added; the URLs are then kept in the workbook.
const json = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { "Content-Type": "application/json" } });
const decode = (s: string) => s.replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").trim();

Deno.serve(async (req) => {
  const ids = (new URL(req.url).searchParams.get("ids") || "").split(",").map((s) => s.trim()).filter((s) => /^\d{1,7}$/.test(s));
  if (!ids.length || ids.length > 20) return json({ error: "Give 1 to 20 numeric ids" }, 400);
  const token = Deno.env.get("BGG_TOKEN");
  if (!token) return json({ error: "BGG_TOKEN is not set" }, 500);
  const r = await fetch(`https://boardgamegeek.com/xmlapi2/thing?id=${ids.join(",")}`, {
    headers: { "Authorization": `Bearer ${token}`, "User-Agent": "18xxUnwrapped/1.0 (+https://18xxunwrapped.com)" },
  });
  if (!r.ok) return json({ error: `BGG answered ${r.status}` }, 502);
  const xml = await r.text(), out: Record<string, string> = {};
  for (const item of xml.match(/<item\b[\s\S]*?<\/item>/gi) || []) {
    const id = (item.match(/<item\b[^>]*\bid="(\d+)"/i) || [])[1];
    const img = decode((item.match(/<image>([\s\S]*?)<\/image>/i) || [])[1] || "");
    if (id && /^https:\/\/cf\.geekdo-images\.com\//.test(img)) out[id] = img;
  }
  return json(out);
});
