"""Measure accuracy on test cases with known answers.

Each case is a folder:
    cases/<name>/photos/*.jpg
    cases/<name>/transcript.txt
    cases/<name>/expected.json   {"items": {"<item_id>": {"value": ..., "status": "filled|missing|conflict"}},
                                  "flags": ["asbestos", "meter cabinet"]}   # substrings that must appear in flags

Run:  uv run python eval.py cases/
Prints per-case and overall: value accuracy, status accuracy, required flags found,
and how many evidence quotes are grounded in the transcript.
"""

import asyncio
import json
import pathlib
import sys

import dotenv

dotenv.load_dotenv()

from copilot import engine, schema  # noqa: E402


def _eq(a, b) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return sorted(map(str.lower, map(str, a or []))) == sorted(map(str.lower, map(str, b or [])))
    return str(a).strip().lower() == str(b).strip().lower()


async def run_case(path: pathlib.Path) -> dict:
    v = engine.Visit(schema=schema.load())
    for p in sorted((path / "photos").glob("*")):
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            engine.add_photo(v, p.name, p.read_bytes())
    t = path / "transcript.txt"
    v.segments = engine.parse_transcript(t.read_text() if t.exists() else "")
    await engine.run_batch(v)
    exp = json.loads((path / "expected.json").read_text())
    got = v.result["items"]
    n = val_ok = st_ok = 0
    misses = []
    for iid, e in exp.get("items", {}).items():
        n += 1
        g = got.get(iid, {"value": None, "status": "hidden"})
        if "value" in e and _eq(g["value"], e["value"]):
            val_ok += 1
        elif "value" in e:
            misses.append(f"{iid}: expected {e['value']!r}, got {g['value']!r} ({g['status']})")
        if e.get("status", "filled") == g["status"]:
            st_ok += 1
    flag_text = " ".join(f["text"].lower() for f in v.result["flags"])
    req = exp.get("flags", [])
    found = [f for f in req if f.lower() in flag_text]
    quotes = [e for r in got.values() for e in r["evidence"] if e.get("type") == "transcript"]
    grounded = sum(1 for q in quotes if engine.find_quote(q["quote"], v.segments, q["segment"]) is not None)
    return {"case": path.name, "items": n, "value_acc": val_ok / max(n, 1), "status_acc": st_ok / max(n, 1),
            "flags_found": f"{len(found)}/{len(req)}", "quotes_grounded": f"{grounded}/{len(quotes)}",
            "misses": misses}


async def main(root: str):
    cases = [p for p in sorted(pathlib.Path(root).iterdir()) if (p / "expected.json").exists()]
    results = [await run_case(c) for c in cases]
    for r in results:
        print(f"\n{r['case']}: values {r['value_acc']:.0%} · status {r['status_acc']:.0%} · "
              f"flags {r['flags_found']} · quotes grounded {r['quotes_grounded']}")
        for m in r["misses"]:
            print("   ✗", m)
    if results:
        print(f"\nOVERALL values {sum(r['value_acc'] for r in results) / len(results):.0%} · "
              f"status {sum(r['status_acc'] for r in results) / len(results):.0%} over {len(results)} cases")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "cases"))
