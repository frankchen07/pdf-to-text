# pdf to text

turns PDFs into AI-readable `.txt` files saved next to each PDF, for the advisor folders in `~/Documents/memory`

everything runs on the mac with no LLM tokens. scanned pages go through apple's built-in text recognition, so nothing leaves the machine

## setup

```bash
python3 -m venv .venv
.venv/bin/pip install "pymupdf4llm==0.3.4" pyobjc-framework-Vision pytest
```

pymupdf4llm is pinned at 0.3.4: newer versions need onnxruntime, which has no python 3.15 build yet

## usage

```bash
cd ~/Documents/memory
~/Documents/github/pdf-to-text/.venv/bin/python ~/Documents/github/pdf-to-text/convert.py business psychotherapist strength-coach writer zcodex/barista
```

- give it folders (walked recursively) or single PDFs
- PDFs that already have a `.txt` are skipped; `--force` reconverts them, but only when that `.txt` was written by this tool (never your own notes)
- prints a line per file: method, pages, words per page, junk share, and `<-- check` when a file looks thin (<40 words/page) or garbled (>2% junk characters)

## how each page is read

| page | tool |
|---|---|
| has a real text layer | pymupdf4llm → markdown (headings, tables, lists kept) |
| markdown dropped >30% of the page's words | plain text blocks in the PDF's own order (keeps side-by-side columns apart) |
| <20 words of text (a scan or image) | apple vision OCR, rebuilt into paragraphs; tall lines become `#` headings |

## output

```
source: book.pdf | pages: 266 | method: text|ocr|mixed

--- page 1 ---
...
```

page markers let advisors cite pages. cleanup removes repeated running headers, page numbers, dot leaders, click-tracking urls and decoration, and rejoins words and sentences split by the layout

known gaps: photos, charts and equations aren't described (captions are kept); OCR misses decorative drop caps ("t is easy")

## tests

```bash
.venv/bin/python -m pytest
```
