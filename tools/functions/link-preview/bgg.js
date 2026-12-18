// BoardGameGeek links: BGG's website blocks automated page fetches, so game cards come from
// BGG's official XML API2 (needs a free app token, stored as the BGG_TOKEN function secret).
import { decode } from "./parse.js";

export function bggId(urlString) {
  try {
    const u = new URL(urlString);
    if (!/^(www\.)?boardgamegeek\.com$/i.test(u.hostname)) return null;
    const m = u.pathname.match(/^\/(boardgame|boardgameexpansion|boardgameaccessory|boardgamedesigner|thing)\/(\d+)/i);
    return m && m[1].toLowerCase() !== "boardgamedesigner" ? m[2] : null;
  } catch { return null; }
}

export function parseThing(xml, pageUrl) {
  const item = (String(xml).match(/<item\b[\s\S]*?<\/item>/i) || [])[0];
  if (!item) return null;
  const val = (tag) => (item.match(new RegExp(`<${tag}\\b[^>]*\\bvalue="([^"]*)"`, "i")) || [])[1] || "";
  const name = (item.match(/<name\b[^>]*type="primary"[^>]*value="([^"]*)"/i) || item.match(/<name\b[^>]*value="([^"]*)"/i) || [])[1];
  if (!name) return null;
  const image = decode((item.match(/<image>([\s\S]*?)<\/image>/i) || item.match(/<thumbnail>([\s\S]*?)<\/thumbnail>/i) || [])[1] || "");
  const year = val("yearpublished");
  const minP = val("minplayers"), maxP = val("maxplayers");
  const minT = val("minplaytime"), maxT = val("maxplaytime") || val("playingtime");
  const players = minP && maxP && minP !== "0" ? (minP === maxP ? `${minP} players` : `${minP}–${maxP} players`) : "";
  const time = maxT && maxT !== "0" ? (minT && minT !== "0" && minT !== maxT ? `${minT}–${maxT} min` : `${maxT} min`) : "";
  return {
    url: pageUrl,
    title: (decode(name) + (year && year !== "0" ? ` (${year})` : "")).slice(0, 200),
    description: [players, time].filter(Boolean).join(" · "),
    image: /^https:\/\//.test(image) ? image : null,
    site: "BoardGameGeek",
    icon: "https://boardgamegeek.com/favicon.ico",
  };
}
