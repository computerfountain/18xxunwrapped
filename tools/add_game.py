"""Add a game's results to the 18xx score tracker workbook, recalculate, and save the next version.

Usage:
  python3 tools/add_game.py IN.xlsx game.json OUT.xlsx

game.json:
  {"date": "2026-12-20", "title": "1846: Race for Midwest", "season": 0,
   "complete": true, "notes": "",
   "results": [{"player": "Jake", "worth": 9100, "company": "PRR", "forced": 0, "notes": ""}, ...]}
  A new player's division (Start Here column B) comes from "division" on their result, or else the
  division most of that game's other players are in.
  "id" is optional (default: next G-### after the highest existing ID).

Edits only the workbook's input cells (Games row, Results rows, roster) directly in the XML so charts,
names and formatting survive; then recalculates in LibreOffice and writes every formula's cached value
back into the original XML so the file shows correct numbers in any viewer.
"""
import sys, os, re, json, zipfile, shutil, subprocess, glob, tempfile, datetime, warnings
from xml.sax.saxutils import escape
warnings.simplefilter("ignore")
from lxml import etree
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
Q = lambda t: f"{{{NS}}}{t}"


def col_num(c):
    n = 0
    for ch in c:
        n = n * 26 + ord(ch) - 64
    return n


def sheet_parts(z):
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    tgt = {r.get("Id"): r.get("Target") for r in rels}
    out = {}
    for s in wb.iter(Q("sheet")):
        t = tgt[s.get(f"{{{RNS}}}id")].lstrip("/")
        out[s.get("name")] = t if t.startswith("xl/") else "xl/" + t
    return out


def set_cell(root, ref, value):
    """Set an input cell's value in a parsed sheet, keeping its style."""
    rnum = int(re.match(r"[A-Z]+(\d+)", ref).group(1))
    sd = root.find(Q("sheetData"))
    row = next((r for r in sd.findall(Q("row")) if int(r.get("r")) == rnum), None)
    if row is None:
        row = etree.SubElement(sd, Q("row")); row.set("r", str(rnum))
        rows = sorted(sd.findall(Q("row")), key=lambda r: int(r.get("r")))
        for r in rows: sd.remove(r)
        for r in rows: sd.append(r)
    c = next((x for x in row.findall(Q("c")) if x.get("r") == ref), None)
    if c is None:
        c = etree.Element(Q("c")); c.set("r", ref)
        cells = row.findall(Q("c")) + [c]
        cells.sort(key=lambda x: col_num(re.match(r"[A-Z]+", x.get("r")).group(0)))
        for x in row.findall(Q("c")): row.remove(x)
        for x in cells: row.append(x)
    if c.find(Q("f")) is not None:
        raise SystemExit(f"{ref} holds a formula; refusing to overwrite")
    for ch in list(c): c.remove(ch)
    if "t" in c.attrib: del c.attrib["t"]
    if value is None or value == "":
        return
    if isinstance(value, bool):
        c.set("t", "b"); etree.SubElement(c, Q("v")).text = "1" if value else "0"
    elif isinstance(value, (int, float)):
        etree.SubElement(c, Q("v")).text = repr(value) if isinstance(value, float) else str(value)
    else:
        c.set("t", "inlineStr"); is_ = etree.SubElement(c, Q("is")); t = etree.SubElement(is_, Q("t")); t.text = str(value)
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def date_serial(s):
    d = datetime.date.fromisoformat(s)
    return (d - datetime.date(1899, 12, 30)).days


def recalc_write(data, infos, parts, out):
    """Recalculate edited sheet XML in LibreOffice and write the workbook with every formula's cached value."""
    import openpyxl
    patched = 0
    tmp = tempfile.mkdtemp()
    pre = os.path.join(tmp, "pre.xlsx")
    with zipfile.ZipFile(pre, "w", zipfile.ZIP_DEFLATED) as zo:
        for i in infos: zo.writestr(i, data[i.filename])
    # recalc a scratch copy in LibreOffice
    scratch = os.path.join(tmp, "scratch.xlsx"); shutil.copy(pre, scratch)
    rc = [os.environ["XLSX_RECALC"]] if os.environ.get("XLSX_RECALC") else []
    if not rc:
        raise SystemExit("Set XLSX_RECALC to the path of a LibreOffice recalc script (recalc.py)")
    subprocess.run([sys.executable, rc[0], scratch, "180"], check=True, capture_output=True)
    vals = openpyxl.load_workbook(scratch, data_only=True)
    for name, part in parts.items():
        root = etree.fromstring(data[part]); ws = vals[name]; changed = False
        for c in root.iter(Q("c")):
            if c.find(Q("f")) is None:
                continue
            v = ws[c.get("r")].value
            old = c.find(Q("v"))
            if old is not None: c.remove(old)
            for a in ("t",):
                if a in c.attrib: del c.attrib[a]
            ve = etree.SubElement(c, Q("v"))
            if isinstance(v, bool):
                c.set("t", "b"); ve.text = "1" if v else "0"
            elif isinstance(v, (int, float)):
                ve.text = repr(float(v)) if isinstance(v, float) else str(v)
            elif isinstance(v, (datetime.datetime, datetime.date)):
                d = v.date() if isinstance(v, datetime.datetime) else v
                ve.text = str((d - datetime.date(1899, 12, 30)).days)
            elif isinstance(v, str) and v.startswith("#") and v.upper() == v and (v.endswith("!") or v.endswith("?") or v == "#N/A"):
                c.set("t", "e"); ve.text = v
            else:
                c.set("t", "str"); ve.text = "" if v is None else str(v)
            changed = True; patched += 1
        if changed:
            data[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    wbx = data["xl/workbook.xml"].decode()
    if "fullCalcOnLoad" not in wbx:
        wbx = re.sub(r"<calcPr([^>]*)/>", r'<calcPr\1 fullCalcOnLoad="1"/>', wbx, count=1)
        data["xl/workbook.xml"] = wbx.encode()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for i in infos: zo.writestr(i, data[i.filename])
    shutil.rmtree(tmp, ignore_errors=True)
    return patched


def without_games(inp, ids, out):
    """Write a copy of the workbook with the given games' input cells blanked and everything recalculated,
    so the site can be built as if those games had not been played yet. The original is not changed."""
    import openpyxl
    wbv = openpyxl.load_workbook(inp, data_only=True)
    G, R = wbv["Games"], wbv["Results"]
    grows = [r for r in range(5, 205) if G.cell(r, 3).value in ids]
    rrows = [r for r in range(5, 1000) if R.cell(r, 1).value in ids]
    z = zipfile.ZipFile(inp)
    parts = sheet_parts(z)
    data = {i.filename: z.read(i.filename) for i in z.infolist()}
    infos = z.infolist()
    trees = {n: etree.fromstring(data[parts[n]]) for n in ("Games", "Results")}
    for r in grows:
        for col in "BCDEFO":
            set_cell(trees["Games"], f"{col}{r}", None)
    for r in rrows:
        for col in "AEFGHI":
            set_cell(trees["Results"], f"{col}{r}", None)
    for n, t in trees.items():
        data[parts[n]] = etree.tostring(t, xml_declaration=True, encoding="UTF-8", standalone=True)
    recalc_write(data, infos, parts, out)
    return len(grows), len(rrows)


def main(inp, spec_path, out):
    import openpyxl
    spec = json.load(open(spec_path))
    wbv = openpyxl.load_workbook(inp, data_only=True)
    G, R, SH = wbv["Games"], wbv["Results"], wbv["Start Here"]
    ids = [G.cell(r, 3).value for r in range(5, 45) if G.cell(r, 3).value]
    nums = [int(m.group(1)) for i in ids for m in [re.match(r"G-(\d+)$", str(i))] if m]
    gid = spec.get("id") or f"G-{(max(nums) + 1 if nums else 1):03d}"
    if gid in ids:
        raise SystemExit(f"{gid} already exists")
    grow = next(r for r in range(5, 45) if not G.cell(r, 3).value)
    first = next(r for r in range(5, 204) if not R.cell(r, 1).value and not R.cell(r, 5).value)
    res = spec["results"]
    if first + len(res) - 1 > 203:
        raise SystemExit("Results table is full (row 203)")
    roster = [SH.cell(r, 1).value for r in range(11, 31)]
    new_players = [x["player"] for x in res if x["player"] not in roster]
    free = [11 + i for i, v in enumerate(roster) if not v]
    if len(new_players) > len(free):
        raise SystemExit("Roster is full (Start Here A11:A30)")
    z = zipfile.ZipFile(inp)
    parts = sheet_parts(z)
    data = {i.filename: z.read(i.filename) for i in z.infolist()}
    infos = z.infolist()
    z.close()
    trees = {n: etree.fromstring(data[parts[n]]) for n in ("Games", "Results", "Start Here")}
    g = trees["Games"]
    set_cell(g, f"B{grow}", spec.get("season"))
    set_cell(g, f"C{grow}", gid)
    set_cell(g, f"D{grow}", date_serial(spec["date"]))
    set_cell(g, f"E{grow}", spec["title"])
    set_cell(g, f"F{grow}", "Yes" if spec.get("complete", True) else "No")
    if spec.get("notes"):
        set_cell(g, f"O{grow}", spec["notes"])
    rr = trees["Results"]
    for k, x in enumerate(res):
        r = first + k
        set_cell(rr, f"A{r}", gid)
        set_cell(rr, f"E{r}", x["player"])
        set_cell(rr, f"F{r}", x["worth"])
        if x.get("company"): set_cell(rr, f"G{r}", x["company"])
        if x.get("forced"): set_cell(rr, f"H{r}", x["forced"])
        if x.get("notes"): set_cell(rr, f"I{r}", x["notes"])
    # Division (Start Here column B): use the result's "division", else the most common division
    # among the game's existing players.
    divs = {SH.cell(r, 1).value: SH.cell(r, 2).value for r in range(11, 31) if SH.cell(r, 1).value}
    known = [divs.get(x["player"]) for x in res if divs.get(x["player"])]
    default_div = max(set(known), key=known.count) if known else (spec.get("division") or "")
    sh_root = trees["Start Here"]
    roster_style = next((c.get("s") for c in sh_root.iter(Q("c")) if c.get("r") == "A11"), None)
    for name, r in zip(new_players, free):
        set_cell(sh_root, f"A{r}", name)
        d = next((x.get("division") for x in res if x["player"] == name and x.get("division")), None) or default_div
        if d:
            set_cell(sh_root, f"B{r}", d)
            if roster_style:
                next(c for c in sh_root.iter(Q("c")) if c.get("r") == f"B{r}").set("s", roster_style)
    for n, t in trees.items():
        data[parts[n]] = etree.tostring(t, xml_declaration=True, encoding="UTF-8", standalone=True)
    patched = recalc_write(data, infos, parts, out)
    chk = openpyxl.load_workbook(out, data_only=True)
    L = chk["Leaderboard"]
    print(f"added {gid} ({spec['title']}, {spec['date']}) in Games row {grow}, Results rows {first}-{first + len(res) - 1}; "
          f"new roster players: {new_players or 'none'}; cached values written: {patched}")
    for r in range(5, 25):
        if L.cell(r, 2).value:
            print(f"  {L.cell(r,1).value:>2} {L.cell(r,2).value:<10} Elo {L.cell(r,3).value:.1f}  games {L.cell(r,6).value}  wins {L.cell(r,7).value}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__); sys.exit(1)
    main(*sys.argv[1:])
