"""Convert the cached values + direct formatting of an xlsx into lightweight HTML grids."""
import openpyxl, warnings, json, datetime, html, re
from openpyxl.utils import get_column_letter
warnings.simplefilter("ignore")

def rgb(c):
    try:
        if c is not None and c.type == "rgb" and isinstance(c.rgb, str) and len(c.rgb) == 8 and c.rgb != "00000000":
            return "#" + c.rgb[2:].lower()
    except Exception:
        pass
    return None

def fmt(v, nf):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (datetime.datetime, datetime.date)):
        d = v if isinstance(v, datetime.date) else v.date()
        if "mmm" in nf.lower():
            return v.strftime("%b %-d, %Y")
        return f"{v.month}/{v.day}/{v.year}"
    if isinstance(v, (int, float)):
        f = nf.split(";")[0]
        if f in ("General", ""):
            if isinstance(v, float) and not v.is_integer():
                return f"{v:.10g}" if abs(v) >= 1 else f"{v:.6g}"
            return str(int(v)) if isinstance(v, float) else str(v)
        dec = 0
        m = re.search(r"0\.(0+)", f)
        if m:
            dec = len(m.group(1))
        if "%" in f:
            return f"{v*100:,.{dec}f}%"
        comma = "," in f
        s = f"{abs(v):,.{dec}f}" if comma else f"{abs(v):.{dec}f}"
        pre = "$" if "$" in f else ""
        suf = "x" if re.search(r'0"?x"?', f) and "x" in f else ""
        plus = "+" if f.startswith("\\+") or f.startswith("+") or f.startswith('"+"') else ""
        if v < 0:
            neg = nf.split(";")[1] if ";" in nf else None
            if neg and "(" in neg:
                return f"({pre}{s}{suf})"
            return f"-{pre}{s}{suf}"
        if v == 0 and ";" in nf and len(nf.split(";")) >= 3 and nf.split(";")[2].strip('"') in ("-", "\\-"):
            return "-"
        return f"{plus if v>0 else ''}{pre}{s}{suf}"
    return str(v)

def convert(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    classes = {}
    def cls(key):
        if key not in classes:
            classes[key] = f"c{len(classes)}"
        return classes[key]
    sheets = []
    for ws in wb.worksheets:
        mr = mc = 0
        for row in ws.iter_rows():
            for c in row:
                if c.value not in (None, "") or (c.fill.fill_type == "solid" and rgb(c.fill.fgColor)):
                    if c.value not in (None, ""):
                        mr = max(mr, c.row); mc = max(mc, c.column)
        # extend to filled-but-empty area a little (cards/backgrounds) without blowing up
        for row in ws.iter_rows(max_row=min(ws.max_row, mr + 3), max_col=min(ws.max_column, mc + 2)):
            for c in row:
                if c.fill.fill_type == "solid" and rgb(c.fill.fgColor):
                    mr = max(mr, c.row); mc = max(mc, c.column)
        mr = max(mr, 1); mc = max(mc, 1)
        hidden_cols = set()
        for k, d in ws.column_dimensions.items():
            if d.hidden:
                lo, hi = (d.min or openpyxl.utils.column_index_from_string(k)), (d.max or openpyxl.utils.column_index_from_string(k))
                hidden_cols.update(range(lo, hi + 1))
        cols = [c for c in range(1, mc + 1) if c not in hidden_cols]
        def width(ci):
            L = get_column_letter(ci)
            d = ws.column_dimensions.get(L)
            w = None
            if d is not None and d.width:
                w = d.width
            else:
                for k, dd in ws.column_dimensions.items():
                    if dd.min and dd.max and dd.min <= ci <= dd.max and dd.width:
                        w = dd.width
            w = w or 8.43
            return max(18, int(w * 7 + 5))
        merges = {}
        skip = set()
        for mg in ws.merged_cells.ranges:
            merges[(mg.min_row, mg.min_col)] = (mg.max_row - mg.min_row + 1, mg.max_col - mg.min_col + 1)
            for r in range(mg.min_row, mg.max_row + 1):
                for c in range(mg.min_col, mg.max_col + 1):
                    if (r, c) != (mg.min_row, mg.min_col):
                        skip.add((r, c))
        out = ['<table class="g"><colgroup><col style="width:44px">']
        out += [f'<col style="width:{width(c)}px">' for c in cols]
        out.append('</colgroup><thead><tr><th class="cn"></th>')
        out += [f'<th class="cn">{get_column_letter(c)}</th>' for c in cols]
        out.append("</tr></thead><tbody>")
        for r in range(1, mr + 1):
            rd = ws.row_dimensions.get(r)
            if rd is not None and rd.hidden:
                continue
            h = int(rd.height * 1.33) if rd is not None and rd.height else 20
            h = max(18, min(h, 400))
            out.append(f'<tr style="height:{h}px"><th class="rn">{r}</th>')
            for c in cols:
                if (r, c) in skip:
                    continue
                cell = ws.cell(r, c)
                v = cell.value
                f = cell.font
                bg = rgb(cell.fill.fgColor) if cell.fill.fill_type == "solid" else None
                fc = rgb(f.color) if f is not None and f.color is not None else None
                al = cell.alignment
                key = (bg, fc, bool(f.b), bool(f.i), int(f.sz) if f.sz else 11,
                       al.horizontal if al.horizontal in ("center", "right", "left") else ("right" if isinstance(v, (int, float)) and not isinstance(v, bool) else None),
                       bool(al.wrap_text))
                txt = fmt(v, cell.number_format or "General") if v is not None else ""
                if isinstance(v, str) and v.startswith("#") and v.endswith(("!", "?", "A")):
                    txt = v
                span = ""
                if (r, c) in merges:
                    rs, cs = merges[(r, c)]
                    span = (f' rowspan="{rs}"' if rs > 1 else "") + (f' colspan="{cs}"' if cs > 1 else "")
                k = cls(key)
                body = html.escape(txt).replace("\n", "<br>")
                out.append(f'<td class="{k}"{span}>{body}</td>' if (body or key != (None, None, False, False, 11, None, False)) else f"<td{span}></td>")
            out.append("</tr>")
        out.append("</tbody></table>")
        tab = rgb(ws.sheet_properties.tabColor) if ws.sheet_properties.tabColor is not None else None
        sheets.append({"name": ws.title, "tab": tab, "html": "".join(out)})
    css = []
    for (bg, fc, b, i, sz, ha, wrap), name in classes.items():
        p = []
        if bg: p.append(f"background:{bg}")
        if fc: p.append(f"color:{fc}")
        if b: p.append("font-weight:700")
        if i: p.append("font-style:italic")
        if sz != 11: p.append(f"font-size:{max(9, min(sz, 28)) * 1.2:.0f}px")
        if ha: p.append(f"text-align:{ha}")
        if wrap: p.append("white-space:pre-wrap")
        css.append(f".xlv .{name}{{{';'.join(p)}}}")
    return sheets, "".join(css)

if __name__ == "__main__":
    import sys
    s, css = convert(sys.argv[1])
    json.dump({"sheets": s, "css": css}, open(sys.argv[2], "w"))
    for x in s:
        print(x["name"], len(x["html"]))
    print("css", len(css))
