"""Sitadel probe: count building permits by department, month and applicant category."""
import json, os, re, subprocess, sys
import pandas as pd, requests

OUT = "probes/sitadel/out"
os.makedirs(OUT, exist_ok=True)
DS = "689c42fa521ccf80ce954f83"
meta = requests.get(f"https://www.data.gouv.fr/api/1/datasets/{DS}/", timeout=60).json()
res = [{"title": r["title"], "url": r["url"], "format": r.get("format"), "size": r.get("filesize"),
        "modified": r.get("last_modified")} for r in meta["resources"]]
json.dump({"title": meta["title"], "resources": res}, open(f"{OUT}/resources.json", "w"), indent=1, ensure_ascii=False)

summary = {}
for i, r in enumerate(res):
    if (r["format"] or "").lower() not in ("csv", "zip") and not r["url"].lower().endswith((".csv", ".zip")):
        continue
    path = f"/tmp/f{i}"
    subprocess.run(["curl", "-sSL", "-o", path, r["url"]], check=True)
    if r["url"].lower().endswith(".zip") or open(path, "rb").read(2) == b"PK":
        subprocess.run(["unzip", "-o", "-d", f"/tmp/z{i}", path], check=True)
        cand = [os.path.join(d, f) for d, _, fs in os.walk(f"/tmp/z{i}") for f in fs if f.lower().endswith(".csv")]
        path = cand[0]
    raw = open(path, "rb").read(4000)
    enc = "utf-8"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        enc = "latin-1"
    head = raw.decode(enc, "replace").splitlines()[:4]
    sep = ";" if head[0].count(";") > head[0].count(",") else ","
    cols = [c.strip('"') for c in head[0].split(sep)]
    key = re.sub(r"[^a-z0-9]+", "_", r["title"].lower())[:50]
    info = {"title": r["title"], "columns": cols, "head": head[1:3], "encoding": enc, "sep": sep}

    def pick(*names):
        for n in names:
            for c in cols:
                if c.upper() == n:
                    return c
        return None
    dep = pick("DEP_CODE", "DEP")
    date = pick("DATE_REELLE_AUTORISATION", "DATE_AUTORISATION")
    cat = pick("CAT_DEM")
    siren = pick("SIREN_DEM")
    denom = pick("DENOM_DEM")
    cj = pick("CJ_DEM")
    ape = pick("APE_DEM")
    etat = pick("ETAT_DAU")
    lgt = pick("NB_LGT_TOT_CREES")
    surf = pick("SURF_LOC_CREEE", "SURF_TOT_M2", "SURF_HAB_CREEE")
    use = [c for c in [dep, date, cat, siren, denom, cj, ape, etat, lgt, surf, pick("DATE_REELLE_DOC"),
                       pick("COMM"), pick("TYPE_DAU"), pick("SURF_HAB_CREEE"), pick("SURF_LOC_CREEE")] if c]
    use = list(dict.fromkeys(use))
    info["used"] = use
    parts = []
    big = []
    vc = {}
    n = 0
    for ch in pd.read_csv(path, sep=sep, encoding=enc, dtype=str, usecols=use, chunksize=300000, low_memory=False):
        n += len(ch)
        for c in [cat, etat, cj]:
            if c:
                for k, v in ch[c].fillna("").value_counts().items():
                    vc.setdefault(c, {}).setdefault(k, 0)
                    vc[c][k] += int(v)
        if dep and date:
            ch["month"] = ch[date].fillna("").str[:7]
            ch["has_siren"] = ch[siren].fillna("").str.strip().ne("") if siren else False
            g = ch.groupby([dep, "month", cat or "has_siren", "has_siren"], dropna=False).size().reset_index(name="n")
            parts.append(g)
            # large programmes: companies, >= 20 dwellings or >= 2000 m2 non-residential
            size = pd.Series(0.0, index=ch.index)
            if lgt:
                size = size.combine(pd.to_numeric(ch[lgt], errors="coerce").fillna(0) * 70, max)
            for sc in [pick("SURF_LOC_CREEE"), pick("SURF_HAB_CREEE")]:
                if sc:
                    size = size.combine(pd.to_numeric(ch[sc], errors="coerce").fillna(0), max)
            ch["size_m2"] = size
            b = ch[(ch["has_siren"]) & (ch["size_m2"] >= 2000) & (ch[date].fillna("") >= "2024-01")]
            big.append(b)
    info["rows"] = n
    info["value_counts"] = {k: dict(sorted(v.items(), key=lambda x: -x[1])[:40]) for k, v in vc.items()}
    if parts:
        g = pd.concat(parts).groupby(list(parts[0].columns[:-1]), dropna=False)["n"].sum().reset_index()
        g[g["month"] >= "2022-01"].to_csv(f"{OUT}/{key}_by_dep_month.csv", index=False)
        bb = pd.concat(big)
        bb.to_csv(f"{OUT}/{key}_big_programmes_since_2024.csv", index=False)
        info["date_max"] = g["month"].max()
    summary[key] = info
    json.dump(summary, open(f"{OUT}/summary.json", "w"), indent=1, ensure_ascii=False)
    os.remove(path)
print("done")
