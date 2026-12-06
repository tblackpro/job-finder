"""Put evaluator/rubric.md and evaluator/schema.json into dashboard/evaluate.html.

The Evaluate a Posting page carries the rubric and the output schema in its
own code, so it scores by the same rules as the scheduled runs. Run this after
changing either file, then republish the page. The export runs it too.

Usage: python scripts/build_evaluate.py [--check]
--check only reports whether the page is out of date (exit 1 if it is).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PAGE = REPO / "dashboard" / "evaluate.html"
PARTS = {"rubricSrc": REPO / "evaluator" / "rubric.md", "schemaSrc": REPO / "evaluator" / "schema.json"}


def build(text: str) -> str:
    for sid, src in PARTS.items():
        body = src.read_text(encoding="utf-8").replace("</", "<\\/")   # never ends its script early
        pat = re.compile(r'(<script type="[^"]+" id="' + sid + r'">\n)(.*?)(</script>)', re.S)
        if not pat.search(text):
            raise SystemExit(f"dashboard/evaluate.html has lost its {sid} block")
        text = pat.sub(lambda m: m.group(1) + body.rstrip("\n") + "\n" + m.group(3), text, count=1)
    return text


def main(check: bool) -> int:
    old = PAGE.read_text(encoding="utf-8")
    new = build(old)
    if new == old:
        print("dashboard/evaluate.html already has the current rubric and schema")
        return 0
    if check:
        print("dashboard/evaluate.html is out of date: run python scripts/build_evaluate.py")
        return 1
    PAGE.write_text(new, encoding="utf-8", newline="\n")
    print("dashboard/evaluate.html updated; republish the page")
    return 0


if __name__ == "__main__":
    sys.exit(main("--check" in sys.argv))
