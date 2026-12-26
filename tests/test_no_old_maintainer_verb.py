"""Nothing under src/ or docs/ names `atom maintainer`, or calls it by argv."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = re.compile(r'atom maintainer|\["maintainer", "(?!start)|^\s*"maintainer", "')


def test_no_old_maintainer_verb():
    hits = []
    for top in ("src", "docs"):
        for path in sorted((ROOT / top).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if OLD.search(line) and 'agent_' not in line:
                    hits.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert not hits, "\n".join(hits)
