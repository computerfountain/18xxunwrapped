"""Build the 18xx Unwrapped site from the score tracker workbook.

Usage (from the repo root):
  XU_PASS=... python3 tools/build.py site  path/to/18xx_Score_Tracker_NN.xlsx
  XU_PASS=... python3 tools/build.py photo G-003 path/to/board.jpg   # add/replace a board photo
  XU_PASS=... python3 tools/build.py player-photo Jake face.jpg       # add/replace a player's profile photo
  python3 tools/build.py tp-sql <xlsx>                                # SQL for every result's Train Points
  XU_PASS=... python3 tools/build.py zoom G-003 photo.jpg              # high-res copy for the zoom view (same crop as the game photo)
  XU_PASS=... python3 tools/build.py thumb G-003 crop.jpg             # optional tighter crop for the game log card
  XU_PASS=... python3 tools/build.py photos                           # list stored photo keys
  XU_PASS=... python3 tools/build.py supabase https://xyz.supabase.co PUBLIC_KEY   # switch on accounts and the board

The passcode is never stored. Board photos are kept encrypted in tools/assets.enc.
Output: index.html at the repo root (passcode gate + encrypted page).
"""
import os, sys, json, re, io, base64, datetime, colorsys, warnings
warnings.simplefilter("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ITER = 600000
# Divisions (Start Here roster, column B) left out of the Stylized view. The Excel view shows everything.
HIDE_DIVISIONS = {"Imaginary Team"}
# Games left off the site for now (they stay in the workbook). Remove an ID here and rebuild to show it again.
HIDE_GAMES = set()
EXCLUDE = set()  # filled from the workbook's Division column at build time
ASSETS = os.path.join(HERE, "assets.enc")


def pw():
    p = os.environ.get("XU_PASS")
    if not p:
        sys.exit("Set XU_PASS to the site passcode.")
    return p.encode()


def enc(plain: bytes, password: bytes):
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password)
    return salt, iv, AESGCM(key).encrypt(iv, plain, None)


def dec(salt, iv, ct, password: bytes):
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password)
    return AESGCM(key).decrypt(iv, ct, None)


def load_assets(password):
    if not os.path.exists(ASSETS):
        return {}
    d = json.load(open(ASSETS))
    b = base64.b64decode
    return json.loads(dec(b(d["s"]), b(d["v"]), b(d["c"]), password))


def save_assets(assets, password):
    s, v, c = enc(json.dumps(assets).encode(), password)
    e = lambda x: base64.b64encode(x).decode()
    json.dump({"s": e(s), "v": e(v), "c": e(c)}, open(ASSETS, "w"))


def avatar_uri(path, size=320):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    w, h = im.size; m = min(w, h)
    im = im.crop(((w - m) // 2, max(0, (h - m) // 3), (w - m) // 2 + m, max(0, (h - m) // 3) + m)).resize((size, size))
    b = io.BytesIO(); im.save(b, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def photo_uri(path, w=1100):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((w, w))
    b = io.BytesIO(); im.save(b, "JPEG", quality=72)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def store_zoom(gid, path, assets):
    """Save a high-resolution copy of a board photo for the zoom view, as its own encrypted file in z/.
    The file is encrypted with a random key kept in assets.enc (and handed to the page inside its
    encrypted data), so it loads only when someone zooms and a passcode change doesn't affect it.
    Crop the source exactly like the stored game photo so the two line up."""
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((2600, 2600))
    b = io.BytesIO(); im.save(b, "JPEG", quality=82)
    k = assets.get("config:zoomkey")
    if not k:
        k = base64.b64encode(os.urandom(32)).decode(); assets["config:zoomkey"] = k
    name = assets.get("zoom:" + gid) or os.urandom(8).hex()
    iv = os.urandom(12)
    ct = AESGCM(base64.b64decode(k)).encrypt(iv, b.getvalue(), None)
    os.makedirs(os.path.join(ROOT, "z"), exist_ok=True)
    with open(os.path.join(ROOT, "z", name + ".bin"), "wb") as f:
        f.write(iv + ct)
    assets["zoom:" + gid] = name
    return name, im.size, len(iv + ct)


# ---------------------------------------------------------------- data
def iso(x):
    return x.strftime("%Y-%m-%d") if isinstance(x, (datetime.datetime, datetime.date)) else x


def site_data(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    G, R, L, A = wb["Games"], wb["Results"], wb["Leaderboard"], wb["Achievements"]
    SH0 = wb["Start Here"]
    # A player can be in several divisions: "Strathern St Team; Norwich Ave Team" (separated by ; or ,)
    divlist = {SH0.cell(r, 1).value: [d.strip() for d in re.split(r"[;,]", str(SH0.cell(r, 2).value or "")) if d.strip()]
               for r in range(11, 31) if SH0.cell(r, 1).value}
    division = {n: " & ".join(ds) for n, ds in divlist.items()}
    EXCLUDE.clear()
    EXCLUDE.update(n for n, ds in divlist.items() if ds and all(d in HIDE_DIVISIONS for d in ds))
    # Results columns are found by header so column inserts don't break the build.
    hdr = {str(R.cell(4, c).value).strip(): c for c in range(1, R.max_column + 1) if R.cell(4, c).value}
    col = lambda name: hdr[name]
    games = {}
    for r in range(5, 205):
        gid = G.cell(r, 3).value
        if not gid:
            continue
        games[gid] = dict(id=gid, season=G.cell(r, 2).value, date=iso(G.cell(r, 4).value), title=G.cell(r, 5).value,
                          complete=G.cell(r, 6).value == "Yes", capital=G.cell(r, 12).value, results=[])
    for r in range(5, 1000):
        gid, pl = R.cell(r, 1).value, R.cell(r, col("Player")).value
        if not gid or not pl or gid not in games:
            continue
        v = lambda n: R.cell(r, col(n)).value
        if v("Counted?") != "Yes":
            continue
        games[gid]["results"].append(dict(player=pl, worth=v("Final Net Worth"), place=v("Place"),
                                          growth=round(v("Growth Number") or 0, 2), pct=round(v("% of Winner") or 0, 4),
                                          before=round(v("Rating Before") or 0, 1), change=round(v("Rating Change") or 0, 1),
                                          after=round(v("Rating After") or 0, 1)))
    G2 = [g for g in games.values() if g["complete"] and g["results"] and any(x["player"] not in EXCLUDE for x in g["results"])]
    for g in G2:
        g["results"].sort(key=lambda x: x["place"])
    players = []
    for r in range(5, 100):
        n = L.cell(r, 2).value
        if not n:
            continue
        if n in EXCLUDE:
            continue
        v = lambda c: L.cell(r, c).value
        players.append(dict(name=n, division=division.get(n, ""), divisions=[d for d in divlist.get(n, []) if d not in HIDE_DIVISIONS], elo=v(3), peak=v(4), low=v(5), games=v(6), wins=v(7), winrate=v(8), mostwon=v(9),
                            lifetime=v(10), avgworth=v(11), avgplace=v(12), avgpct=v(13), avggrowth=v(14)))
    players = [p for p in players if p["games"]]
    players.sort(key=lambda p: -p["elo"])
    for i, p in enumerate(players):
        p["rank"] = i + 1
        for k in ("elo", "peak", "low", "avggrowth", "avgpct", "avgplace", "winrate"):
            p[k] = round(p[k], 3) if isinstance(p[k], (int, float)) else p[k]
    ach = []
    first = next(r for r in range(1, 200) if A.cell(r, 1).value == "Icon" and A.cell(r, 2).value == "Achievement") + 1
    for r in range(first, 300):
        nm = A.cell(r, 2).value
        if not nm:
            break
        earners = [x.strip() for x in (A.cell(r, 8).value or "").split(",") if x.strip() and x.strip() not in EXCLUDE]
        ach.append(dict(icon=A.cell(r, 1).value, name=nm, desc=A.cell(r, 3).value, tier=A.cell(r, 4).value,
                        points=A.cell(r, 5).value, earners=earners))
    for p in players:
        mine = [a for a in ach if p["name"] in a["earners"]]
        p["achPts"] = sum(a["points"] or 0 for a in mine)
        p["achCount"] = len(mine)
        p["rarest"] = min(mine, key=lambda a: len(a["earners"]))["name"] if mine else None
    GS, SH = wb["Game Setup"], wb["Start Here"]
    titles, bgg, bggart = {}, {}, {}
    hdr = {str(GS.cell(4, c).value or "").strip().lower(): c for c in range(1, 20)}
    bcol, acol = hdr.get("boardgamegeek link"), hdr.get("boardgamegeek box art")
    for r in range(5, 400):
        t, n = GS.cell(r, 1).value, GS.cell(r, 2).value
        if t:
            titles.setdefault(t, [])
            u = str(GS.cell(r, bcol).value or "").strip() if bcol else ""
            if u.startswith("https://boardgamegeek.com/") and t not in bgg:
                bgg[t] = u
            art = str(GS.cell(r, acol).value or "").strip() if acol else ""
            if art.startswith("https://cf.geekdo-images.com/") and t not in bggart:
                bggart[t] = art
            if isinstance(n, (int, float)):
                titles[t].append(int(n))
    roster = [SH.cell(r, 1).value for r in range(11, 31) if SH.cell(r, 1).value and SH.cell(r, 1).value not in EXCLUDE]
    next_id = max([int(m.group(1)) for i in games for m in [re.match(r"G-(\d+)$", str(i))] if m] or [0]) + 1
    today = datetime.date.today()
    own = {p["divisions"][0] for p in players if len(p["divisions"]) == 1}
    shown_divs = sorted({d for p in players for d in p["divisions"]} & own)
    for p in players:  # a division with only shared members (e.g. while its games are hidden) stays off the site
        p["divisions"] = [d for d in p["divisions"] if d in shown_divs]
        p["division"] = " & ".join(p["divisions"])
    return dict(titles=titles, bgg=bgg, bggArt=bggart, roster=roster, divisions=shown_divs, nextId=f"G-{next_id:03d}", players=players, games=G2, achievements=ach, nAch=len(ach),
                totalPts=sum(a["points"] or 0 for a in ach), updated=f"{today:%Y-%m-%d}")


# ---------------------------------------------------------------- excel view (night theme)
def night_css(css):
    def hx(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    def tohex(t): return "#" + "".join(f"{max(0, min(255, round(x * 255))):02x}" for x in t)
    def lum(t):
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = map(f, t); return 0.2126 * r + 0.7152 * g + 0.0722 * b
    def con(a, b):
        la, lb = sorted([lum(a), lum(b)], reverse=True); return (la + 0.05) / (lb + 0.05)
    BG, FG = hx("#15171e"), hx("#d9dce4")
    out = []
    for m in re.finditer(r"\.xlv \.(c\d+)\{([^}]*)\}", css):
        name, body = m.groups()
        props = dict(p.split(":", 1) for p in body.split(";") if p)
        bg = BG
        if "background" in props:
            r, g, b = hx(props["background"]); H, Lq, S = colorsys.rgb_to_hls(r, g, b)
            bg = colorsys.hls_to_rgb(H, 0.11 + (1 - Lq) * 0.35, min(S, 0.45)) if Lq > 0.45 else (r, g, b)
            props["background"] = tohex(bg)
        t = FG
        if "color" in props:
            r, g, b = hx(props["color"]); H, Lq, S = colorsys.rgb_to_hls(r, g, b); t = (r, g, b)
            if Lq < 0.55:
                t = colorsys.hls_to_rgb(H, min(0.88, 0.72 + Lq * 0.25), min(S, 0.75))
            L2 = colorsys.rgb_to_hls(*t)[1]
            while con(t, bg) < 4.5 and L2 < 0.95:
                L2 += 0.04; t = colorsys.hls_to_rgb(H, L2, min(S, 0.75))
        if con(t, bg) < 4.5:
            t = hx("#f4f5f8") if lum(bg) < 0.3 else hx("#14161f")
        props["color"] = tohex(t)
        out.append(f".xlv .{name}{{{';'.join(k + ':' + v for k, v in props.items())}}}")
    return "".join(out)


def tp_sql(xlsx):
    """SQL that writes every counted result's Train Points (10% of net worth, rounded) to points_ledger,
    plus each player's one-time 1,000 TP starting bonus.
    Keyed by game and player, so running it again only changes rows whose result changed."""
    import openpyxl
    R = openpyxl.load_workbook(xlsx, data_only=True)["Results"]
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    rows = []
    for r in range(5, 1000):
        g, title, p, w, ok = (R.cell(r, c).value for c in (1, 4, 5, 6, 16))
        if g and p and w is not None and str(ok).strip().lower() == "yes":
            tp = int(float(w) * 0.1 + 0.5)
            rows.append(f"({q(p)}, {tp}, {q(str(g) + ' · ' + str(title).split(':')[0])}, {q('game:' + str(g) + ':' + str(p))})")
    if not rows:
        return "-- no counted results"
    # every player starts with a 1,000 TP bonus (once each)
    players = sorted({r.split("'")[1] for r in rows})
    rows += [f"({q(p)}, 1000, 'Starting bonus', {q('start:' + p)})" for p in players]
    return ("insert into public.points_ledger (player, delta, reason, ref) values\n  " + ",\n  ".join(rows) +
            "\non conflict (ref) do update set delta = excluded.delta, reason = excluded.reason;")


def build_site(xlsx):
    password = pw()
    import xl2html, tempfile, shutil, openpyxl
    G = openpyxl.load_workbook(xlsx, data_only=True)["Games"]
    all_ids = [str(G.cell(r, 3).value) for r in range(5, 205) if G.cell(r, 3).value]
    hidden = sorted(HIDE_GAMES & set(all_ids))
    tmpdir = None
    if hidden:  # build from a recalculated copy without those games, so Elo, records and achievements match
        from add_game import without_games
        tmpdir = tempfile.mkdtemp()
        copy = os.path.join(tmpdir, "site.xlsx")
        without_games(xlsx, set(hidden), copy)
        xlsx = copy
    data = site_data(xlsx)
    nums = [int(m.group(1)) for i in all_ids for m in [re.match(r"G-(\d+)$", i)] if m]
    data["nextId"] = f"G-{(max(nums) + 1 if nums else 1):03d}"
    _a = load_assets(password)
    data["zoom"] = {g["id"]: "z/" + _a["zoom:" + g["id"]] + ".bin" for g in data["games"] if "zoom:" + g["id"] in _a}
    data["zk"] = _a.get("config:zoomkey", "") if data["zoom"] else ""
    from ach_history import unlocks  # dated achievement unlocks (cached in tools/ach_history.json, not committed)
    shown = {g["id"] for g in data["games"]}
    data["unlocks"] = [u for u in unlocks(xlsx) if u["player"] not in EXCLUDE and u["game"] in shown]
    sheets, css = xl2html.convert(xlsx)
    assets = load_assets(password)
    imgs = {g["id"]: assets[g["id"]] for g in data["games"] if g["id"] in assets}
    thumbs = {g["id"]: assets["thumb:" + g["id"]] for g in data["games"] if "thumb:" + g["id"] in assets}
    data["world"] = json.load(open(os.path.join(HERE, "world.json")))
    data["photos"] = {k[7:]: v for k, v in assets.items() if k.startswith("player:") and k[7:] in {p["name"] for p in data["players"]}}
    if assets.get("config:supabase"):  # project address and public key, kept inside the encrypted page
        data["sb"] = json.loads(assets["config:supabase"])
    t = open(os.path.join(HERE, "template.html")).read()
    page = (t.replace("__DATA__", json.dumps(data, ensure_ascii=False, default=str))
             .replace("__IMGS__", json.dumps(imgs)).replace("__THUMBS__", json.dumps(thumbs))
             .replace("__XLCSS__", night_css(css))
             .replace("__XLDATA__", json.dumps([{"n": x["name"], "t": x["tab"], "h": x["html"]} for x in sheets]).replace("</", "<\\/")))
    assert page.startswith("<!DOCTYPE html>") and "__" not in re.sub(r"__[a-z]", "", page[:0])
    salt, iv, ct = enc(page.encode(), password)
    e = lambda x: base64.b64encode(x).decode()
    gate = open(os.path.join(HERE, "gate.html")).read().replace("__D__", f'{{s:"{e(salt)}",v:"{e(iv)}",c:"{e(ct)}",n:{ITER}}}')
    open(os.path.join(ROOT, "index.html"), "w").write(gate)
    # round-trip check
    assert dec(salt, iv, ct, password).decode() == page
    if tmpdir:
        shutil.rmtree(tmpdir, ignore_errors=True)
    print(f"built index.html{' (hidden: ' + ', '.join(hidden) + ')' if hidden else ''}: {len(gate):,} bytes | players {len(data['players'])} | games {len(data['games'])} | "
          f"achievements {len(data['achievements'])} | sheets {len(sheets)} | photos {sorted(imgs)}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["site"] and len(a) == 2:
        build_site(a[1])
    elif a[:1] == ["photo"] and len(a) == 3:
        p = pw(); assets = load_assets(p); assets[a[1]] = photo_uri(a[2]); save_assets(assets, p)
        print("stored photo for", a[1], "| now:", sorted(assets))
    elif a[:1] == ["tp-sql"] and len(a) == 2:
        print(tp_sql(a[1]))
    elif a[:1] == ["zoom"] and len(a) == 3:
        p = pw(); assets = load_assets(p); name, size, n = store_zoom(a[1], a[2], assets); save_assets(assets, p)
        print(f"stored zoom copy for {a[1]}: z/{name}.bin, {size[0]}x{size[1]}, {n:,} bytes")
    elif a[:1] == ["thumb"] and len(a) == 3:
        p = pw(); assets = load_assets(p); assets["thumb:" + a[1]] = photo_uri(a[2], 900); save_assets(assets, p)
        print("stored game log thumbnail for", a[1])
    elif a[:1] == ["player-photo"] and len(a) == 3:
        p = pw(); assets = load_assets(p); assets["player:" + a[1]] = avatar_uri(a[2]); save_assets(assets, p)
        print("stored profile photo for", a[1])
    elif a[:1] == ["supabase"] and len(a) == 3:
        p = pw(); assets = load_assets(p)
        assets["config:supabase"] = json.dumps({"url": a[1].rstrip("/"), "key": a[2]}); save_assets(assets, p)
        print("stored Supabase project", a[1])
    elif a[:1] == ["supabase-off"]:
        p = pw(); assets = load_assets(p); assets.pop("config:supabase", None); save_assets(assets, p)
        print("removed the Supabase settings; accounts and the board are switched off")
    elif a[:1] == ["photos"]:
        print(sorted(load_assets(pw())))
    else:
        print(__doc__)
