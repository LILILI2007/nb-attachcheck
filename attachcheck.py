"""Check Markdown image attachments in Jupyter v4 notebooks."""
import argparse
import json
from pathlib import Path
import sys
from urllib.parse import unquote

import mistune


def references(tokens):
    for token in tokens:
        if token["type"] == "image":
            url = token["attrs"]["url"]
            if url.startswith("attachment:"):
                yield url[len("attachment:"):]
        elif "children" in token:
            yield from references(token["children"])


def inspect(doc):
    if not isinstance(doc, dict) or doc.get("nbformat") != 4 or not isinstance(doc.get("cells"), list):
        raise ValueError("Expected a v4 notebook with a cells array")
    markdown = mistune.create_markdown(renderer="ast", plugins=["table", "strikethrough"])
    owners = {}
    rows = []
    for number, cell in enumerate(doc["cells"], 1):
        if not isinstance(cell, dict) or cell.get("cell_type") not in ("code", "raw", "markdown"):
            raise ValueError(f"Invalid cell {number}")
        if cell["cell_type"] != "markdown":
            continue
        source = cell.get("source")
        if isinstance(source, list) and all(isinstance(s, str) for s in source):
            source = "".join(source)
        assets = cell.get("attachments", {})
        if not isinstance(source, str) or not isinstance(assets, dict):
            raise ValueError(f"Invalid Markdown cell {number}")
        for key in assets:
            cells = owners.setdefault(key, [])
            if len(cells) < 11:
                cells.append(number)
        rows.append((number, source, assets))

    result = dict(markdown_cells=len(rows), checked=0, findings=[])
    for number, source, assets in rows:
        for key in sorted(set(references(markdown(source)))):
            result["checked"] += 1
            if key not in assets:
                decoded = unquote(key)
                rule = "encoded-name" if decoded in assets else "missing"
            elif not isinstance(assets[key], dict) or not any(assets[key].values()):
                rule = "empty-bundle"
            else:
                continue
            result["findings"].append(dict(cell=number, name=key, rule=rule,
                other_cells=[n for n in owners.get(key, []) if n != number][:10]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notebooks", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    reports = []
    status = 0
    for path in args.notebooks:
        try:
            with path.open("rb") as stream:
                data = stream.read(32 * 1024 * 1024 + 1)
            if len(data) > 32 * 1024 * 1024:
                raise ValueError("Notebook exceeds 32 MiB")
            report = inspect(json.loads(data.decode("utf-8-sig")))
        except (ValueError, OSError, RecursionError) as exc:
            report = dict(error=str(exc))
            status = 2
        else:
            if report["findings"]:
                status = max(status, 1)
        reports.append(dict(file=str(path), **report))
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        for report in reports:
            print(ascii(report["file"]))
            if "error" in report:
                print("  Error:", ascii(report["error"]))
                continue
            print("  Checked:", report["checked"])
            for row in report["findings"]:
                print("  Cell", row["cell"], row["rule"], ascii(row["name"]),
                      "same name in", row["other_cells"])
    return status


if __name__ == "__main__":
    sys.exit(main())
