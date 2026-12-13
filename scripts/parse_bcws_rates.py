#!/usr/bin/env python3
"""Turn a BC Wildfire Service "BCWS Equipment Rates and Market Fuel Adjustments" PDF
into data/bcws-rates.json for the calculator at /bcws-equipment-rate-calculator.

Usage:   python scripts/parse_bcws_rates.py <rates.pdf> [out.json] ["November 2026 edition"]
         (the third argument is the edition label shown on the page; the PDF footer date is ambiguous)
Needs:   pip install pymupdf

The BCWS PDF is published monthly (the fuel adjustments are added month by month) and
the layout can change from year to year, so this script prints sanity checks. Read them,
open the output and spot-check a few rates against the PDF before you publish.
Source: https://www2.gov.bc.ca/gov/content/safety/wildfire-status/employment-and-contracts/contract-opportunities/equipment
"""
import fitz, json, re, sys, datetime, os

OVERRIDES = {"P Tier Caterpillar D6/D7E": "Caterpillar D6/D7E", "6C5a0te Prp Tililearr D5, John Deere 700 P-Tier /750": "Caterpillar D5, John Deere 700 P-Tier / 750 P-Tier"}
MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]

def fix(s):
    s = (s or "").replace("\u019f", "ti").replace("\u2013", "-").replace("\u2019", "'")
    s = re.sub(r"\s+", " ", s.replace("\n", " ")).strip()
    return s

def money(s):
    s = fix(s)
    m = re.search(r"\$\s?([\d,]+(?:\.\d+)?)", s)
    return float(m.group(1).replace(",", "")) if m else None

def row_is_blank(r):
    return not any((c or "").strip() for c in r)

def main(pdf, out):
    doc = fitz.open(pdf)
    text = "\n".join(p.get_text() for p in doc)
    # Publication date + year from the footer / title
    m = re.search(r"(20\d\d)\s+BCWS EQUIPMENT RATES", text)
    year = int(m.group(1)) if m else None
    dm = re.findall(r"\b(\d{1,2})/(\d{1,2})/(20\d\d)\s*\n\s*Page 1 of", text)
    issued = None
    if dm:
        d, mo, y = map(int, dm[0])
        # footer date is D/M/YYYY in the Nov 2026 file (11/3/2026 = 3 Nov?) - ambiguous, so keep the raw text too
        issued_raw = f"{dm[0][0]}/{dm[0][1]}/{dm[0][2]}"
    else:
        issued_raw = None
    groups = {}
    for gm in re.finditer(r"^Sec\S*n (\d+)\s+.\s+([^\n]+)$", text, re.M):
        groups.setdefault(gm.group(1), fix(gm.group(2)))
    bands_header = None
    items = []
    notes = []
    for pn, page in enumerate(doc):
        for tb in page.find_tables().tables:
            rows = tb.extract()
            sec = None; secid = None; hdr = None
            for r in rows:
                if row_is_blank(r):
                    continue
                c = [fix(x) for x in r]
                first = c[0]
                sm = re.match(r"^Section (\d+(?:\.\d+)?[a-z]?)\s*-\s*(.+?)(?:\s+All Found Rate)?$", first)
                if sm:
                    secid = sm.group(1); sec = sm.group(2)
                    continue
                if re.match(r"^Section \d+\s*-\s*[A-Za-z]", first) is None and re.match(r"^Section \d+ ", first):
                    continue  # major group heading
                if first.startswith("*") or first.startswith("These rates") or first.startswith("Market Fuel"):
                    if first.startswith("Market Fuel Adjustment (per km)") or first == "Market Fuel Adjustment":
                        hdr = ("fuelrow", None)
                    continue
                # header rows
                if "2026-2023" in c or re.search(r"20\d\d-20\d\d", " ".join(c)) and "Operator" in c:
                    bi = next(i for i, x in enumerate(c) if re.match(r"20\d\d-20\d\d", x))
                    bands = [c[bi], c[bi+1], c[bi+2]]
                    bands_header = bands
                    hdr = {"kind": "machine", "label": list(enumerate(c[:bi])), "band": bi,
                           "op": c.index("Operator"), "jan": c.index("Jan") if "Jan" in c else None}
                    continue
                if "Hourly" in c and "Daily" in c and "Weekly" in c:
                    hdr = {"kind": "rated", "label": list(enumerate(c[:c.index("Hourly")])),
                           "cols": {k: c.index(k) for k in ("Hourly","Daily","Weekly","Monthly") if k in c},
                           "jan": c.index("Jan") if "Jan" in c else None}
                    continue
                if "Hourly" in c and "Operator" in c:
                    hdr = {"kind": "machine1", "label": list(enumerate(c[:c.index("Hourly")])), "band": c.index("Hourly"),
                           "op": c.index("Operator"), "jan": c.index("Jan") if "Jan" in c else None}
                    continue
                if "Day Rate" in c:
                    hdr = {"kind": "daily", "head": c}
                    continue
                if "Daily" in c and "Daily Standby" in c:
                    hdr = {"kind": "etv", "head": c}
                    continue
                if "Hourly" in c:  # pilot cars / mileage
                    hdr = {"kind": "single", "hi": c.index("Hourly"), "head": c}
                    continue
                if "Hourly Addition" in c:
                    hdr = {"kind": "skip"}
                    continue
                if c[:12] == MONTHS:
                    hdr = {"kind": "fuelrow", "secid": secid}
                    continue
                if hdr is None:
                    continue
                k = hdr["kind"]
                if k == "skip":
                    continue
                if k in ("machine", "machine1", "rated"):
                    if k == "machine":
                        b = hdr["band"]; rates = [money(c[b]), money(c[b+1]), money(c[b+2])]
                        op = money(c[hdr["op"]])
                        if all(v is None for v in rates): continue
                    elif k == "machine1":
                        b = hdr["band"]; rates = [money(c[b]), None, None]; op = money(c[hdr["op"]])
                        if rates[0] is None: continue
                    else:
                        cols = hdr["cols"]
                        per = {kk.lower(): money(c[i]) for kk, i in cols.items()}
                        if all(v is None for v in per.values()): continue
                    fuel = None
                    if hdr.get("jan") is not None:
                        fuel = [money(c[hdr["jan"] + i]) if hdr["jan"] + i < len(c) else None for i in range(12)]
                        if all(v is None for v in fuel): fuel = None
                    parts = []
                    for i, name in hdr["label"]:
                        v = c[i]
                        if not v: continue
                        parts.append((name, v))
                    it = {"section": secid, "group": groups.get(secid.split(".")[0], ""), "type": sec, "kind": "rated" if k == "rated" else "machine",
                          "parts": parts, "fuel": fuel}
                    if k == "rated":
                        it["periods"] = per
                    else:
                        it["rates"] = rates; it["operator"] = op
                    items.append(it)
                elif k == "daily":
                    head = hdr["head"]; di = head.index("Day Rate")
                    per = {"daily": money(c[di])}
                    for nm, key in (("Weekly", "weekly"), ("Monthly", "monthly")):
                        if nm in head: per[key] = money(c[head.index(nm)])
                    if per["daily"] is None: continue
                    desc = " - ".join(x for i, x in enumerate(c[:di]) if x)
                    if secid == "10.2" and len(c) > 3:
                        desc = f"{c[0]} in x {c[2]} ft hose" + (f" ({c[3]})" if c[3] else "")
                    fuel = None
                    if "Jan" in head:
                        j = head.index("Jan"); fuel = [money(c[j+i]) if j+i < len(c) else None for i in range(12)]
                        if all(v is None for v in fuel): fuel = None
                    items.append({"section": secid, "group": groups.get(secid.split(".")[0], ""), "type": sec, "kind": "rated",
                                  "parts": [("Item", desc)], "periods": per, "fuel": fuel, "dailyOnly": True})
                elif k == "etv":
                    head = hdr["head"]; di = head.index("Daily")
                    d1 = money(c[di]); d2 = money(c[head.index("Daily Standby")])
                    if d1 is None: continue
                    desc = " - ".join(x for i, x in enumerate(c[:di]) if x)
                    items.append({"section": secid, "group": groups.get(secid.split(".")[0], ""), "type": sec, "kind": "rated",
                                  "parts": [("Item", desc)], "periods": {"daily": d1, "daily standby": d2}, "fuel": None, "dailyOnly": True})
                elif k == "single":
                    hi = hdr["hi"]
                    mi = next((i for i, x in enumerate(hdr["head"]) if x.startswith("Mileage")), None)
                    v = money(c[mi]) if mi is not None and money(c[mi]) is not None else money(c[hi])
                    unit = "km" if mi is not None and money(c[mi]) is not None else "hour"
                    if v is None: continue
                    label = " ".join(x for x in c[:min(hi, mi if mi is not None else hi)] if x)
                    items.append({"section": secid, "group": groups.get(secid.split(".")[0], ""), "type": sec, "kind": "single",
                                  "parts": [("Item", label)], "value": v, "unit": unit})
                elif k == "fuelrow":
                    vals = [money(x) for x in c[:12]]
                    items.append({"section": hdr.get("secid"), "kind": "fuelrow", "values": vals})
    return items, groups, year, issued_raw, text, bands_header

def build(items, groups, year, issued_raw, text, pdf, out, bands):
    # attach fuelrow tables to the preceding single items (pilot cars / mileage)
    clean = []
    last_single = []
    for it in items:
        if it["kind"] == "single":
            last_single.append(it); clean.append(it)
        elif it["kind"] == "fuelrow":
            for s in last_single: s["fuel"] = it["values"]
            last_single = []
        else:
            clean.append(it)
    # ids and labels
    out_items = []
    for n, it in enumerate(clean):
        bits = []
        UNITS = {"Size (lbs)": " lbs", "Tons": " ton", "Payload (MT)": " MT payload", "Payload (m3)": " m3 payload",
                 "Payload (ton)": " ton payload", "Axles": " axles", "Diameter (in)": " in diameter", "Length (ft)": " ft",
                 "Size (in)": " in", "HP Range": " HP", "Dif.": " diff.", "Capacity - US Gallons (Litres)": " US gal (litres)"}
        for h, v in it.get("parts", []):
            if h == "Class": bits.append("Class " + v)
            elif h in UNITS: bits.append(v + UNITS[h] if h != "Dif." else "diff. " + v)
            else: bits.append(v)
        if it["section"] == "10.2" and len(bits) >= 2:
            bits = [f"{bits[0]} in x {bits[1]} ft " + " ".join(bits[2:])]
        label = " | ".join(x.strip() for x in bits if x.strip())
        for bad, good in OVERRIDES.items():
            label = label.replace(bad, good)
        if re.search(r"[a-z]\d[a-z]\d", label):
            print("WARNING: label may be garbled, check against the PDF:", label)
        it["label"] = label
        it["id"] = f"{it['section']}-{n}"
        it.pop("parts", None)
        out_items.append(it)
    secs = []
    seen = set()
    for it in out_items:
        if it["section"] not in seen:
            seen.add(it["section"]); secs.append({"id": it["section"], "name": it["type"], "group": it["group"]})
    data = {
        "rateYear": year,
        "bands": bands,
        "pdf": os.path.basename(pdf),
        "footerDate": issued_raw,
        "issuedLabel": ISSUED,
        "generated": datetime.date.today().isoformat(),
        "sections": secs,
        "items": out_items,
    }
    return data

ISSUED = sys.argv[3] if len(sys.argv) > 3 else None

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    pdf = sys.argv[1]; out = sys.argv[2] if len(sys.argv) > 2 else "data/bcws-rates.json"
    items, groups, year, issued_raw, text, bands = main(pdf, out)
    data = build(items, groups, year, issued_raw, text, pdf, out, bands)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("rate year:", year, "| footer date:", issued_raw, "| items:", len(data["items"]), "| sections:", len(data["sections"]))
    from collections import Counter
    for s in data["sections"]:
        n = sum(1 for i in data["items"] if i["section"] == s["id"])
        print(f'  {s["id"]:6} {s["group"][:14]:14} {s["name"][:55]:55} {n}')
    # every dollar value in the output must appear in the PDF text
    def fmt(v): return "${:,.2f}".format(v)
    bad = []
    for i in data["items"]:
        vals = list((i.get("rates") or []) ) + [i.get("operator"), i.get("value")] + list((i.get("periods") or {}).values()) + list(i.get("fuel") or [])
        for v in vals:
            if v is not None and fmt(v) not in text: bad.append((i["id"], fmt(v)))
    print("values not found in the PDF text:", bad if bad else "none")
    missing_fuel = [i["id"] for i in data["items"] if i["kind"] == "machine" and not i.get("fuel")]
    print("machine rows with no fuel adjustments:", missing_fuel)
    last = 0
    for i in data["items"]:
        if i.get("fuel"):
            for k, v in enumerate(i["fuel"]):
                if v is not None: last = max(last, k + 1)
    print("fuel adjustments posted through month:", last, "(" + (MONTHS[last-1] if last else "none") + ")")
