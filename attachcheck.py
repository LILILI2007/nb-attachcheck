"""Check Markdown image attachments in Jupyter v4 notebooks."""
import argparse
import base64
import binascii
import json
from pathlib import Path
import os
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


def html_issue(bundle):
    """Check the data URL payload selected by nbconvert 7.17.2."""
    order = ("image/svg+xml", "image/png", "image/jpeg")
    mime = next((kind for kind in order if kind in bundle), next(iter(bundle)))
    value = bundle[mime]
    if isinstance(value, list) and all(isinstance(line, str) for line in value):
        value = "".join(value)
    if not isinstance(value, str):
        return "invalid-base64"
    compact = value.translate(str.maketrans("", "", " \t\r\n\f"))
    if mime == "image/svg+xml" and compact.lstrip("\ufeff").startswith("<"):
        return "raw-svg"
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (ValueError, binascii.Error):
        return "invalid-base64"
    if not decoded:
        return "empty-bundle"
    signatures = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
    if mime in signatures and not decoded.startswith(signatures[mime]):
        return "wrong-signature"
    return None


def markdown_collisions(cells, case_insensitive=False):
    """Model the attachment output dictionary of MarkdownExporter."""
    groups = {}
    for number, cell in enumerate(cells, 1):
        if cell["cell_type"] not in ("markdown", "raw"):
            continue
        assets = cell.get("attachments", {})
        if not isinstance(assets, dict):
            raise ValueError(f"Invalid attachments in cell {number}")
        for key in assets:
            basename = os.path.basename(key)
            if basename:
                groups.setdefault(basename, []).append((number, key))
    for basename, group in groups.items():
        winner, name = group[-1]
        for number, key in group[:-1]:
            yield dict(cell=number, name=key, rule="markdown-overwrite",
                       other_cells=[winner], winner_name=name, output_name=basename)


    if case_insensitive:
        # Updating a dictionary value keeps the first insertion position.
        # Only the surviving value for each exact key reaches the writer.
        outputs = {}
        for basename, group in groups.items():
            outputs.setdefault(basename.casefold(), []).append((basename, group[-1]))
        for variants in outputs.values():
            spelling, (winner, name) = variants[-1]
            for _, (number, key) in variants[:-1]:
                yield dict(cell=number, name=key, rule="markdown-case-overwrite",
                           other_cells=[winner], winner_name=name, output_name=spelling)


def inspect(doc, nbconvert_html=False, nbconvert_markdown=False, case_insensitive_output=False):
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
            elif nbconvert_html:
                rule = html_issue(assets[key])
                if rule is None:
                    continue
            else:
                continue
            result["findings"].append(dict(cell=number, name=key, rule=rule,
                other_cells=[n for n in owners.get(key, []) if n != number][:10]))
    if nbconvert_markdown or case_insensitive_output:
        result["findings"].extend(markdown_collisions(doc["cells"], case_insensitive_output))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notebooks", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--nbconvert-markdown", action="store_true",
                        help="flag attachment overwrites during Markdown export")
    parser.add_argument("--case-insensitive-output", action="store_true",
                        help="include Markdown checks and flag case collisions at write time")
    parser.add_argument("--nbconvert-html", action="store_true",
                        help="check strict base64 and PNG/JPEG signatures for HTML export")
    args = parser.parse_args()
    reports = []
    status = 0
    for path in args.notebooks:
        try:
            with path.open("rb") as stream:
                data = stream.read(32 * 1024 * 1024 + 1)
            if len(data) > 32 * 1024 * 1024:
                raise ValueError("Notebook exceeds 32 MiB")
            report = inspect(json.loads(data.decode("utf-8-sig")), args.nbconvert_html,
                             args.nbconvert_markdown, args.case_insensitive_output)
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
                if row["rule"] in ("markdown-overwrite", "markdown-case-overwrite"):
                    print("  Cell", row["cell"], row["rule"], ascii(row["name"]),
                          "overwritten by cell", row["other_cells"][0], ascii(row["winner_name"]),
                          "as", ascii(row["output_name"]))
                    continue
                print("  Cell", row["cell"], row["rule"], ascii(row["name"]),
                      "same name in", row["other_cells"])
    return status


if __name__ == "__main__":
    sys.exit(main())
