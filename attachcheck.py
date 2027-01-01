"""Check Markdown image attachments in Jupyter v4 notebooks."""
import argparse
import base64
import binascii
from html.parser import HTMLParser
import json
from pathlib import Path
import os
import re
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


class ImageTags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = set()

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            src = dict(attrs).get("src")
            if src and src.startswith("attachment:"):
                self.names.add(src[len("attachment:"):])


def raw_images(tokens):
    for token in tokens:
        if token["type"] in ("inline_html", "block_html"):
            parser = ImageTags()
            try:
                parser.feed(token["raw"])
                parser.close()
            except AssertionError as error:
                raise ValueError("Malformed raw HTML") from error
            yield from parser.names
        elif "children" in token:
            yield from raw_images(token["children"])


def selected_payload(bundle):
    """Return the MIME type and compact payload selected by nbconvert 7.17.2."""
    order = ("image/svg+xml", "image/png", "image/jpeg")
    mime = next((kind for kind in order if kind in bundle), next(iter(bundle)))
    value = bundle[mime]
    if isinstance(value, list) and all(isinstance(line, str) for line in value):
        value = "".join(value)
    if not isinstance(value, str):
        return mime, None
    compact = value.translate(str.maketrans("", "", " \t\r\n\f"))
    return mime, compact


def html_issue(bundle):
    mime, compact = selected_payload(bundle)
    if compact is None:
        return "invalid-base64"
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


def unparsed_spaces(tokens):
    """Find simple attachment syntax that survived parsing as adjacent text."""
    run = []
    for token in tokens + [None]:
        if token and token["type"] == "text":
            run.append(token["raw"])
            continue
        if run:
            for match in re.finditer(r"!\[[^\[\]\n]*\]\(attachment:([^()\n]+)\)", "".join(run)):
                name = match[1]
                if " " in name.strip():
                    yield name
            run.clear()
        if token and "children" in token and token["type"] not in ("image", "link"):
            yield from unparsed_spaces(token["children"])


def code_names(cells, stem):
    extensions = {"image/png": ".png", "image/jpeg": ".jpg",
                  "image/svg+xml": ".svg", "application/pdf": ".pdf"}
    for index, cell in enumerate(cells):
        if cell["cell_type"] != "code":
            continue
        outputs = cell.get("outputs", [])
        if not isinstance(outputs, list):
            raise ValueError(f"Invalid outputs in cell {index + 1}")
        for pos, output in enumerate(outputs):
            error = f"Invalid output {pos + 1} in cell {index + 1}"
            if not isinstance(output, dict):
                raise ValueError(error)
            if output.get("output_type") not in ("display_data", "execute_result"):
                continue
            data, meta = output.get("data"), output.get("metadata", {})
            if not isinstance(data, dict) or not isinstance(meta, dict):
                raise ValueError(error)
            filename = meta.get("filename", "")
            if not isinstance(filename, str):
                raise ValueError(error)
            for mime, ext in extensions.items():
                if mime not in data:
                    continue
                if filename:
                    name = os.path.basename(filename)
                    if not name:
                        continue
                    if not name.endswith(ext):
                        name += ext
                else:
                    name = f"{stem}_{index}_{pos}{ext}"
                yield name, (index + 1, name, pos + 1)


def overwrite(rule, source, destination, spelling):
    cell, name, output = source
    winner, winner_name, other_output = destination
    row = dict(cell=cell, name=name, rule=rule, other_cells=[winner],
               winner_name=winner_name, output_name=spelling)
    if output is not None:
        row["output"] = output
    if other_output is not None:
        row["other_output"] = other_output
    return row


def markdown_collisions(cells, case_insensitive=False, output_stem=None):
    """Model output extraction, attachment extraction and disk writes in order."""
    groups = {}
    if output_stem is not None:
        for name, entry in code_names(cells, output_stem):
            if name in groups:
                yield overwrite("duplicate-code-output", entry, groups[name][0], name)
                return  # nbconvert aborts before attachment extraction
            groups[name] = [entry]
    for number, cell in enumerate(cells, 1):
        if cell["cell_type"] not in ("markdown", "raw"):
            continue
        assets = cell.get("attachments", {})
        if not isinstance(assets, dict):
            raise ValueError(f"Invalid attachments in cell {number}")
        for key in assets:
            basename = os.path.basename(key)
            if basename:
                groups.setdefault(basename, []).append((number, key, None))
    for basename, group in groups.items():
        for entry in group[:-1]:
            yield overwrite("markdown-overwrite", entry, group[-1], basename)

    if case_insensitive:
        # Updating a dictionary value keeps the first insertion position.
        outputs = {}
        for basename, group in groups.items():
            outputs.setdefault(basename.casefold(), []).append((basename, group[-1]))
        for variants in outputs.values():
            spelling, winner = variants[-1]
            for _, entry in variants[:-1]:
                yield overwrite("markdown-case-overwrite", entry, winner, spelling)


def execution_counts(doc):
    if not isinstance(doc, dict) or doc.get("nbformat") != 4 or not isinstance(doc.get("cells"), list):
        raise ValueError("Expected a v4 notebook with a cells array")
    findings = []
    checked = 0

    def check(node, required, **location):
        nonlocal checked
        if not required:
            if "execution_count" in node:
                findings.append(dict(**location, rule="unexpected-execution-count"))
            return
        checked += 1
        value = node.get("execution_count")
        if "execution_count" not in node:
            findings.append(dict(**location, rule="missing-execution-count"))
        elif value is not None and (type(value) is not int or value < 0):
            findings.append(dict(**location, rule="invalid-execution-count"))

    for number, cell in enumerate(doc["cells"], 1):
        if not isinstance(cell, dict) or not isinstance(cell.get("cell_type"), str):
            raise ValueError(f"Invalid cell {number}")
        kind = cell["cell_type"]
        if kind in ("markdown", "raw"):
            check(cell, False, cell=number)
        if kind != "code":
            continue
        check(cell, True, cell=number)
        if not isinstance(cell.get("outputs"), list):
            raise ValueError(f"Invalid outputs in cell {number}")
        for position, output in enumerate(cell["outputs"], 1):
            if not isinstance(output, dict) or not isinstance(output.get("output_type"), str):
                raise ValueError(f"Invalid output {position} in cell {number}")
            kind = output["output_type"]
            if kind in ("execute_result", "display_data", "stream", "error"):
                check(output, kind == "execute_result", cell=number, output=position)
    return dict(checked=checked, findings=findings)


def cell_ids(doc, *, schema=False):
    if not isinstance(doc, dict) or doc.get("nbformat") != 4 or not isinstance(doc.get("cells"), list):
        raise ValueError("Expected a v4 notebook with a cells array")
    minor = doc.get("nbformat_minor")
    if type(minor) is not int or minor < 0:
        raise ValueError("Expected a nonnegative nbformat_minor integer")
    first = {}
    findings = []
    for number, cell in enumerate(doc["cells"], 1):
        if not isinstance(cell, dict):
            raise ValueError(f"Invalid cell {number}")
        if schema and minor < 5 and "id" in cell:
            findings.append(dict(cell=number, rule="unexpected-cell-id"))
        key = cell.get("id")
        if "id" not in cell:
            if minor >= 5:
                findings.append(dict(cell=number, rule="missing-cell-id"))
        elif not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
            findings.append(dict(cell=number, rule="invalid-cell-id"))
        elif key in first:
            findings.append(dict(cell=number, rule="duplicate-cell-id", first_cell=first[key]))
        else:
            first[key] = number
    return dict(checked=len(doc["cells"]), findings=findings)


def unique_sources(doc):
    index = {}
    for number, cell in enumerate(doc["cells"], 1):
        source = cell.get("source")
        kind = cell.get("cell_type")
        if isinstance(source, list) and all(isinstance(line, str) for line in source):
            source = "".join(source)
        if not isinstance(source, str) or kind not in ("markdown", "raw", "code"):
            raise ValueError(f"Invalid source or type in cell {number}")
        if source.strip():
            key = (kind, source)
            index[key] = None if key in index else number
    return index


def compare_ids(doc, baseline):
    if cell_ids(baseline)["findings"] or any("id" not in c for c in baseline["cells"]):
        raise ValueError("Baseline requires valid unique IDs in every cell")
    report = cell_ids(doc)
    previous = unique_sources(baseline)
    invalid = {row["cell"] for row in report["findings"]}
    report["compared"] = 0
    for key, number in unique_sources(doc).items():
        old = previous.get(key)
        if not number or not old or number in invalid:
            continue
        current = doc["cells"][number - 1]
        if "id" not in current:
            report["findings"].append(dict(cell=number, rule="missing-cell-id"))
            continue
        report["compared"] += 1
        if current["id"] != baseline["cells"][old - 1]["id"]:
            report["findings"].append(dict(cell=number, rule="changed-cell-id", baseline_cell=old))
    report["findings"].sort(key=lambda row: row["cell"])
    return report


def read_text(path):
    with path.open("rb") as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("File exceeds 32 MiB")
    return data.decode("utf-8-sig")


def inspect(doc, nbconvert_html=False, nbconvert_markdown=False, case_insensitive_output=False,
            output_stem=None):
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
        tokens = markdown(source)
        if nbconvert_html:
            # Mistune turns escaped bangs into plain text too. Be conservative.
            if r"\!" not in source:
                for key in sorted(set(unparsed_spaces(tokens)).intersection(assets)):
                    result["checked"] += 1
                    result["findings"].append(dict(cell=number, name=key, rule="unparsed-space",
                        other_cells=[n for n in owners.get(key, []) if n != number][:10]))
            for key in sorted(set(raw_images(tokens))):
                result["checked"] += 1
                result["findings"].append(dict(cell=number, name=key, rule="raw-html-attachment",
                    other_cells=[n for n in owners.get(key, []) if n != number][:10]))
        for key in sorted(set(references(tokens))):
            result["checked"] += 1
            if key not in assets:
                decoded = unquote(key)
                rule = "encoded-name" if decoded in assets else "missing"
            elif not isinstance(assets[key], dict) or not any(assets[key].values()):
                rule = "empty-bundle"
            elif nbconvert_html:
                rule = html_issue(assets[key])
                if rule is None:
                    decoded = unquote(key, errors="surrogateescape")
                    alternate = assets.get(decoded)
                    if (decoded == key or not isinstance(alternate, dict) or not alternate
                            or selected_payload(assets[key]) == selected_payload(alternate)):
                        continue
                    rule = "ambiguous-name"
            else:
                continue
            result["findings"].append(dict(cell=number, name=key, rule=rule,
                other_cells=[n for n in owners.get(key, []) if n != number][:10]))
    if nbconvert_markdown or case_insensitive_output or output_stem is not None:
        result["findings"].extend(markdown_collisions(doc["cells"], case_insensitive_output,
                                                      output_stem))
    return result


class FragmentIndex:
    """Resolve local links after collecting forward targets, without opening URLs."""

    def __init__(self):
        self.ids = {}
        self.names = {}
        self.links = []
        self.base = False

    def add(self, tag, attrs, position):
        attributes = dict(reversed(attrs))
        if tag == "base" and "href" in attributes:
            self.base = True
        if attributes.get("id"):
            self.ids.setdefault(attributes["id"], []).append(position)
        if tag == "a" and attributes.get("name"):
            self.names.setdefault(attributes["name"], []).append(position)
        if tag in ("a", "area"):
            href = (attributes.get("href") or "").strip(" \t\n\r\f")
            if href.startswith("#"):
                self.links.append((href[1:], position))

    def findings(self):
        for fragment, (line, offset) in self.links:
            row = dict(line=line, column=offset + 1)
            if self.base or ":~:" in fragment:
                yield dict(row, rule="review-fragment")
                continue
            if not fragment:
                continue
            decoded = unquote(fragment)
            targets = (self.ids.get(fragment) or self.names.get(fragment)
                       or self.ids.get(decoded) or self.names.get(decoded))
            if not targets:
                if decoded.lower() != "top":
                    yield dict(row, rule="missing-fragment")
            elif len(targets) > 1:
                yield dict(row, rule="ambiguous-fragment", target_count=len(targets),
                           target_lines=[pos[0] for pos in targets[:2]])


class ExportImages(HTMLParser):
    """Inspect static image sources without resolving or disclosing URLs."""

    def __init__(self, fragments=False, static_assets=False, reveal_media=False):
        super().__init__()
        self.reveal_media = reveal_media
        self.static_assets = static_assets or reveal_media
        self.assets_checked = 0
        self.fragments = FragmentIndex() if fragments else None
        self.checked = 0
        self.document = False
        self.media = []
        self.picture_depth = 0
        self.findings = []

    def handle_endtag(self, tag):
        if self.media and self.media[-1] == tag:
            self.media.pop()
        if tag == "picture" and self.picture_depth:
            self.picture_depth -= 1

    def report(self, rule):
        line, offset = self.getpos()
        self.findings.append(dict(rule=rule, line=line, column=offset + 1))

    def check_asset(self, tag, attrs):
        if tag == "video":
            self.check_reference("poster", "poster", attrs, optional=True)
        if tag in ("script", "iframe", "audio", "video"):
            if tag == "iframe" and any(k == "srcdoc" for k, _ in attrs):
                return
            kind, key = tag, "src"
        elif tag in ("source", "track") and self.media and not self.picture_depth:
            kind, key = self.media[-1] if tag == "source" else "track", "src"
        elif tag == "link" and any(k == "rel" and "stylesheet" in (v or "").lower().split()
                                   for k, v in attrs):
            kind, key = "stylesheet", "href"
        else:
            return
        self.check_reference(kind, key, attrs, optional=tag in ("script", "iframe", "audio", "video"))

    def check_reference(self, kind, key, attrs, optional=False):
        values = [(v or "").strip() for k, v in attrs if k == key]
        if optional and not values:
            return
        self.assets_checked += 1
        if len(values) > 1:
            self.report("duplicate-" + kind)
        elif not values or not values[0]:
            self.report("missing-" + kind)
        elif kind == "iframe" and values[0].lower() == "about:blank":
            return
        elif kind == "background-video" and values[0][:5].lower() == "data:":
            self.report("review-background-video")
        elif values[0][:5].lower() != "data:":
            self.report("unembedded-" + kind)

    def slide_attributes(self, tag, attrs):
        if tag == "section":
            for kind in ("background-image", "background-video", "background-iframe"):
                self.check_reference(kind, "data-" + kind, attrs, optional=True)
        if tag not in ("img", "video", "audio", "iframe") and not (
                tag == "source" and self.media and not self.picture_depth):
            return attrs
        if not any(k == "src" for k, _ in attrs):
            return [("src" if k == "data-src" else k, value) for k, value in attrs]
        self.check_reference("lazy-" + tag, "data-src", attrs, optional=True)
        return attrs

    def handle_starttag(self, tag, attrs):
        if self.reveal_media:
            attrs = self.slide_attributes(tag, attrs)
        if self.static_assets:
            if tag in ("audio", "video"):
                self.media.append(tag)
            self.check_asset(tag, attrs)
        if self.fragments:
            self.fragments.add(tag, attrs, self.getpos())
        if tag == "html":
            self.document = True
        if tag == "picture":
            self.picture_depth += 1
        if tag != "img" and not (tag == "source" and self.picture_depth):
            return
        alternate = any(key == "srcset" and value and value.strip() for key, value in attrs)
        if tag == "source":
            if alternate:
                self.report("review-srcset")
            return
        self.checked += 1
        sources = [(value or "").strip() for key, value in attrs if key == "src"]
        rules = []
        if len(sources) > 1:
            rules.append("duplicate-src")
        elif not sources or not sources[0]:
            rules.append("missing-src")
        elif sources[0][:11].lower() != "data:image/":
            rules.append("unembedded-src")
        if alternate:
            rules.append("review-srcset")
        for rule in rules:
            self.report(rule)


def inspect_export(text, fragments=False, static_assets=False, reveal_media=False):
    parser = ExportImages(fragments, static_assets, reveal_media)
    try:
        parser.feed(text)
        parser.close()
    except AssertionError as error:
        raise ValueError("Malformed HTML") from error
    if not parser.document:
        raise ValueError("Expected an exported document with an html start tag")
    report = dict(checked=parser.checked, findings=parser.findings)
    if parser.static_assets:
        report["assets_checked"] = parser.assets_checked
    if parser.fragments:
        report["fragments_checked"] = len(parser.fragments.links)
        report["findings"].extend(parser.fragments.findings())
    return report


WIDGET_STATE = "application/vnd.jupyter.widget-state+json"
WIDGET_VIEW = "application/vnd.jupyter.widget-view+json"


def model_references(value):
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(reversed(item.values()))
        elif isinstance(item, list):
            stack.extend(reversed(item))
        elif isinstance(item, str) and item.startswith("IPY_MODEL_"):
            yield item[len("IPY_MODEL_"):]


def dependency_findings(state, roots):
    """Follow each reachable ID once, keeping the nearest view as a witness."""
    seen = set(roots)
    queue = [(model, cell, output, 0) for model, (cell, output) in roots.items()]
    counts = {}
    for model, cell, output, depth in queue:
        for child in model_references(state[model]["state"]):
            if child in seen:
                continue
            seen.add(child)
            entry = state.get(child)
            if child not in state:
                rule = "missing-widget-dependency"
            elif not isinstance(entry, dict) or not isinstance(entry.get("state"), dict):
                rule = "invalid-widget-dependency"
            else:
                queue.append((child, cell, output, depth + 1))
                continue
            key = cell, output, depth + 1, rule
            counts[key] = counts.get(key, 0) + 1
    return [dict(cell=c, output=o, depth=d, rule=r, count=n)
            for (c, o, d, r), n in counts.items()]


def widget_views(doc, dependencies=False):
    """Audit persisted widget views without executing any notebook code."""
    if not isinstance(doc, dict) or doc.get("nbformat") != 4 or not isinstance(doc.get("cells"), list):
        raise ValueError("Expected a v4 notebook with a cells array")
    metadata = doc.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("Invalid notebook metadata")
    roots = {}
    widgets = metadata.get("widgets")
    bundle = widgets.get(WIDGET_STATE) if isinstance(widgets, dict) else None
    state = bundle.get("state") if isinstance(bundle, dict) else None
    findings = []
    if widgets is not None and not isinstance(state, dict):
        findings.append(dict(rule="invalid-widget-state"))
    checked = 0
    for cell_no, cell in enumerate(doc["cells"], 1):
        if not isinstance(cell, dict) or cell.get("cell_type") not in ("code", "markdown", "raw"):
            raise ValueError(f"Invalid cell {cell_no}")
        if cell["cell_type"] != "code":
            continue
        outputs = cell.get("outputs")
        if not isinstance(outputs, list):
            raise ValueError(f"Invalid outputs in cell {cell_no}")
        for number, output in enumerate(outputs, 1):
            if not isinstance(output, dict) or not isinstance(output.get("data", {}), dict):
                raise ValueError(f"Invalid output {number} in cell {cell_no}")
            data = output.get("data", {})
            if WIDGET_VIEW not in data:
                continue
            checked += 1
            view = data[WIDGET_VIEW]
            model = view.get("model_id") if isinstance(view, dict) else None
            if not isinstance(model, str) or not model.strip():
                rule = "invalid-widget-view"
            elif not isinstance(state, dict) or model not in state:
                rule = "missing-widget-model"
            elif not isinstance(state[model], dict) or not isinstance(state[model].get("state"), dict):
                rule = "invalid-widget-model"
            else:
                if dependencies:
                    roots.setdefault(model, (cell_no, number))
                continue
            findings.append(dict(rule=rule, cell=cell_no, output=number))
    if roots:
        findings.extend(dependency_findings(state, roots))
    return dict(checked=checked, findings=findings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notebooks", nargs="+", type=Path, metavar="FILE")
    parser.add_argument("--id-baseline", type=Path, metavar="OLD",
                        help="compare IDs of unique unchanged cells against OLD (implies --cell-ids)")
    parser.add_argument("--execution-counts", action="store_true",
                        help="check execution_count fields in code cells and their outputs")
    parser.add_argument("--id-schema", action="store_true",
                        help="also flag IDs in notebook formats 4.0 to 4.4 (implies --cell-ids)")
    parser.add_argument("--cell-ids", action="store_true",
                        help="check original notebook cell IDs before automatic repair")
    parser.add_argument("--exported-html", action="store_true",
                        help="inspect static img sources in exported HTML instead of notebooks")
    parser.add_argument("--fragments", action="store_true",
                        help="also check fragment-only links in --exported-html")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--widget-dependencies", action="store_true",
                        help="follow saved IPY_MODEL_ references (implies --widget-views)")
    parser.add_argument("--widget-views", action="store_true",
                        help="check saved widget views and notebook state only")
    parser.add_argument("--nbconvert-markdown", action="store_true",
                        help="flag attachment overwrites during Markdown export")
    parser.add_argument("--case-insensitive-output", action="store_true",
                        help="include Markdown checks and flag case collisions at write time")
    parser.add_argument("--include-code-outputs", action="store_true",
                        help="include Markdown checks and compare extracted code output filenames")
    parser.add_argument("--nbconvert-html", action="store_true",
                        help="check raw image tags, strict base64 and PNG/JPEG signatures for HTML export")
    parser.add_argument("--reveal-media", action="store_true",
                        help="check reveal.js lazy media and slide backgrounds (implies --static-assets)")
    parser.add_argument("--static-assets", action="store_true",
                        help="also check script, stylesheet, iframe and media references in --exported-html")
    args = parser.parse_args()
    if args.execution_counts and any(value for key, value in vars(args).items()
                                     if key not in ("notebooks", "json", "execution_counts")):
        parser.error("Use --execution-counts separately from other checks")
    if args.id_schema:
        if args.id_baseline:
            parser.error("Use --id-schema separately from --id-baseline")
        args.cell_ids = True
    if args.id_baseline:
        if len(args.notebooks) != 1:
            parser.error("--id-baseline requires one current notebook")
        args.cell_ids = True
    if args.cell_ids and (args.exported_html or args.widget_views or args.widget_dependencies
                          or args.nbconvert_html or args.nbconvert_markdown
                          or args.case_insensitive_output or args.include_code_outputs):
        parser.error("Use --cell-ids separately from other checks")
    if args.reveal_media:
        if not args.exported_html:
            parser.error("--reveal-media requires --exported-html")
        args.static_assets = True
    if args.static_assets and not args.exported_html:
        parser.error("--static-assets requires --exported-html")
    if args.fragments and not args.exported_html:
        parser.error("--fragments requires --exported-html")
    if args.widget_dependencies:
        args.widget_views = True
    if args.exported_html and args.widget_views:
        parser.error("Choose either --exported-html or --widget-views")
    if (args.exported_html or args.widget_views) and (args.nbconvert_html or args.nbconvert_markdown
                                                      or args.case_insensitive_output or args.include_code_outputs):
        parser.error("Use --exported-html or --widget-views separately from attachment checks")
    reports = []
    status = 0
    for path in args.notebooks:
        try:
            text = read_text(path)
            if args.id_baseline:
                try:
                    report = compare_ids(json.loads(text), json.loads(read_text(args.id_baseline)))
                except (ValueError, OSError, RecursionError) as exc:
                    raise ValueError(f"ID comparison failed: {exc}") from exc
            elif args.execution_counts:
                report = execution_counts(json.loads(text))
            elif args.cell_ids:
                report = cell_ids(json.loads(text), schema=args.id_schema)
            elif args.exported_html:
                report = inspect_export(text, args.fragments, args.static_assets, args.reveal_media)
            elif args.widget_views:
                report = widget_views(json.loads(text), args.widget_dependencies)
            else:
                report = inspect(json.loads(text), args.nbconvert_html,
                                 args.nbconvert_markdown, args.case_insensitive_output,
                                 path.stem if args.include_code_outputs else None)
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
            if "compared" in report:
                print("  IDs compared:", report["compared"])
            if "assets_checked" in report:
                print("  Additional asset references:", report["assets_checked"])
            for row in report["findings"]:
                if args.execution_counts:
                    location = f" output {row['output']}" if "output" in row else ""
                    print(f"  Cell {row['cell']}{location}", row["rule"])
                    continue
                if args.cell_ids:
                    detail = f" first in cell {row['first_cell']}" if "first_cell" in row else ""
                    if "baseline_cell" in row:
                        detail = f" baseline cell {row['baseline_cell']}"
                    print("  Cell", row["cell"], row["rule"] + detail)
                    continue
                if args.widget_views:
                    if "depth" in row:
                        print("  Cell", row["cell"], "output", row["output"], row["rule"],
                              "depth", row["depth"], "count", row["count"])
                    elif "cell" in row:
                        print("  Cell", row["cell"], "output", row["output"], row["rule"])
                    else:
                        print("  Notebook", row["rule"])
                    continue
                if args.exported_html:
                    print("  Line", row["line"], "column", row["column"], row["rule"])
                    if "target_lines" in row:
                        print("    First two target lines:", *row["target_lines"])
                    continue
                if row["rule"] == "duplicate-code-output":
                    print("  Cell", row["cell"], "output", row["output"], row["rule"],
                          ascii(row["name"]), "first in cell", row["other_cells"][0],
                          "output", row["other_output"])
                    continue
                if row["rule"] in ("markdown-overwrite", "markdown-case-overwrite"):
                    source = f"Cell {row['cell']}"
                    target = f"cell {row['other_cells'][0]}"
                    if "output" in row:
                        source += f" output {row['output']}"
                    if "other_output" in row:
                        target += f" output {row['other_output']}"
                    print(" ", source, row["rule"], ascii(row["name"]), "overwritten by",
                          target, ascii(row["winner_name"]), "as", ascii(row["output_name"]))
                    continue
                print("  Cell", row["cell"], row["rule"], ascii(row["name"]),
                      "same name in", row["other_cells"])
    return status


if __name__ == "__main__":
    sys.exit(main())
