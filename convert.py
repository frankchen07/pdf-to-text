"""Convert PDFs into AI-readable .txt files saved next to them."""
import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf
import pymupdf4llm
import Vision
from Foundation import NSData

WORD = re.compile(r"[^\W\d_]{2,}")
SCANNED_BELOW = 20  # words in a page's text layer; fewer means it's an image and needs OCR
MARKDOWN_MUST_KEEP = 0.7  # share of the text layer's words the markdown must keep, else use plain text


@dataclass
class Result:
    text: str
    method: str
    pages: int
    words: int


def find_pdfs(paths, force=False):
    """PDFs under the given folders (or the given files), minus those that already have a .txt."""
    found = []
    for path in map(Path, paths):
        if not path.exists():
            raise FileNotFoundError(path)
        candidates = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
        for pdf in candidates:
            txt = pdf.with_suffix(".txt")
            if pdf.suffix.lower() == ".pdf" and (not txt.exists() or force and written_by_us(txt)):
                found.append(pdf)
    return found


def written_by_us(txt):
    with open(txt, encoding="utf-8", errors="replace") as f:
        return f.readline().startswith("source: ")


def tidy_link(match):
    label, url = match.group(1), re.sub(r"[?&]utm_[^)]*$", "", match.group(2))
    return label if len(url) > 80 else f"[{label}]({url})"  # long ones are click trackers: noise to an AI


def clean(text):
    text = re.sub(r"\[([^\]]*)\]\(([^)\s]+)\)", tidy_link, text)
    # some fonts get misread as strikethrough, splitting words: "Opera ~~t~~ ions"
    text = re.sub(r"(?<=\w) ~~(\w+)~~ (?=\w)", r"\1", text)
    text = re.sub(r"~~(.*?)~~", r"\1", text)
    text = re.sub(r"^(#+ )\*\*([^*]*)\*\*$", r"\1\2", text, flags=re.MULTILINE)
    text = re.sub(r"[ \t]*\.{4,}[ \t]*", " … ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"([a-z])-\n([a-z])", r"\1\2", text)  # impor-\ntance -> importance
    # decoration like "- • •"; table rows ("|---|") have no word characters but must stay
    text = "\n".join(line for line in text.split("\n") if not line.strip() or re.search(r"\w|\|", line))
    text = re.sub(r"\n{3,}", "\n\n", text)
    # a long line that stops mid-sentence and continues in lowercase is one sentence split by the layout;
    # short lines are list items or labels and keep their breaks
    text = re.sub(r"(?m)^(?!#)(.{29,}[^\s.!?:|])[ \t]*\n{1,2}[ \t]*(?=[a-z])", r"\1 ", text)
    return text.strip()


def word_count(text):
    return len(WORD.findall(text))


def strip_running_lines(pages):
    """Drop page numbers and the headers/footers repeated at the top or bottom of most pages."""
    def key(line):
        return re.sub(r"\d+", "#", line.strip().strip("*_ ").lower())

    def candidates(lines):
        """A page's first and last line could be running headers; table rows and headings are content, never candidates.
        Only the outermost lines, because losing a real line costs more than keeping a stray footer."""
        filled = [i for i, line in enumerate(lines) if line.strip()]
        return {i for i in filled[:1] + filled[-1:] if "|" not in lines[i] and not lines[i].lstrip().startswith("#")}

    split = [page.split("\n") for page in pages]
    seen = Counter(key(lines[i]) for lines in split for i in candidates(lines))
    repeated = {k for k, n in seen.items() if len(pages) >= 3 and n >= len(pages) / 2}
    kept = []
    for lines in split:
        edge = candidates(lines)
        kept.append("\n".join(line for i, line in enumerate(lines)
                              if not (i in edge and (key(line) in repeated or key(line) == "#"))))
    return kept


def plain_text(page):
    """Text blocks in the PDF's own order, one paragraph each, so side-by-side columns never interleave."""
    blocks = (block[4] for block in page.get_text("blocks") if block[6] == 0)
    joined = (re.sub(r"([a-z])-\n(?=[a-z])", r"\1", block).replace("\n", " ").strip() for block in blocks)
    return "\n\n".join(block for block in joined if block)


def ocr_page(page):
    """Read a scanned page with Apple's on-device text recognition, rebuilt into paragraphs."""
    png = page.get_pixmap(dpi=300).tobytes("png")
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(NSData.dataWithBytes_length_(png, len(png)), None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"OCR failed on page {page.number + 1}: {error}")
    lines = []
    for observation in request.results():
        box = observation.boundingBox()  # normalized, origin at the bottom left
        top = 1 - box.origin.y - box.size.height
        text = observation.topCandidates_(1)[0].string()
        # short lines in the outer margins are running footers like "Filters 125"
        if (top > 0.94 or top < 0.04) and len(text.split()) <= 5:
            continue
        lines.append((top, box.origin.x, box.size.height, text))
    lines.sort()
    if not lines:
        return ""
    height = sorted(line[2] for line in lines)[len(lines) // 2]
    paragraphs, previous = [], None
    for top, x, h, text in lines:
        if h > 1.6 * height:  # much taller than body text: a title or heading
            paragraphs.append(f"# {text}")
            previous = None
            continue
        indented = previous and 0.015 < x - previous[1] < 0.1
        gap = previous and top - (previous[0] + previous[2]) > 0.6 * height
        if not previous or indented or gap:
            paragraphs.append(text)
        elif paragraphs[-1].endswith("-") and text[:1].islower():
            paragraphs[-1] = paragraphs[-1][:-1] + text
        else:
            paragraphs[-1] += " " + text
        previous = (top, x, h)
    return "\n\n".join(paragraphs)


def convert_pdf(path):
    doc = pymupdf.open(path)
    markdown = {chunk["metadata"]["page"]: chunk["text"]
                for chunk in pymupdf4llm.to_markdown(doc, page_chunks=True, show_progress=False)}
    pages, methods = [], set()
    for number, page in enumerate(doc, start=1):
        layer = page.get_text("text")
        if word_count(layer) < SCANNED_BELOW:
            pages.append(ocr_page(page))
            methods.add("ocr")
            continue
        md = markdown.get(number, "")
        pages.append(md if word_count(md) >= MARKDOWN_MUST_KEEP * word_count(layer) else plain_text(page))
        methods.add("text")
    body = [clean(page) for page in strip_running_lines(pages)]
    method = methods.pop() if len(methods) == 1 else "mixed"
    text = f"source: {Path(path).name} | pages: {len(doc)} | method: {method}\n\n" + "\n\n".join(
        f"--- page {n} ---\n{page}" for n, page in enumerate(body, start=1)) + "\n"
    return Result(text=text, method=method, pages=len(doc), words=word_count(text))


def junk_share(text):
    """Share of characters that aren't letters, digits, spaces or ordinary punctuation: high means garbled."""
    body = re.sub(r"^source: .*$|^--- page \d+ ---$", "", text, flags=re.MULTILINE)
    junk = re.findall(r"[^\w\s.,;:!?'\"’‘“”()\[\]/%&$€£@#*+=<>|…—–-]", body)
    return len(junk) / max(len(body), 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="folders to walk or single PDFs")
    parser.add_argument("--force", action="store_true", help="reconvert PDFs whose .txt this tool wrote")
    args = parser.parse_args()

    pdfs = find_pdfs(args.paths, force=args.force)
    print(f"{len(pdfs)} PDFs to convert")
    flagged, failed = [], []
    for pdf in pdfs:
        try:
            result = convert_pdf(pdf)
            pdf.with_suffix(".txt").write_text(result.text, encoding="utf-8")
        except Exception as error:
            failed.append(pdf)
            print(f"FAILED {pdf}: {error!r}", file=sys.stderr)
            continue
        per_page, junk = result.words / max(result.pages, 1), junk_share(result.text)
        flag = "  <-- check" if per_page < 40 or junk > 0.02 else ""
        if flag:
            flagged.append(pdf)
        print(f"{result.method:5} {result.pages:4}pg {per_page:6.0f} w/pg {junk:5.1%} junk  {pdf}{flag}")
    print(f"\ndone: {len(pdfs) - len(failed)} converted, {len(flagged)} flagged, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
