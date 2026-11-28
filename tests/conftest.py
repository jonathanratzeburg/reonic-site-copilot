import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The offline tests are written against our sample checklist; Reonic's example checklist
# (data/reonic-challenge, not in git) has its own tests that skip when it isn't unpacked.
os.environ["CHECKLIST_SCHEMA"] = str(ROOT / "data" / "schema.sample.json")
os.environ.setdefault("VISITS_DB", ":memory:")
