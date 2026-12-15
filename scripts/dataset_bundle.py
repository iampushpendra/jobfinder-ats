"""Package the open data in a built dist/ as a dataset for Kaggle and Hugging Face.

Usage: python3 scripts/dataset_bundle.py --dist dist --out DIR [--kaggle-user NAME]
Writes the CSVs, a Kaggle dataset-metadata.json and a Hugging Face dataset card (README.md).
Upload (needs your accounts): `kaggle datasets create -p DIR` (then `version`), or
`huggingface-cli upload <user>/fortune500-us-job-postings DIR --repo-type dataset`.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import reports, site_url  # noqa: E402

SLUG = "fortune500-us-job-postings"
TITLE = "Fortune 500 US Job Postings: Pay, Visas, Remote"


def card(base, as_of, files):
    names = "\n".join(f"- `{f}`" for f in files)
    configs = "\n".join(f"- config_name: {Path(f).stem}\n  data_files: {f}" for f in files)
    return f"""---
license: cc-by-4.0
language: [en]
pretty_name: {TITLE}
tags: [jobs, labor-market, salaries, pay-transparency, h1b, remote-work]
configs:
{configs}
---

# {TITLE}

Nightly data on US job postings at Fortune 500 and top tech companies, read from the employers'
own careers pages: open roles, pay transparency, published salary ranges, visa sponsorship
statements and remote share, by company, state, metro, function and role. Snapshot as of {as_of}.

Canonical source, documentation and daily updates: **{base}/open-data**
(search the live jobs at {base}/, or from an AI assistant over MCP: {base}/agents).

## Files

{names}

## Licence

CC BY 4.0. Credit "Fortune 500 Job Board" with a link to {base}/open-data.
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--kaggle-user", default="KAGGLE_USERNAME")
    a = ap.parse_args(argv)
    src, out = Path(a.dist) / "data" / "v1", Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(f.name for f in src.glob("*.csv"))
    if not files:
        raise SystemExit(f"dataset-bundle: no CSVs in {src}; build first")
    for name in files:
        shutil.copy(src / name, out / name)
    as_of = json.loads((src / "summary.json").read_text())["as_of"]
    base = site_url()
    (out / "README.md").write_text(card(base, as_of, files))
    (out / "dataset-metadata.json").write_text(json.dumps({
        "title": TITLE, "id": f"{a.kaggle_user}/{SLUG}", "licenses": [{"name": "CC-BY-4.0"}],
        "subtitle": "Nightly: open roles, published pay, visa sponsorship, remote share",
        "description": card(base, as_of, files).split("---\n", 2)[2],
        "keywords": ["jobs and career", "employment", "income", "business"],
        "resources": [{"path": f, "description": next((d for n, _, d in reports.DATASETS + reports.JOB_LISTS
                                                       if f == n + ".csv"), "")} for f in files],
    }, indent=1))
    print(f"dataset-bundle: {len(files)} CSVs as of {as_of} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
