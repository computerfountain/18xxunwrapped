"""Work out when each achievement was unlocked, for the site's achievement timeline.

The workbook only records who holds each achievement now. This replays the league one game at a time:
for the k-th completed game (in Games-sheet order) it marks every later game "not complete", recalculates
a scratch copy in LibreOffice and reads the Achievements earners. The first game after which a player
holds an achievement is when they unlocked it.

Results are cached in tools/ach_history.json, keyed by a fingerprint of each game prefix, so a build only
recalculates prefixes that are new or changed.

Usage: python3 ach_history.py WORKBOOK.xlsx      (prints the unlock list; build.py calls unlocks())
"""
import os, sys, json, glob, shutil, hashlib, zipfile, tempfile, subprocess, warnings

import openpyxl
from lxml import etree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from add_game import sheet_parts, set_cell  # noqa: E402

CACHE = os.path.join(HERE, "ach_history.json")
warnings.filterwarnings("ignore")


def _recalc_script():
    if os.environ.get("XLSX_RECALC"):
        return os.environ["XLSX_RECALC"]
    found = sorted(glob.glob("/root/.*/skills/**/xlsx/scripts/recalc.py", recursive=True)
                   + glob.glob("/mnt/skills/**/xlsx/scripts/recalc.py", recursive=True))
    return found[0] if found else None


def _games(wb):
    """Completed games in Games-sheet order, with a fingerprint of their inputs."""
    G, R = wb["Games"], wb["Results"]
    hdr = {str(R.cell(4, c).value).strip(): c for c in range(1, R.max_column + 1) if R.cell(4, c).value}
    res = {}
    for r in range(5, 205):
        gid = R.cell(r, 2).value
        if gid:
            res.setdefault(gid, []).append([R.cell(r, c).value for c in sorted(hdr.values())[:8]])
    out = []
    for r in range(5, 205):
        gid = G.cell(r, 3).value
        if gid and G.cell(r, 6).value == "Yes":
            d = G.cell(r, 4).value
            out.append(dict(row=r, id=gid, date=d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d),
                            title=G.cell(r, 5).value, fp=json.dumps([gid, str(d), G.cell(r, 5).value, res.get(gid)], default=str)))
    return out


def _earners(path):
    A = openpyxl.load_workbook(path, data_only=True)["Achievements"]
    out = {}
    for r in range(22, 200):
        nm = A.cell(r, 2).value
        if not nm:
            break
        out[nm] = [x.strip() for x in str(A.cell(r, 8).value or "").split(",") if x.strip()]
    return out


def _prefix_earners(xlsx, games, k):
    """Earners after only the first k completed games count."""
    rc = _recalc_script()
    if not rc:
        raise SystemExit("recalc.py not found; set XLSX_RECALC to its path")
    z = zipfile.ZipFile(xlsx)
    infos = z.infolist()
    data = {i.filename: z.read(i.filename) for i in infos}
    parts = sheet_parts(z)
    g = etree.fromstring(data[parts["Games"]])
    for x in games[k:]:
        set_cell(g, f"F{x['row']}", "No")
    data[parts["Games"]] = etree.tostring(g, xml_declaration=True, encoding="UTF-8", standalone=True)
    tmp = tempfile.mkdtemp()
    try:
        p = os.path.join(tmp, "prefix.xlsx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zo:
            for i in infos:
                zo.writestr(i, data[i.filename])
        subprocess.run([sys.executable, rc, p, "180"], check=True, capture_output=True)
        return _earners(p)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def unlocks(xlsx, verbose=False):
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    games = _games(wb)
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    keep, h = {}, hashlib.sha256()
    after = []
    for k, gm in enumerate(games, 1):
        h.update(gm["fp"].encode())
        key = h.hexdigest()[:20]
        if key not in cache:
            if verbose:
                print(f"  replaying through {gm['id']} ({k}/{len(games)})", file=sys.stderr)
            # the full league is already calculated in the workbook itself
            cache[key] = _earners(xlsx) if k == len(games) else _prefix_earners(xlsx, games, k)
        keep[key] = cache[key]
        after.append(cache[key])
    json.dump(keep, open(CACHE, "w"), indent=0, sort_keys=True)
    seen, out = set(), []
    for gm, earn in zip(games, after):
        for ach, people in earn.items():
            for p in people:
                if (ach, p) not in seen:
                    seen.add((ach, p))
                    out.append(dict(ach=ach, player=p, game=gm["id"], date=gm["date"], title=gm["title"]))
    return out


if __name__ == "__main__":
    for u in unlocks(sys.argv[1], verbose=True):
        print(u)
