"""Measure accuracy on test visits with known answers.

Each case is a folder:
    cases/<name>/transcript.txt   the conversation ("Speaker: text" lines, or Reonic's JSON format)
    cases/<name>/photos.txt       photo file names from Reonic's images folder, one per line
                                  (and/or cases/<name>/photos/*.jpg for your own photos)
    cases/<name>/expected.json    {"items": {"<question label or Reonic id>": {"value": ..., "status": ...,
                                                                               "photos_include": [...]}},
                                   ("status" may be a list of acceptable ones: ["missing", "needs human"])
                                   "flags": ["asbestos", "meter cabinet"]}   # substrings that must appear in flags

The answers in expected.json were decided by a person looking at the photos and writing the
transcript, not by the model being tested.

Run:  uv run python eval.py cases/
Prints per case and overall: value accuracy, status accuracy, required flags found, and how many
evidence quotes are really in the transcript. Every miss is listed.
"""

import asyncio
import json
import pathlib
import sys

import dotenv

dotenv.load_dotenv()

from copilot import engine, schema  # noqa: E402

REONIC_IMAGES = schema.ROOT / "data" / "reonic-challenge" / "data_reonic_big_hack" / "images"


def _eq(a, b) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return sorted(map(str.lower, map(str, a or []))) == sorted(map(str.lower, map(str, b or [])))
    return str(a).strip().lower() == str(b).strip().lower()


def _inside(p: pathlib.Path, root: pathlib.Path) -> bool:
    """A real file under `root`: no symlinks, no `..` escapes. Case files are sent to Gemini,
    so a case folder must never be able to point at other files on this machine."""
    try:
        return not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def _read_case_text(path: pathlib.Path, name: str) -> str:
    p = path / name
    if not p.exists():
        return ""
    if not _inside(p, path):
        sys.exit(f"{path.name}: {name} must be a regular file inside the case folder (no symlinks)")
    return p.read_text()


def _photos(path: pathlib.Path) -> list[pathlib.Path]:
    out = []
    for p in sorted((path / "photos").glob("*")):
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            if not _inside(p, path / "photos"):
                print(f"  skipped {p.name}: not a regular file inside {path.name}/photos (symlink?)")
                continue
            out.append(p)
    listed = path / "photos.txt"
    for line in _read_case_text(path, "photos.txt").splitlines() if listed.exists() else []:
        name = line.split("#")[0].strip()
        if name:
            p = REONIC_IMAGES / name
            if not _inside(p, REONIC_IMAGES):
                sys.exit(f"{path.name}: photo {name} not found in {REONIC_IMAGES} (unpack Reonic's data first; "
                         "names only, no paths or symlinks)")
            out.append(p)
    return out


async def run_case(path: pathlib.Path) -> dict:
    s = schema.load()
    v = engine.Visit(schema=s)
    v.blocks_off = engine.default_blocks_off(s)  # same project scope as the app
    for p in _photos(path):
        engine.add_photo(v, p.name, p.read_bytes())
    v.segments = engine.parse_transcript(_read_case_text(path, "transcript.txt"))
    await engine.run_batch(v)

    exp = json.loads(_read_case_text(path, "expected.json"))
    by_label = {i.label.lower(): i.id for i in v.items}
    got = v.result["items"]
    n = val_n = val_ok = st_n = st_ok = 0
    misses = []
    for key, e in exp.get("items", {}).items():
        iid = key if key in {i.id for i in v.items} else by_label.get(key.lower())
        if iid is None:
            misses.append(f"{key}: no such question in the checklist")
            continue
        n += 1
        g = got.get(iid, {"value": None, "status": "hidden"})
        if "value" in e:
            val_n += 1
            if _eq(g["value"], e["value"]):
                val_ok += 1
            else:
                misses.append(f"{key}: expected {e['value']!r}, got {g['value']!r} ({g['status']})")
        if "photos_include" in e:
            val_n += 1
            have = set(g["value"] or [])
            if set(e["photos_include"]) <= have:
                val_ok += 1
            else:
                misses.append(f"{key}: expected photos {e['photos_include']}, got {sorted(have)}")
        if "status" in e:  # one status, or a list of acceptable ones (e.g. ["missing", "needs human"])
            st_n += 1
            if g["status"] in (e["status"] if isinstance(e["status"], list) else [e["status"]]):
                st_ok += 1
            else:
                misses.append(f"{key}: expected status {e['status']!r}, got {g['status']!r}")
    flag_text = " ".join(f["text"].lower() for f in v.result["flags"])
    req = exp.get("flags", [])
    found = [f for f in req if f.lower() in flag_text]
    misses += [f"flag missing: {f!r}" for f in req if f not in found]
    quotes = [e for r in got.values() for e in r["evidence"] if e.get("type") == "transcript"]
    grounded = sum(1 for q in quotes if engine.find_quote(q["quote"], v.segments, q["segment"]) is not None)
    return {"case": path.name, "questions": n, "value_ok": val_ok, "value_n": val_n, "status_ok": st_ok,
            "status_n": st_n, "flags_ok": len(found), "flags_n": len(req), "quotes_ok": grounded,
            "quotes_n": len(quotes), "misses": misses, "flags": [f["text"] for f in v.result["flags"]]}


def _pct(a, b) -> str:
    return f"{a}/{b} ({a / b:.0%})" if b else "-"


async def main(root: str, verbose: bool):
    if not pathlib.Path(root).is_dir():
        sys.exit(f"No test cases: create {pathlib.Path(root)}/<case>/ with transcript.txt, photos.txt and "
                 "expected.json (see the top of eval.py).")
    cases = [p for p in sorted(pathlib.Path(root).iterdir()) if (p / "expected.json").exists()]
    results = [await run_case(c) for c in cases]
    for r in results:
        print(f"\n{r['case']}: values {_pct(r['value_ok'], r['value_n'])} · status {_pct(r['status_ok'], r['status_n'])}"
              f" · flags {_pct(r['flags_ok'], r['flags_n'])} · quotes grounded {_pct(r['quotes_ok'], r['quotes_n'])}")
        for m in r["misses"]:
            print("   ✗", m)
        if verbose:
            for f in r["flags"]:
                print("   ⚑", f[:150])
    if results:
        tot = {k: sum(r[k] for r in results) for k in ("value_ok", "value_n", "status_ok", "status_n",
                                                         "flags_ok", "flags_n", "quotes_ok", "quotes_n")}
        print(f"\nOVERALL ({len(results)} visits): values {_pct(tot['value_ok'], tot['value_n'])} · "
              f"status {_pct(tot['status_ok'], tot['status_n'])} · flags {_pct(tot['flags_ok'], tot['flags_n'])} · "
              f"quotes grounded {_pct(tot['quotes_ok'], tot['quotes_n'])}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    asyncio.run(main(args[0] if args else "cases", "-v" in sys.argv))
