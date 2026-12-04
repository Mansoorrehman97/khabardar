"""Real measured river flows from IRSA's Daily Water Situation reports (Indus River System Authority).

IRSA publishes one PDF a day (pakirsa.gov.pk/Doc/DataDD-MM-YYYY.pdf) but keeps only about the last 8 days online.
Older reports come from copies saved by the Internet Archive's Wayback Machine (about 260 days, 2020-2026).

   python -I ml/src/irsa.py download   -> ml/data/raw/irsa/*.pdf (untrusted data, never imported)
   python -I ml/src/irsa.py parse      -> ml/data/irsa_daily.csv (committed): date + 4 rim stations in m3/s
   python -I ml/src/irsa.py today      -> adds the newest reports from IRSA's site to irsa_daily.csv (daily job)

Every report prints the total rim-station inflow; a report is kept only if the four stations add up to it.
"""
import csv, json, os, re, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, ROOT

D = os.path.join(RAW, "irsa")
CSV = os.path.join(ROOT, "data", "irsa_daily.csv")
UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}
CUSEC = 0.0283168          # m3/s per cusec
STATIONS = ["tarbela_inflow", "kabul_nowshera", "mangla_inflow", "marala"]
GAUGE_OF = {"tarbela_inflow": "indus_besham", "kabul_nowshera": "kabul_nowshera", "mangla_inflow": "jhelum_kohala", "marala": "chenab_marala"}


def http(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
                return r.read()
        except Exception as e:
            print("  retry", url[-50:], e, flush=True); time.sleep(5 * (i + 1))
    return None


def download():
    os.makedirs(D, exist_ok=True)
    # 1. copies saved by the Wayback Machine
    cdx = json.loads(http("http://web.archive.org/cdx/search/cdx?url=pakirsa.gov.pk/Doc/Data*&output=json"
                          "&fl=timestamp,original&filter=statuscode:200&filter=mimetype:application/pdf&collapse=urlkey"))[1:]
    print("archived reports:", len(cdx), flush=True)
    for k, (ts, url) in enumerate(cdx):
        name = url.split("/")[-1]
        out = os.path.join(D, name)
        if os.path.exists(out):
            continue
        b = http(f"http://web.archive.org/web/{ts}id_/{url}")
        if b and b[:4] == b"%PDF":
            open(out, "wb").write(b)
        if k % 25 == 0: print(" ", k, name, flush=True)
        time.sleep(1.0)
    today()


def today():
    """The reports currently on IRSA's site (about the last 8 days)."""
    os.makedirs(D, exist_ok=True)
    page = http("http://pakirsa.gov.pk/DailyData.aspx")
    names = sorted(set(re.findall(rb"Doc/(Data\d{2}-\d{2}-\d{4}\.pdf)", page or b"")))
    for n in names:
        n = n.decode(); out = os.path.join(D, n)
        if not os.path.exists(out):
            b = http("http://pakirsa.gov.pk/Doc/" + n)
            if b and b[:4] == b"%PDF":
                open(out, "wb").write(b)
            time.sleep(1.0)
    print("IRSA site reports:", len(names), flush=True)


def num(pattern, text):
    m = re.search(pattern, text, re.S)
    return float(m.group(1).replace(",", "")) if m else None


def read_pdf(path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(path)
    t = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    m = re.search(r"Daily Water Situation\s*(\d{2})\.(\d{2})\.(\d{4})", t) or re.search(r"Date\s+(\d{2})\.(\d{2})\.(\d{4})", t)
    if not m:
        return None
    date = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    # the layout changed over the years (e.g. "U/S DISCHARGE" before 2023, "MEAN U/S DISCHARGE" later), so the
    # patterns are loose and every report is checked against its own printed total below
    tar = t.split("CHASHMA")[0]
    v = {
        "tarbela_inflow": num(r"(?:MEAN )?INFLOW\s*=\s*([\d,]+)", tar),
        "kabul_nowshera": num(r"KABUL @ NOWSHERA.*?DISCHARGE\s*=\s*([\d,]+)", t),
        "mangla_inflow": num(r"MANGLA:.*?(?:MEAN )?INFLOW\s*=\s*([\d,]+)", t),
        "marala": num(r"MARALA:.*?U/S DISCHARGE\s*=\s*([\d,]+)", t),
    }
    # "TOTAL RIM STATION INFLOWS = N" (older) or "RIM STATION INFLOWS ... TOTAL = N" (newer)
    total = num(r"INFLOWS\s*=\s*([\d,]+)", t) or num(r"RIM STATION INFLOWS.*?TOTAL\s*=\s*([\d,]+)", t)
    ok = all(x is not None for x in v.values()) and total is not None and abs(sum(v.values()) - total) <= max(5, 0.005 * total)
    return {"date": date, "ok": ok, "total_cusecs": total, **v}


def parse():
    rows, bad = {}, []
    for fn in sorted(os.listdir(D)):
        if not fn.endswith(".pdf"):
            continue
        try:
            r = read_pdf(os.path.join(D, fn))
        except Exception as e:
            r = None
        if not r or not r["ok"]:
            bad.append(fn); continue
        rows[r["date"]] = r
    old = {}
    if os.path.exists(CSV):
        old = {row["date"]: row for row in csv.DictReader(open(CSV))}
    for d, r in rows.items():
        old[d] = {"date": d, **{s: round(r[s] * CUSEC, 1) for s in STATIONS}}
    with open(CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date"] + STATIONS); w.writeheader()
        for d in sorted(old): w.writerow({k: old[d][k] for k in ["date"] + STATIONS})
    print(f"kept {len(rows)} reports (stations add up to the printed total); rejected {len(bad)}: {bad[:8]}")
    print("rows in", CSV, ":", len(old))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "download": download()
    elif cmd == "today": today(); parse()
    elif cmd == "parse": parse()
