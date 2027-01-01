# NB Attachcheck

Find broken Markdown image attachments before exporting Jupyter notebooks.
If a split or pasted cell lost its images, see all missing names in one
pass and find other cells containing the same names. The CLI reads local
JSON and parses Markdown without running cells or fetching images.

## Install

Extract the source ZIP from Releases. In its directory, use Python 3.9+
in a fresh virtual environment. Install Mistune with either command:

```sh
python -m pip install -r requirements.txt
# or, with uv and an active environment
uv pip install -r requirements.txt
```

Run the checker from this directory, substituting your notebook paths:

```sh
python attachcheck.py analysis.ipynb
python attachcheck.py --json first.ipynb second.ipynb
```

To try it without your own data, create a notebook with a broken image:

```sh
python -c "import json; from test_attachcheck import notebook, md; json.dump(notebook(md('![](attachment:plot.png)')), open('example.ipynb', 'x', encoding='utf8'))"
python attachcheck.py example.ipynb
```

Use a folder where example.ipynb does not exist. Expect exit 1 and
`Cell 1 missing 'plot.png' same name in []`.

## Reading the report

Cell numbers start at 1 and include code and raw cells. Each unique
Markdown image attachment URL in a cell counts once. Inline images,
reference definitions used by images and tables are supported.

- **missing** means the exact name is absent in this cell. Check
  other_cells for up to ten other Markdown cells containing that key.
  Verify the image visually before reattaching it. Names can be reused.
- **encoded-name** means URL decoding gives a key in the current cell.
  For example, a space can become %20 during export. Try a simple filename
  without spaces and update both the Markdown and the attachment key.
- **empty-bundle** means the key exists but has no nonempty MIME value.
  Restore the original image from a known good copy.

Save a backup before editing. Re-run the check and export again.
The tool never modifies notebooks. Output includes filenames and attachment
names, so review logs before sharing.

## Optional nbconvert HTML checks

```sh
python attachcheck.py --nbconvert-html analysis.ipynb
```

This models the image selected by nbconvert 7.17.2 for an HTML data URL.
It checks SVG first, then PNG, JPEG, or the first remaining MIME type.
There is no need to install nbconvert to run the check.

* **ambiguous-name** means both the literal reference and its once-decoded
  name exist in this cell, with different selected MIME types or payloads
  after removing ASCII whitespace from Base64. For example,
  `![](<attachment:test space.png>)` can embed the image stored under
  `test%20space.png` even when `test space.png` holds a different image.
  Check both originals and give them distinct simple names. The tool
  cannot determine which picture you intended or compare rendered pixels.
* **unparsed-space** means simple syntax such as
  `![plot](attachment:test space.png)` remained plain text despite a
  matching attachment. See [nbconvert #2247](https://github.com/jupyter/nbconvert/issues/2247).
  Rename the attachment and update the reference together. This heuristic
  counts each matching name once per cell. It skips code, complex nested
  syntax and cells containing an escaped exclamation mark. Plain text
  examples outside code may trigger it.
* **raw-html-attachment** flags an HTML tag such as
  `<img width="33" src="attachment:test.png">` in Markdown. In an
  nbconvert 7.17.2 HTML export the URL can remain unchanged even when
  the attachment is present. Try `![](attachment:test.png)` and export
  again. See [Jupyter #6191](https://github.com/jupyter/notebook/issues/6191).
  Each unique raw img src counts separately from Markdown references
  in that cell. This warning takes precedence over payload checks for
  that tag. It does not verify whether the raw reference exists.
* **raw-svg** flags XML text where the exporter labels the payload as
  Base64. Export may succeed but leave a broken image. Try a PNG attachment
  or test a Base64-encoded SVG on a copy in your target viewer.
* **invalid-base64** flags payloads that fail Python's strict Base64
  decoding after ASCII whitespace removal. Browsers may tolerate missing
  padding. Reattach from the original if the exported image is broken.
* **wrong-signature** indicates a PNG or JPEG header mismatch. Check the
  MIME type against the original file.

These checks do not render images, parse SVG markup, verify complete
image integrity or evaluate safety. The default mode skips them.

## Optional Markdown export checks

```sh
python attachcheck.py --nbconvert-markdown analysis.ipynb
```

Two cells can each display a different `image.png` in Jupyter. When
nbconvert 7.17.2 exports Markdown, its attachment dictionary keeps the
last file for each output basename. Both references can end up showing
that last image. Give attachments unique filenames across the notebook
and update each corresponding reference before exporting.

This mode adds a **markdown-overwrite** finding for every earlier entry.
In JSON, `cell` and `name` identify the earlier entry, `other_cells[0]`
and `winner_name` identify the last one, and `output_name` is the shared
basename. It checks all Markdown and raw cell attachments in document
order, even unreferenced or identical ones. The checked count still
measures Markdown image references only.

For a case-insensitive destination, run
`python attachcheck.py --case-insensitive-output analysis.ipynb`.
This includes the Markdown checks above. It also reports
**markdown-case-overwrite** when different spellings of a basename
compete on disk. Rename the files so their names differ beyond case.

For example, with Graph.svg, graph.svg, Graph.svg in three cells,
cell 3 replaces cell 1 in the exporter dictionary. Graph.svg still has
the first write position. Cell 2 writes graph.svg last and replaces
cell 3 on a case-insensitive disk. The two findings describe those
separate steps. For the disk step, output_name is the last spelling
written. The filesystem may preserve the earlier spelling.

The default Markdown comparison uses exact spelling. The optional
disk check uses Unicode case folding, an approximation that can differ
from a specific filesystem. Both use current OS basename rules.
It assumes valid attachments and standard extraction order. It excludes
code outputs, custom preprocessors
and interactions between separate notebooks. It does not compare payloads.

## Check saved plots alongside attachments

```sh
python attachcheck.py --include-code-outputs analysis.ipynb
```

This includes the Markdown checks. Combine with `--case-insensitive-output`
when needed. The scanner reads saved output names without executing code.
For example, if the first output of the first cell is a PNG, the default
nbconvert Markdown CLI can write `analysis_0_0.png`. An attachment with
that name can silently replace the plot in the exported document even
when the attachment cell comes first. Rename the attachment and update
its references, or give the plot unique filename metadata.

The model follows nbconvert 7.17.2. It extracts code outputs before
attachments. For display_data and execute_result it checks PNG, JPEG
(.jpg), SVG and PDF. It uses the basename of output metadata.filename
with the extension appended if needed, or the input filename stem with
zero-based cell and output indices. It assumes default CLI naming and
valid data. Custom output stems, filters and platform MIME mappings may
differ. In JSON, output and other_output identify code outputs on either
side of a finding. Reported cell and output numbers start at 1.

A duplicate-code-output finding identifies a later output and the first
one with that name. The exporter stops there, so the checker stops modeling
file writes for that notebook. Reference checks still run.

## Check saved widget views before HTML export

If a widget disappears or export fails with
[`KeyError: 'state'`](https://github.com/jupyter/nbconvert/issues/1811),
inspect the saved notebook without executing its cells.

```sh
python attachcheck.py --widget-views report.ipynb
python attachcheck.py --widget-views --json first.ipynb second.ipynb
```

This separate mode counts widget views in code outputs. It reports
the input filename and one-based cell and output numbers where relevant.
It does not print model IDs, widget values or code. Run attachment
and exported HTML checks separately.

* `invalid-widget-state` means the notebook has non-null widgets
  metadata without a usable widget-state bundle and state mapping.
* `invalid-widget-view` means an output lacks a usable model ID
  in its widget-view bundle.
* `missing-widget-model` means no saved state entry matches that ID.
* `invalid-widget-model` means the entry lacks a model state mapping.

With ipywidgets 8.1.7 and nbconvert 7.17.1, a saved slider with a
matching model produced an HTML widget view. With absent metadata
or an empty model table the view was omitted. A bundle missing its
state key stopped export. For trusted notebooks, regenerate outputs
and save widget state in the same session, then check the saved file
again. Review persisted values for sensitive data before sharing.

Zero views is allowed. By default this covers direct models only.

### Check child widgets, layouts and styles

```sh
python attachcheck.py --widget-dependencies --json report.ipynb
```

This includes the view check and follows `IPY_MODEL_` strings in saved
state values, including nested lists and objects. For example, a VBox
containing a slider may have its own model saved while the slider's
style is absent. The HTML can still contain a widget view script.

* `missing-widget-dependency` means a referenced ID is absent.
* `invalid-widget-dependency` means it has no usable state mapping.

Each distinct broken dependency is counted once per notebook. The
report groups counts by rule, depth and one nearest view (first in
document order for ties). Depth 1 means a direct dependency of the
displayed model. Unreachable entries are ignored. Cycles are allowed.
Regenerate and save the connected widgets together. For programmatic
embedding, inspect `ipywidgets.embed.dependency_state([widget])`.

Literal text beginning with `IPY_MODEL_` can cause false positives.
Custom serializers may use other conventions. Neither mode confirms
JavaScript module availability,
frontend rendering, protocol compatibility or interactive behavior.

## Check an HTML file before sharing it

A local image can look fine on the author's computer and disappear when
someone receives only the HTML. Check the actual export separately:

```sh
jupyter nbconvert --to html --embed-images report.ipynb
python attachcheck.py --exported-html report.html --json
```

With nbconvert 7.17.2 we observed Markdown references to filenames with
spaces or non-ASCII characters remaining as encoded paths after embedding.
Try a simple filename such as plot-1.png, update the notebook, export
again and recheck. For intentionally external images, share the required
assets alongside the HTML or explain any network requirements.

Supply complete UTF-8 documents with an html start tag, up to 32 MiB each.
This mode works separately from notebook flags. Each report contains file,
checked (static img count) and findings, or an error. Findings give the
one-based line and column of the opening tag and a rule, without printing
image URLs. No referenced file or URL is opened.

* unembedded-src means src lacks a data:image/ prefix, including remote
  URLs and unresolved attachment references.
* missing-src and duplicate-src identify absent, blank or repeated sources.
* review-srcset flags a nonempty source list on an `img` or a `source`
  inside `picture`. Inspect the candidates manually, even if some or all
  are embedded. Only `img` tags contribute to the checked count.

For example, nbconvert 7.17.2 with image embedding enabled preserved a
`<source srcset="missing.png 1x">` inside a picture. In a Chrome test,
the missing file prevented the image from displaying despite an embedded
`img` fallback. For a standalone report, embed all candidates or remove
unneeded alternatives and export again.

This is a static tag check. It does not verify image bytes or rendering,
resolve base URLs, evaluate media conditions, or cover CSS, SVG links, JavaScript
and other resources. A clean result cannot guarantee offline rendering.
Malformed or unclosed picture tags can affect which sources get flagged.

### Check scripts, stylesheets, iframe plots and media

For a single HTML file intended for offline reading, run

```sh
python attachcheck.py --exported-html --static-assets --json report.html
```

An HTML export of a notebook with a formula still referenced RequireJS
and MathJax on a CDN with nbconvert 7.17.2 and image embedding enabled.
Use the reported line and column to inspect the template. If a library
is necessary, bundle a permitted copy and test with networking disabled
and a fresh browser profile. Relative references require companion files
and are flagged too.

Plotly's iframe renderer can leave a chart in a separate file under
iframe_figures/ ([reported example](https://github.com/datacebo/datacebo-cookbook/issues/26)).
With Plotly 7.3.0 and nbconvert 7.17.2 we reproduced this even with
image embedding enabled. If you see unembedded-iframe, inspect the tag.
Send the companion folder with the report, preserving relative paths,
or regenerate the plot with an inline renderer and check the export
again. Inline plots may still need external scripts.

IPython Video(filename="demo.mp4") can leave a local path in the report
even with HTMLExporter.embed_images enabled. Use Video(filename="demo.mp4",
embed=True) for small clips you can redistribute, then rerun and export.
For large clips, distribute the files alongside the HTML and verify paths.

The additional assets_checked count covers script, iframe, video and audio tags with
src and link tags whose rel includes stylesheet. It also counts video
poster attributes and source and track tags inside audio or video.
Each media alternative is checked, even if a browser might skip it.
Source findings use the enclosing audio or video kind. Playback, codec
support and JavaScript-created media are outside this check.
Frames with srcdoc
are skipped because it takes precedence over src. An explicit about:blank
frame is counted and accepted. The checker does not inspect nested frame
documents. For each kind, unembedded-
means a non-data URL other than that exception, missing- means a blank
reference or absent required attribute, and duplicate- means repeated source
attributes. No URLs are printed. Inline scripts, dynamic imports, CSS
contents and data URL validity are outside this check. A finding does
not establish that the dependency is used. A clean result cannot
guarantee offline rendering. Can be combined with --fragments.

### Check reveal.js slides for offline use

```sh
python attachcheck.py --exported-html --reveal-media talk.slides.html
```

This enables --static-assets and interprets [lazy data-src attributes](https://revealjs.com/media/)
on images, audio, video, media sources and iframes as src. If both appear,
the placeholder src and lazy URL are checked separately (lazy- prefix for
the extra reference). Use this mode only for reveal.js decks.

On section tags, the checker also counts data-background-image,
data-background-iframe and data-background-video. Each attribute counts
once. A video background starting with a data URL triggers
review-background-video because [comma-separated video sources can conflict
with data URLs](https://github.com/hakimel/reveal.js/issues/2469).
Test the deck offline with the intended reveal.js version. This check skips
the generic data-background shorthand, CSS and dynamically inserted slides.
The exporter may still reference external scripts or stylesheets.

### Check the exported table of contents

GitHub heading links can differ from nbconvert's generated IDs
([nbconvert #1893](https://github.com/jupyter/nbconvert/issues/1893)).
With nbconvert 7.17.2, the heading `# 1. Section` generated `id="1.-Section"`.
A link to `#1-section` missed it. Two identical headings also produced
duplicate IDs, so both permalink buttons pointed at the same target.

```sh
python attachcheck.py --exported-html --fragments --json report.html
```

This adds `fragments_checked` to the image report. It checks fragment-only
hrefs on a and area tags, including generated permalinks. A finding points
to the link, without printing the URL or heading.

* `missing-fragment` means there is no matching ID or legacy named anchor.
  Use the exact exported ID, including punctuation and case.
* `ambiguous-fragment` reports the target count and first two target lines.
  Give repeated headings distinct names and regenerate the document.
* `review-fragment` requests a manual check for a base href or a fragment
  directive such as a text highlight. It also causes exit 1.

The lookup tries literal then UTF-8 percent-decoded text, preferring IDs
over named anchors at each step. Empty fragments and top are accepted.
No external links are visited. This static check does not follow paths,
interpret scripts, distinguish inert templates or validate PDF navigation.

## Check execution counts before sharing a notebook

After stripping outputs or generating notebooks, run this separate check
on the saved v4 JSON. It lists all affected cells and outputs in one pass.

```sh
python attachcheck.py --execution-counts report.ipynb
python attachcheck.py --execution-counts --json a.ipynb b.ipynb
```

Every code cell and each `execute_result` needs an `execution_count`.
Use `null` for an unknown count. A missing key produces
`missing-execution-count`. Only nonnegative integers and null pass
(`1.0`, strings and booleans produce `invalid-execution-count`).
Remove the key entirely from Markdown and raw cells and from stream,
error and display_data outputs (`unexpected-execution-count`).

For example, if both the first cell and its second output lack a required
count, the report includes both locations, numbered from one.

```text
  Cell 1 missing-execution-count
  Cell 1 output 2 missing-execution-count
```

`checked` counts required positions. Exit codes are 0 for clean input,
1 for findings and 2 for input or usage errors. Unknown cell and output
types are skipped. This check does not validate the whole schema, infer
execution order, compare counts or change the file.

## Check cell IDs before loading or converting a notebook

Copying a cell can duplicate its identifier
([VS Code #143396](https://github.com/microsoft/vscode/issues/143396)).
In our test nbformat 5.11.1 warned and repaired missing and duplicate IDs
in memory during reads. To locate the original cells before repair, run
this separate check on the saved notebook.

~~~sh
python attachcheck.py --cell-ids --json analysis.ipynb
~~~

The checked count covers every cell, starting at cell 1. The report
omits ID values. The tool leaves the notebook unchanged.

* missing-cell-id means an ID is absent in notebook format 4.5 or later
  within v4. Older v4 notebooks can omit IDs.
* invalid-cell-id means a present ID is not a string of 1 to 64 ASCII
  letters, digits, hyphens or underscores.
* duplicate-cell-id gives the later cell and first_cell for each repeat
  of a valid ID. Comparisons are case sensitive.

Back up the notebook and keep existing unique IDs. Assign a fresh ID to
each copied cell that reused an ID, then rerun the check and review the
diff. The check requires an integer nbformat_minor of zero or greater.
Use it separately from attachment, widget and exported HTML checks.

### Check IDs against the declared notebook version

Some tools add IDs while leaving a notebook at format 4.4
([example](https://github.com/AgLyx3/we-love-jupyter-notebook/issues/35)).
To find every affected cell before a strict reader rejects the file, run

~~~sh
python attachcheck.py --id-schema --json legacy.ipynb
~~~

This includes the usual `--cell-ids` checks and reports `unexpected-cell-id`
for each ID key in formats 4.0 through 4.4, even if its value is null.
A cell can also have an invalid or duplicate ID. Plain `--cell-ids` still
tolerates well-formed unique IDs on older files. Run baseline comparisons
separately. This option checks only IDs, not the full notebook schema.

If you need IDs, migrate a copy to 4.5 with unique IDs on **every** cell,
then validate the entire notebook with your target reader. If you must
keep the older format, save a separate copy without cell IDs and check
whether any downstream tools rely on them.

## CI and limits for notebooks

### Catch ID churn during regeneration

```sh
python attachcheck.py --id-baseline previous.ipynb --json regenerated.ipynb
```

This runs the ID check on one current notebook and reports changed-cell-id
with current cell and baseline_cell numbers (one-based). The baseline needs
valid unique IDs throughout. Match by exact cell type and source after joining
source arrays. Moves and new outputs are fine. Blank sources and sources
repeated within the same type on either side are skipped. A matched cell
missing an ID is flagged even on v4.4. The compared count shows how many
ID pairs were checked. Zero matches can pass, so inspect this count in CI.
Edits may prevent matching, and a replacement with identical source can
look like an ID change. This checks stability, not general file freshness.

Exit 0 means no detected issues, 1 means findings, and 2 means a usage or
input error. Default JSON contains a list of per-file reports with markdown_cells,
checked and findings, or an error. Input errors take priority across files.
Use v4 UTF-8 notebooks up to 32 MiB each.

This checks Markdown image links with the exact attachment: prefix.
Only --nbconvert-html checks raw HTML img src in Markdown tokens.
It skips Markdown code spans and fences. This is not a browser parser.
Other HTML attributes, ordinary links and external files are outside
scope. Code outputs are checked only by the relevant optional modes.
It does not validate the full notebook schema.
Mistune syntax can differ from editor and exporter extensions.
Use trusted inputs. Run `python -m unittest -v` to test.

Tested on Windows with Python 3.9.13 and Mistune 3.3.4. HTML export
comparisons used nbconvert 7.17.2. MIT license.
