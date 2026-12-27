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

## CI and limits

Exit 0 means no detected issues, 1 means findings, and 2 means a usage or
input error. JSON contains a list of per-file reports with markdown_cells,
checked and findings, or an error. Input errors take priority across files.
Use v4 UTF-8 notebooks up to 32 MiB each.

This checks Markdown image links with the exact attachment: prefix.
Raw HTML, ordinary links, external files, code outputs and unused attachments
are outside scope. It does not validate the full notebook schema.
Mistune syntax can differ from editor and exporter extensions.
Use trusted inputs. Run `python -m unittest -v` to test.

Tested on Windows with Python 3.9.13 and Mistune 3.3.4. HTML export
comparisons used nbconvert 7.17.2. MIT license.
