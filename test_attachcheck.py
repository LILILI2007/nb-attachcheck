import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from attachcheck import cell_ids, compare_ids, execution_counts, html_issue, inspect, inspect_export


class ExecutionCounts(unittest.TestCase):
    def test_both_missing(self):
        cell = dict(cell_type="code", outputs=[dict(output_type="stream"),
                                               dict(output_type="execute_result")])
        result = execution_counts(dict(nbformat=4, cells=[dict(cell_type="markdown"), cell]))
        self.assertEqual(result, dict(checked=2, findings=[
            dict(cell=2, rule="missing-execution-count"),
            dict(cell=2, output=2, rule="missing-execution-count")]))

    def test_values(self):
        for value in (None, 0, 7, -1, False, True, 1.0, 1.5, "PRIVATE", [], {}):
            result = dict(output_type="execute_result", execution_count=value)
            cell = dict(cell_type="code", execution_count=value, outputs=[result])
            report = execution_counts(dict(nbformat=4, cells=[cell]))
            expected = 0 if value is None or type(value) is int and value >= 0 else 2
            self.assertEqual([r["rule"] for r in report["findings"]],
                             ["invalid-execution-count"] * expected)
            self.assertNotIn("PRIVATE", str(report))

    def test_unexpected(self):
        outputs = [dict(output_type=t, execution_count=None)
                   for t in ("error", "display_data", "stream", "custom")]
        doc = dict(nbformat=4, cells=[dict(cell_type="raw", execution_count=2),
                                     dict(cell_type="code", execution_count=0, outputs=outputs)])
        report = execution_counts(doc)
        self.assertEqual(report["checked"], 1)
        self.assertEqual([r["rule"] for r in report["findings"]], ["unexpected-execution-count"] * 4)

    def test_malformed(self):
        for cell in (None, {}, dict(cell_type="code"), dict(cell_type="code", outputs=[{}])):
            with self.assertRaises(ValueError):
                execution_counts(dict(nbformat=4, cells=[cell]))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.ipynb"
            path.write_text(json.dumps(dict(nbformat=4, cells=[
                dict(cell_type="code", source="PRIVATE", outputs=[dict(output_type="execute_result")])])))
            cmd = [sys.executable, "-B", Path(__file__).with_name("attachcheck.py"),
                   "--execution-counts", path]
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(b"Cell 1 output 1 missing-execution-count", result.stdout)
            self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)
            self.assertEqual(subprocess.run(cmd + ["--cell-ids"], capture_output=True).returncode, 2)


class CellIDs(unittest.TestCase):
    def test_id_schema(self):
        for minor in range(5):
            doc = dict(nbformat=4, nbformat_minor=minor, cells=[
                {}, {"id": "a"}, {"id": "a"}, {"id": None}])
            self.assertEqual(cell_ids(doc, schema=True)["findings"], [
                dict(cell=2, rule="unexpected-cell-id"),
                dict(cell=3, rule="unexpected-cell-id"),
                dict(cell=3, rule="duplicate-cell-id", first_cell=2),
                dict(cell=4, rule="unexpected-cell-id"),
                dict(cell=4, rule="invalid-cell-id")])

    def test_schema_modern(self):
        for minor in (5, 6):
            doc = dict(nbformat=4, nbformat_minor=minor, cells=[{}, {"id": "a"}])
            self.assertEqual(cell_ids(doc, schema=True)["findings"],
                             [dict(cell=1, rule="missing-cell-id")])

    def test_schema_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.ipynb"
            path.write_text(json.dumps(dict(nbformat=4, nbformat_minor=4, cells=[dict(id="PRIVATE")])))
            cmd = [sys.executable, "-B", Path(__file__).with_name("attachcheck.py"),
                   "--id-schema", path]
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(b"Cell 1 unexpected-cell-id", result.stdout)
            self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)
            for options in (["--id-baseline", path], ["--execution-counts"], ["--widget-views"]):
                self.assertEqual(subprocess.run(cmd + options, capture_output=True).returncode, 2)


    def test_mixed(self):
        cells = [{"id": "X_1"}, {}, {"id": "x_1"}, {"id": "X_1"}, {"id": "X_1"}]
        self.assertEqual(cell_ids(dict(nbformat=4, nbformat_minor=5, cells=cells)),
                         dict(checked=5, findings=[
                             dict(cell=2, rule="missing-cell-id"),
                             dict(cell=4, rule="duplicate-cell-id", first_cell=1),
                             dict(cell=5, rule="duplicate-cell-id", first_cell=1)]))

    def test_legacy(self):
        cells = [{}, {"id": "-" * 64}]
        self.assertEqual(cell_ids(dict(nbformat=4, nbformat_minor=4, cells=cells)),
                         dict(checked=2, findings=[]))

    def test_invalid(self):
        cells = [{"id": v} for v in ("", [], None, "x\n", "é", "a.b", "a" * 65)]
        result = cell_ids(dict(nbformat=4, nbformat_minor=5, cells=cells))
        self.assertEqual([x["rule"] for x in result["findings"]], ["invalid-cell-id"] * 7)

    def test_structure(self):
        for minor in (None, -1, True, "5"):
            with self.assertRaises(ValueError):
                cell_ids(dict(nbformat=4, nbformat_minor=minor, cells=[]))


class Baseline(unittest.TestCase):
    @staticmethod
    def doc(*pairs):
        return dict(nbformat=4, nbformat_minor=5, cells=[
            dict(cell_type="code", source=src, id=key) for src, key in pairs])

    def test_reordered(self):
        old = self.doc(("a", "x"), ("bc", "y"))
        new = self.doc((["b", "c"], "z"), ("a", "x"))
        self.assertEqual(compare_ids(new, old), dict(checked=2, compared=2, findings=[
            dict(cell=1, rule="changed-cell-id", baseline_cell=2)]))

    def test_skip_ambiguous(self):
        old = self.doc(("a", "x"), ("a", "y"), ("b", "z"), (" ", "q"), ("c", "p"))
        new = self.doc(("a", "s"), ("b", "t"), ("b", "u"), (" ", "v"), ("c", "w"))
        new["cells"][-1]["cell_type"] = "raw"
        for a, b in [(old, new), (new, old)]:
            self.assertEqual(compare_ids(a, b), dict(checked=5, compared=0, findings=[]))

    def test_invalid(self):
        old = self.doc(("a", "x"))
        for bad in [self.doc(("a", "x"), ("b", "x")), self.doc(([1], "y"))]:
            with self.assertRaises(ValueError):
                compare_ids(old, bad)
        new = self.doc(("a", ""))
        self.assertEqual(compare_ids(new, old)["findings"], [dict(cell=1, rule="invalid-cell-id")])

    def test_missing(self):
        old = self.doc(("a", "x"))
        new = self.doc(("a", "y"))
        del new["cells"][0]["id"]
        for minor in [4, 5]:
            new["nbformat_minor"] = minor
            self.assertEqual(compare_ids(new, old)["findings"], [dict(cell=1, rule="missing-cell-id")])


class RevealMedia(unittest.TestCase):
    def test_lazy(self):
        text = ('<html><img data-src="data:image/png,abc"><iframe data-src="private"></iframe>'
                '<audio><source data-src="data:audio/wav,abc"></audio><video data-src="file"></video>')
        report = inspect_export(text, reveal_media=True)
        self.assertNotIn("private", str(report))
        self.assertEqual(report["assets_checked"], 3)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["unembedded-iframe", "unembedded-video"])
        self.assertEqual(inspect_export(text)["findings"][0]["rule"], "missing-src")

    def test_placeholder(self):
        text = ('<html><img src="data:image/png,abc" data-src="private">'
                '<video><source src="movie" data-src="other"></video>')
        report = inspect_export(text, reveal_media=True)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["unembedded-lazy-img", "unembedded-lazy-source", "unembedded-video"])

    def test_backgrounds(self):
        text = ('<html><section data-background-image="cover" data-background-video="data:video/mp4,abc"'
                ' data-background-iframe="https://example.org"></section><section data-background="blue">')
        report = inspect_export(text, reveal_media=True)
        self.assertEqual(report["assets_checked"], 3)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["unembedded-background-image", "review-background-video",
                          "unembedded-background-iframe"])

    def test_invalid(self):
        text = '<html><img data-src data-src="two"><section data-background-video=""><script src="cdn"></script>'
        report = inspect_export(text, reveal_media=True)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["duplicate-src", "missing-background-video", "unembedded-script"])


class StaticAssets(unittest.TestCase):
    def test_media(self):
        text = ('<html><video src="private.mp4" poster="cover.jpg">'
                '<track src="captions.vtt"></video><audio src="sound.wav"></audio>')
        self.assertEqual(inspect_export(text)["findings"], [])
        report = inspect_export(text, static_assets=True)
        self.assertEqual(report["assets_checked"], 4)
        self.assertNotIn("private", str(report))
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["unembedded-poster", "unembedded-video", "unembedded-track", "unembedded-audio"])

    def test_media_sources(self):
        text = ('<html><video><source src="data:video/mp4,abc"><source src="clip.webm"></video>'
                '<audio><source src="a.wav"/></audio><source src="ignored">'
                '<picture><source srcset="image.jpg"></picture>')
        report = inspect_export(text, static_assets=True)
        self.assertEqual(report["assets_checked"], 3)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["unembedded-video", "unembedded-audio", "review-srcset"])

    def test_media_invalid(self):
        text = '<html><audio src=""></audio><video poster><source src=a SRC=b><track></video>'
        report = inspect_export(text, static_assets=True)
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["missing-audio", "missing-poster", "duplicate-video", "missing-track"])

    def test_media_inline(self):
        text = ('<html><video poster="data:image/png,abc"><source src="DATA:video/mp4,abc">'
                '<track src="data:text/vtt,abc"></video><audio src="data:audio/wav,abc"></audio>')
        self.assertEqual(inspect_export(text, static_assets=True),
                         dict(checked=0, assets_checked=4, findings=[]))


    def test_plot_frame(self):
        text = '<html>\n  <iframe src="iframe_figures/figure_0.html"></iframe>'
        self.assertEqual(inspect_export(text), dict(checked=0, findings=[]))
        self.assertEqual(inspect_export(text, static_assets=True), dict(
            checked=0, assets_checked=1,
            findings=[dict(rule="unembedded-iframe", line=2, column=3)]))

    def test_frame_overrides(self):
        text = ('<html><iframe src="ignored" srcdoc="&lt;p&gt;x"></iframe>'
                '<iframe></iframe><iframe src=" ABOUT:blank "></iframe>'
                '<iframe src="data:text/html,inline"></iframe>')
        self.assertEqual(inspect_export(text, static_assets=True),
                         dict(checked=0, assets_checked=2, findings=[]))

    def test_frame_diagnostics(self):
        text = ('<html><iframe src=""></iframe><iframe src=a SRC=b></iframe>'
                '<IFRAME SRC="https://private.invalid/secret"></IFRAME>')
        report = inspect_export(text, static_assets=True)
        self.assertEqual(report["assets_checked"], 3)
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual([x["rule"] for x in report["findings"]],
                         ["missing-iframe", "duplicate-iframe", "unembedded-iframe"])

    def test_private_sources(self):
        text = ('<html>\n<script src="//private/path"></script>\n'
                '<link REL="alternate StyleSheet" href="private.css">')
        self.assertEqual(inspect_export(text), {"checked": 0, "findings": []})
        report = inspect_export(text, static_assets=True)
        self.assertEqual(report["assets_checked"], 2)
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["findings"], [
            dict(line=2, column=1, rule="unembedded-script"),
            dict(line=3, column=1, rule="unembedded-stylesheet")])

    def test_inline_and_other_links(self):
        report = inspect_export('<html><script>run()</script><link rel=icon href=a>'
                                '<script src=" DATA:text/javascript,"></script>'
                                '<link rel=stylesheet href="data:text/css,">', static_assets=True)
        self.assertEqual(report, dict(checked=0, assets_checked=2, findings=[]))

    def test_attributes(self):
        result = inspect_export('<html><script src></script><script src=a src=b></script>'
                                '<link rel=stylesheet><link rel=stylesheet href=a href=b>',
                                static_assets=True)
        self.assertEqual([x["rule"] for x in result["findings"]],
                         ["missing-script", "duplicate-script",
                          "missing-stylesheet", "duplicate-stylesheet"])

    def test_together(self):
        result = inspect_export('<html><script src=a></script><img src=b><a href="#absent">',
                                fragments=True, static_assets=True)
        self.assertEqual([x["rule"] for x in result["findings"]],
                         ["unembedded-script", "unembedded-src", "missing-fragment"])


def md(source, **items):
    return dict(cell_type="markdown", source=source, attachments=items, metadata={})


def notebook(*cells):
    return dict(nbformat=4, nbformat_minor=4, metadata={}, cells=list(cells))


class WidgetTests(unittest.TestCase):
    def run_doc(self, doc, code, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "widget.ipynb"
            path.write_text(json.dumps(doc), encoding="utf-8")
            tool = Path(__file__).with_name("attachcheck.py")
            result = subprocess.run([sys.executable, "-I", tool, "--widget-views", path, *flags],
                                    capture_output=True)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)
            if "--json" in flags:
                return json.loads(result.stdout)[0]
            return result.stdout

    def example(self, model="PRIVATE"):
        data = {"application/vnd.jupyter.widget-view+json": {"model_id": model},
                "text/plain": "PRIVATE"}
        return notebook(md(""), dict(cell_type="code", outputs=[
            dict(output_type="stream", text="PRIVATE"),
            dict(output_type="display_data", data=data)]))

    def save(self, doc, obj):
        doc["metadata"]["widgets"] = {"application/vnd.jupyter.widget-state+json": obj}
        return doc

    def test_model(self):
        good = self.save(self.example(), dict(state={"PRIVATE": dict(state={})}))
        self.assertEqual(self.run_doc(good, 0, "--json")["checked"], 1)
        self.assertIn(b"invalid-widget-model", self.run_doc(
            self.save(self.example(), dict(state={"PRIVATE": None})), 1))

    def test_missing(self):
        expected = [dict(cell=2, output=2, rule="missing-widget-model")]
        for doc in (self.example(), self.save(self.example(), dict(state={}))):
            self.assertEqual(self.run_doc(doc, 1, "--json")["findings"], expected)

    def test_nested_dependencies(self):
        models = {
            "PRIVATE": dict(state={"children": ["IPY_MODEL_B", "IPY_MODEL_B"]}),
            "B": dict(state={"nested": [{"style": "IPY_MODEL_PRIVATE_missing"}],
                             "other": "IPY_MODEL_X", "parent": "IPY_MODEL_PRIVATE"}),
            "unrelated": dict(state={"unused": "IPY_MODEL_unused"}),
        }
        doc = self.save(self.example(), dict(state=models))
        self.run_doc(doc, 0)
        args = ["--widget-dependencies"]
        self.assertIn(b"depth 2 count 2", self.run_doc(doc, 1, *args))
        result = self.run_doc(doc, 1, *args, "--json")
        self.assertEqual(result["findings"], [dict(rule="missing-widget-dependency",
                                                   depth=2, count=2, cell=2, output=2)])
        models["X"] = {}
        models["PRIVATE_missing"] = dict(state={})
        self.assertIn(b"invalid-widget-dependency", self.run_doc(doc, 1, *args))
        models["X"] = dict(state={})
        self.run_doc(doc, 0, *args)

    def test_dependency_depth(self):
        models = {str(i): dict(state={"next": "IPY_MODEL_" + str(i+1)}) for i in range(1600)}
        doc = self.save(self.example("0"), dict(state=models))
        result = self.run_doc(doc, 1, "--widget-dependencies", "--json")
        self.assertEqual(result["findings"][0]["depth"], 1600)
        doc["cells"].append(self.example("1599")["cells"][1])
        result = self.run_doc(doc, 1, "--widget-dependencies", "--json")
        self.assertEqual(result["findings"], [dict(rule="missing-widget-dependency",
                                                   depth=1, count=1, cell=3, output=2)])

    def test_invalid_metadata(self):
        self.assertIn(b"invalid-widget-state", self.run_doc(self.save(notebook(), {}), 1))
        result = self.run_doc(self.save(self.example([]), dict(state=[])), 1, "--json")
        self.assertEqual([r["rule"] for r in result["findings"]],
                         ["invalid-widget-state", "invalid-widget-view"])

    def test_inputs(self):
        self.run_doc(notebook(dict(cell_type="code", outputs=[None])), 2)
        self.run_doc(self.example(), 2, "--exported-html")
        self.run_doc(self.example(), 2, "--nbconvert-html")
        self.assertEqual(self.run_doc(notebook(), 0, "--json")["checked"], 0)


def plot(filename="", mime="image/png"):
    return dict(output_type="display_data", data={mime: "payload"},
                metadata={"filename": filename})


def code(*outputs):
    return dict(cell_type="code", outputs=list(outputs))


class RawHTMLTests(unittest.TestCase):
    def test_block(self):
        doc = notebook(md('<div><IMG width="10" SRC="attachment:a&amp;b"></div>'),
                       md("", **{"a&b": {}}))
        self.assertEqual(inspect(doc)["checked"], 0)
        row, = inspect(doc, nbconvert_html=True)["findings"]
        self.assertEqual(row, dict(cell=1, name="a&b", rule="raw-html-attachment", other_cells=[2]))

    def test_inline(self):
        doc = notebook(md('text <img src="attachment:p"> <img src="attachment:p"> ![](attachment:p)',
                          p={"image/png": "iVBORw0KGgo="}))
        report = inspect(doc, nbconvert_html=True)
        self.assertEqual(report["checked"], 2)
        self.assertEqual([r["rule"] for r in report["findings"]], ["raw-html-attachment"])

    def test_examples(self):
        doc = notebook(md('`<img src="attachment:a">`'),
                       md('~~~html\n<img src="attachment:b">\n~~~'),
                       md('<!-- <img src="attachment:c"> -->'),
                       md('<img src="url"><img data-src="attachment:d"><img src>'))
        self.assertEqual(inspect(doc, nbconvert_html=True)["checked"], 0)


class OutputTests(unittest.TestCase):
    def test_reverse(self):
        doc = notebook(md("", **{"fig.png": {}}), code(plot("plots/fig")))
        self.assertFalse(inspect(doc, nbconvert_markdown=True)["findings"])
        row, = inspect(doc, output_stem="chart")["findings"]
        self.assertEqual((row["cell"], row["other_cells"], row["output"]), (2, [1], 1))
        self.assertNotIn("payload", str(row))

    def test_cli_stem(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "two words.ipynb"
            doc = notebook(code(plot()), md("", **{"two words_0_0.png": {}}))
            path.write_text(json.dumps(doc), encoding="utf8")
            proc = subprocess.run([sys.executable, str(Path(__file__).with_name("attachcheck.py")),
                                   "--include-code-outputs", "--json", str(path)], capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(json.loads(proc.stdout)[0]["findings"][0]["output"], 1)
            self.assertNotIn(b"payload", proc.stdout)

    def test_automatic(self):
        out = plot(mime="image/jpeg")
        out["output_type"] = "execute_result"
        doc = notebook(md(""), code({"output_type": "stream"}, out),
                       md("", **{"a.b_1_1.jpg": {}}))
        row, = inspect(doc, output_stem="a.b")["findings"]
        self.assertEqual(row["name"], "a.b_1_1.jpg")
        self.assertEqual(row["output"], 2)

    def test_duplicate(self):
        doc = notebook(code(plot("x"), plot("x.png")))
        row, = inspect(doc, output_stem="demo")["findings"]
        self.assertEqual(row["rule"], "duplicate-code-output")
        self.assertEqual((row["output"], row["other_output"]), (2, 1))

    def test_case(self):
        doc = notebook(md("", **{"A.svg": {}}), code(plot("a", "image/svg+xml")))
        row, = inspect(doc, output_stem="a", case_insensitive_output=True)["findings"]
        self.assertEqual(row["rule"], "markdown-case-overwrite")
        self.assertEqual(row["cell"], 2)

    def test_formats(self):
        doc = notebook(code(plot("name.txt", "application/pdf"), plot("a", "text/plain")),
                       md("", **{"name.txt.pdf": {}, "a.txt": {}}))
        row, = inspect(doc, output_stem="demo")["findings"]
        self.assertEqual(row["name"], "name.txt.pdf")

    def test_invalid(self):
        for item in (None, plot(42), dict(output_type="display_data", data=[])):
            with self.assertRaises(ValueError):
                inspect(notebook(code(item)), output_stem="chart")


class Tests(unittest.TestCase):
    def test_case_opt_in(self):
        doc = notebook(md("", **{"Graph.svg": {}}), md("", **{"graph.svg": {}}))
        self.assertFalse(inspect(doc, nbconvert_markdown=True)["findings"])
        self.assertEqual(inspect(doc, case_insensitive_output=True)["findings"], [
            dict(cell=1, name="Graph.svg", rule="markdown-case-overwrite",
                 other_cells=[2], winner_name="graph.svg", output_name="graph.svg")])

    def test_two_write_stages(self):
        doc = notebook(*(md("", **{key: {}}) for key in ("A", "a", "A")))
        rows = inspect(doc, case_insensitive_output=True)["findings"]
        self.assertEqual([(r["cell"], r["other_cells"], r["rule"]) for r in rows],
                         [(1, [3], "markdown-overwrite"), (3, [2], "markdown-case-overwrite")])

    def test_case_raw(self):
        doc = notebook(md("", **{"x/Fig.png": {}}),
                       dict(cell_type="raw", source="", attachments={"fig.PNG": {}}))
        rows = inspect(doc, case_insensitive_output=True)["findings"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["winner_name"], "fig.PNG")

    def test_overwrite_order(self):
        doc = notebook(*(md("![](attachment:a)", a={"image/png": x})
                         for x in ("YQ==", "Yg==", "Yw==")))
        self.assertFalse(inspect(doc)["findings"])
        rows = inspect(doc, nbconvert_markdown=True)["findings"]
        self.assertEqual([(r["cell"], r["other_cells"]) for r in rows], [(1, [3]), (2, [3])])
        self.assertNotIn("YQ==", str(rows))

    def test_unused_and_raw(self):
        bundle = {"image/png": "eA=="}
        doc = notebook(md("", **{"fig/x": bundle}),
                       dict(cell_type="raw", source="", attachments={"x": bundle}))
        self.assertEqual(inspect(doc, nbconvert_markdown=True)["findings"], [
            dict(cell=1, rule="markdown-overwrite", name="fig/x", other_cells=[2],
                 output_name="x", winner_name="x")])

    def test_same_cell(self):
        bundle = {"image/png": "YQ=="}
        doc = notebook(md("", **{"a/x": bundle, "b/x": bundle, "y": bundle}))
        rows = inspect(doc, nbconvert_markdown=True)["findings"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["winner_name"], "b/x")

    def test_distinct(self):
        self.assertFalse(inspect(notebook(md("", a={}), md("", b={})),
                                 nbconvert_markdown=True)["findings"])

    def test_scope(self):
        report = inspect(notebook(md("![a](attachment:a) ![b](attachment:b)"), md("", a={"image/png": "abc"})))
        self.assertEqual(report["findings"], [
            dict(cell=1, name="a", rule="missing", other_cells=[2]),
            dict(cell=1, name="b", rule="missing", other_cells=[])])

    def test_code(self):
        literal = "![a](attachment:a)"
        report = inspect(notebook(md(f"\x60{literal}\x60\n\n~~~\n{literal}\n~~~"),
                                  dict(cell_type="code", source=literal)))
        self.assertEqual(report["checked"], 0)

    def test_reference(self):
        report = inspect(notebook(md(["![first][id] ![again][id]\n", "\n[id]: attachment:foo"])))
        self.assertEqual(report["checked"], 1)
        self.assertEqual(report["findings"][0]["name"], "foo")

    def test_table(self):
        report = inspect(notebook(md("a|b\n---|---\nx|![fig](attachment:pic)")))
        self.assertEqual(report["checked"], 1)

    def test_encoded(self):
        report = inspect(notebook(md("![a](<attachment:a b>)", **{"a b": {"image/png": "x"}})))
        self.assertEqual(report["findings"][0]["rule"], "encoded-name")

    def test_present(self):
        report = inspect(notebook(md("![fig](attachment:a) ![external](other)", a={"image/png": "x"})))
        self.assertEqual(report, dict(markdown_cells=1, checked=1, findings=[]))

    def test_empty(self):
        self.assertEqual(inspect(notebook(md("![](attachment:a)", a={})))["findings"][0]["rule"],
                         "empty-bundle")

    def test_invalid(self):
        for doc in ({}, notebook(md([1])), notebook(None), notebook(md(None))):
            with self.assertRaises(ValueError):
                inspect(doc)

    def test_common_name(self):
        cells = [md("", x={"image/png": "data"}) for _ in range(50)]
        report = inspect(notebook(md("![](attachment:x)"), *cells))
        self.assertEqual(report["findings"][0]["other_cells"], list(range(2, 12)))

    def test_export_choice(self):
        doc = notebook(md("![](attachment:x)", x={"image/png": "bad", "image/svg+xml": "<svg/>"}))
        self.assertFalse(inspect(doc)["findings"])
        self.assertEqual(inspect(doc, True)["findings"][0]["rule"], "raw-svg")
        self.assertIsNone(html_issue({"image/svg+xml": "PHN2Zy8+"}))

    def test_multiline_image(self):
        self.assertIsNone(html_issue({"image/png": ["iVBOR\n", "w0KGgo="]}))
        self.assertIsNone(html_issue({"image/jpeg": "/9j/"}))
        self.assertEqual(html_issue({"image/png": "/9j/"}), "wrong-signature")

    def test_invalid_payload(self):
        for value in ("data:image/png;base64,AQ==", ["x", 1], "AA!", 12):
            self.assertEqual(html_issue({"image/png": value}), "invalid-base64")
        self.assertEqual(html_issue({"image/jpeg": "  "}), "empty-bundle")

    def test_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.ipynb"
            path.write_text(json.dumps(notebook(md("![](attachment:x)", a={"image/png": "hidden"}))),
                            encoding="utf-8-sig")
            cmd = [sys.executable, str(Path(__file__).with_name("attachcheck.py")), "--json"]
            proc = subprocess.run(cmd + [folder, str(path)], capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)[1]["checked"], 1)
            self.assertNotIn(b"hidden", proc.stdout)
            self.assertEqual(subprocess.run(cmd + [str(path)], capture_output=True).returncode, 1)


class FragmentTests(unittest.TestCase):
    def check(self, body):
        from attachcheck import inspect_export
        return inspect_export("<html>" + body + "</html>", fragments=True)

    def test_forward(self):
        report = self.check('<a href="#"></a><area href="#TOP"><a href="#%C3%A9"></a>'
                            '<a href="#a+b"></a><a href="#a&amp;b"></a><a href="x#y"></a>'
                            '<h2 id="é"></h2><a name="a+b"></a><p id="a&amp;b"></p>')
        self.assertEqual(report["fragments_checked"], 5)
        self.assertEqual(report["findings"], [])

    def test_duplicate(self):
        report = self.check('<a href="#PRIVATE">go</a>\n<div id="PRIVATE"></div>\n<p id="PRIVATE"></p>')
        self.assertNotIn("PRIVATE", str(report))
        row, = report["findings"]
        self.assertEqual(row, dict(rule="ambiguous-fragment", line=1, column=7,
                                   target_count=2, target_lines=[2, 3]))

    def test_case_and_precedence(self):
        report = self.check('<a href="#a"></a><p id="A"></p><a href="#%41"></a>'
                            '<i id="A"></i><a name="%41"></a><img>')
        self.assertEqual([r["rule"] for r in report["findings"]], ["missing-src", "missing-fragment"])

    def test_review(self):
        for body in ['<base href="/"><a href="#top">', '<a href="#:~:text=PRIVATE">']:
            self.assertEqual(self.check(body)["findings"][0]["rule"], "review-fragment")

    def test_requires_html(self):
        tool = Path(__file__).with_name("attachcheck.py")
        p = subprocess.run([sys.executable, str(tool), "--fragments", "x"], capture_output=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"requires --exported-html", p.stderr)


class ExportTests(unittest.TestCase):
    def scan(self, body):
        from attachcheck import inspect_export
        return inspect_export("<html>\n" + body + "</html>")

    def test_position(self):
        result = self.scan('  <IMG src="x%20y.png">\n<img src="DATA:image/png;base64,AA==">')
        self.assertEqual(result, dict(checked=2, findings=[
            dict(line=2, column=3, rule="unembedded-src")]))

    def test_not_tags(self):
        result = self.scan('<!-- <img> --><script>"<img>"</script>&lt;img&gt;')
        self.assertEqual(result, dict(checked=0, findings=[]))

    def test_sources(self):
        body = ('<base href="https://example.org"><img src><img src="a" src="b">'
                '<img src="data:image/png,abc" srcset="side.png 2x">'
                '<img src="attachment:test"><img src="data:text/html,abc">')
        self.assertEqual([f["rule"] for f in self.scan(body)["findings"]],
                         ["missing-src", "duplicate-src", "review-srcset",
                          "unembedded-src", "unembedded-src"])

    def test_picture_alternates(self):
        result = self.scan('<PICTURE>\n  <SOURCE SRCSET="private.png 1x"/>'
                           '\n<source srcset="data:image/png,abc 2x">'
                           '<img src="data:image/png,abc"></PICTURE>')
        self.assertEqual(result, dict(checked=1, findings=[
            dict(rule="review-srcset", line=3, column=3),
            dict(rule="review-srcset", line=4, column=1)]))

    def test_source_scope(self):
        result = self.scan('<picture><source srcset=" "><source srcset></picture>'
                           '<video><source srcset="movie"></video>'
                           '<audio><source src="sound"></audio>'
                           '<picture/><source srcset="orphan">')
        self.assertEqual(result, dict(checked=0, findings=[]))

    def test_unclosed_picture_and_repeated_srcset(self):
        result = self.scan('</picture><picture><source srcset srcset="a" srcset="b">')
        self.assertEqual(result["findings"], [
            dict(rule="review-srcset", line=2, column=20)])

    def test_export_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.html"
            cmd = [sys.executable, str(Path(__file__).with_name("attachcheck.py")),
                   "--exported-html", str(path)]
            for content, status in [('{}', 2), ('<html></html>', 0),
                                    ('<html><img src="https://example.org/hidden"></html>', 1)]:
                path.write_text(content, encoding="utf-8-sig")
                for flags in [[], ["--json"]]:
                    proc = subprocess.run(cmd + flags, capture_output=True)
                    self.assertEqual(proc.returncode, status, proc.stderr)
                    self.assertNotIn(b"hidden", proc.stdout + proc.stderr)
            proc = subprocess.run(cmd + ["--nbconvert-html"], capture_output=True)
            self.assertEqual(proc.returncode, 2)


class AttachmentNameTests(unittest.TestCase):
    def rules(self, source, second="/9j/AA==", html=True):
        assets = {"test space.png": {"image/jpeg": second},
                  "test%20space.png": {"image/jpeg": "/9j/"}}
        report = inspect(notebook(md(source, **assets)), nbconvert_html=html)
        return [f["rule"] for f in report["findings"]]

    def test_distinct(self):
        for source in ["![](<attachment:test space.png>)", "![](attachment:test%20space.png)",
                       "![test][ref]\n\n[ref]: attachment:test%20space.png"]:
            self.assertEqual(self.rules(source), ["ambiguous-name"])
            self.assertFalse(self.rules(source, html=False))

    def test_same_payload(self):
        self.assertFalse(self.rules("![](attachment:test%20space.png)", ["/9", "j/\n"]))

    def test_bare_space(self):
        source = "Before ![plot](attachment:test space.png) after"
        self.assertEqual(self.rules(source + "\n" + source), ["unparsed-space"])
        self.assertFalse(self.rules(source, html=False))

    def test_skip_literals(self):
        image = "![](attachment:test space.png)"
        for source in ["`" + image + "`", "\\" + image, "~~~\n" + image + "\n~~~",
                       "![](attachment:absent image.png)", "[](attachment:test space.png)"]:
            self.assertFalse(self.rules(source))

    def test_unicode_keys(self):
        assets = {"图.png": {"image/jpeg": "/9j/"}, "%E5%9B%BE.png": {"image/jpeg": "/9j/AA=="}}
        report = inspect(notebook(md("![](attachment:图.png)", **assets)), nbconvert_html=True)
        self.assertEqual(report["findings"][0]["rule"], "ambiguous-name")
