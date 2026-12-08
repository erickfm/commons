"""Check the dashboard's hand-written text against its length limits.

    uv run python watch/textcheck.py /path/to/exported/docs

The folder holds the dashboard's documents as JSON files, one folder per collection (leads/,
reported/, updates/, feeds/, meta/summary.json). Text nobody reads is the same as no text, so each
field has a word limit. Anything longer belongs in a document's `detail` field, which the page
only shows when someone asks for it.
"""

import json
import sys
from pathlib import Path

LIMITS = {  # collection: {field: most words}
    "leads": {"title": 10, "outcome": 15, "summary": 60, "next": 25},
    "reported": {"title": 10, "what": 30, "why": 20, "change": 25},
    "updates": {"text": 30},
    "feeds": {"note": 12, "coverage": 8},
    "meta": {"verdict": 35, "blockers": 25},
}


def check(folder: Path) -> list[str]:
    """One line per field that is over its limit."""
    out = []
    for coll, limits in LIMITS.items():
        for p in sorted((folder / coll).glob("*.json")):
            doc = json.loads(p.read_text())
            doc = doc.get("data", doc)
            for field, most in limits.items():
                n = len(str(doc.get(field) or "").split())
                if n > most:
                    out.append(f"{coll}/{p.stem} {field}: {n} words, limit {most}")
    return out


if __name__ == "__main__":
    found = check(Path(sys.argv[1]))
    print("\n".join(found) or "every field is within its limit")
    sys.exit(1 if found else 0)
