from pathlib import Path

import pymupdf

from convert import clean, convert_pdf, find_pdfs, plain_text


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_find_pdfs_walks_given_paths_and_skips_already_converted(tmp_path):
    new = touch(tmp_path / "writer" / "a.pdf")
    nested = touch(tmp_path / "zcodex" / "barista" / "deep" / "b.PDF")
    touch(tmp_path / "writer" / "done.pdf")
    touch(tmp_path / "writer" / "done.txt")
    touch(tmp_path / "zcodex" / "mechanic" / "skip.pdf")
    touch(tmp_path / "writer" / "notes.md")

    found = find_pdfs([tmp_path / "writer", tmp_path / "zcodex" / "barista"])

    assert found == [new, nested]


def test_find_pdfs_force_includes_converted_and_accepts_a_single_file(tmp_path):
    done = touch(tmp_path / "writer" / "done.pdf")
    (tmp_path / "writer" / "done.txt").write_text("source: done.pdf | pages: 1 | method: text\n")

    assert find_pdfs([done], force=True) == [done]


def test_clean_collapses_dot_leaders_and_space_runs():
    assert clean("6.    Compressor Oil .........................      21") == "6. Compressor Oil … 21"


def test_clean_rejoins_split_sentences_and_drops_decoration():
    messy = (
        "It is easy to underappreciate the impor-\n"
        "tance of a good grinder.\n"
        "\n"
        "\n"
        "\n"
        "Thanks to John Collins, Ruairí Galavan,\n"
        "\n"
        "and Zara Burke for their help.\n"
        "\n"
        " - • •\n"
        "\n"
        "- a list item\n"
        "- another item\n"
    )
    assert clean(messy) == (
        "It is easy to underappreciate the importance of a good grinder.\n"
        "\n"
        "Thanks to John Collins, Ruairí Galavan, and Zara Burke for their help.\n"
        "\n"
        "- a list item\n"
        "- another item"
    )


def test_clean_drops_long_tracking_urls_but_keeps_short_links_and_unbolds_headings():
    tracking = "https://click.convertkit-mail2.com/75ukdv95l4t2udevl2uzhq02z666/n2hohvhn2wk43qt6/aHR0cHM6Ly93d3cuam9lbG9uc29mdHdhcmUuY29t"
    messy = (
        "# **Intercom on Jobs-to-be-Done**\n"
        "\n"
        f"It's a blog post called [The Joel Test]({tracking}).\n"
        "\n"
        "See [our blog](https://blog.intercom.com/?utm_medium=book&utm_source=internal)."
    )
    assert clean(messy) == (
        "# Intercom on Jobs-to-be-Done\n"
        "\n"
        "It's a blog post called The Joel Test.\n"
        "\n"
        "See [our blog](https://blog.intercom.com/)."
    )


def make_text_pdf(path, bodies):
    doc = pymupdf.open()
    for number, body in enumerate(bodies, start=1):
        page = doc.new_page()
        page.insert_text((72, 40), "The Physics of Filter Coffee", fontsize=9)
        page.insert_textbox(pymupdf.Rect(72, 100, 540, 700), f"{body} {body}", fontsize=11)
        page.insert_text((300, 800), str(number), fontsize=9)
    doc.save(path)
    return path


BODIES = [
    "Grinding coffee well matters more than buying an expensive espresso machine for most home baristas.",
    "Particle size distributions describe how many coffee particles a grinder makes in each size family.",
    "Bimodal distributions have two peaks, one of fine particles and one of coarse boulders in the bed.",
]


def test_text_pdf_gets_header_page_markers_and_loses_running_headers(tmp_path):
    pdf = make_text_pdf(tmp_path / "book.pdf", BODIES)

    result = convert_pdf(pdf)

    lines = result.text.split("\n")
    assert lines[0] == "source: book.pdf | pages: 3 | method: text"
    assert [l for l in lines if l.startswith("--- page")] == ["--- page 1 ---", "--- page 2 ---", "--- page 3 ---"]
    assert "Grinding coffee well matters more than buying an expensive espresso machine" in result.text
    assert "Bimodal distributions have two peaks" in result.text
    assert "The Physics of Filter Coffee" not in result.text
    assert not any(l.strip() in {"1", "2", "3"} for l in lines)


def test_text_pdf_keeps_structure_as_markdown_headings(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "Grinding", fontsize=28)
    page.insert_textbox(pymupdf.Rect(72, 120, 540, 700), " ".join(BODIES * 2), fontsize=11)
    doc.save(tmp_path / "chapter.pdf")

    result = convert_pdf(tmp_path / "chapter.pdf")

    assert any(line.startswith("#") and "Grinding" in line for line in result.text.split("\n"))


def scan_of(page, path):
    picture = page.get_pixmap(dpi=200)
    scan = pymupdf.open()
    scan.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, pixmap=picture)
    scan.save(path)
    return path


def test_scanned_pdf_is_read_with_ocr_into_joined_paragraphs(tmp_path):
    source = pymupdf.open()
    page = source.new_page()
    page.insert_textbox(pymupdf.Rect(72, 100, 400, 400),
                        "Siphon brewers often come with cloth filters, but adapters for paper filters are also sold separately.",
                        fontsize=14)

    result = convert_pdf(scan_of(page, tmp_path / "scan.pdf"))

    assert result.text.startswith("source: scan.pdf | pages: 1 | method: ocr\n")
    assert "Siphon brewers often come with cloth filters, but adapters for paper filters are also sold separately." in result.text


def test_clean_joins_a_sentence_that_continues_after_a_semicolon():
    assert clean("won’t get you there. That’s because products don’t match people;\n\nthey match problems.") == (
        "won’t get you there. That’s because products don’t match people; they match problems.")


def test_plain_text_keeps_side_by_side_columns_apart():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(40, 100, 250, 400), "Attention grabber. Use of italics is beautiful when you read it.", fontsize=11)
    page.insert_textbox(pymupdf.Rect(320, 100, 560, 400), "Have you ever heard of SEMA? It is a fairly esoteric system for measuring teams.", fontsize=11)

    text = plain_text(page)

    assert "Attention grabber. Use of italics is beautiful when you read it." in text
    assert "Have you ever heard of SEMA? It is a fairly esoteric system for measuring teams." in text


def test_scanned_heading_stays_its_own_paragraph(tmp_path):
    source = pymupdf.open()
    page = source.new_page()
    page.insert_text((72, 120), "Grinding", fontsize=34)
    page.insert_textbox(pymupdf.Rect(72, 128, 500, 400),
                        "it is easy to underappreciate the importance of a good grinder in coffee brewing at home.",
                        fontsize=12)

    result = convert_pdf(scan_of(page, tmp_path / "scan.pdf"))

    assert "\n# Grinding\n\nit is easy to underappreciate" in result.text


def test_running_header_removal_keeps_repeated_table_headers_and_headings(tmp_path):
    from convert import strip_running_lines
    pages = [
        f"## Week {n}\n| Exercise | Sets | Reps |\n|---|---|---|\n| Squat | 5 | 5 |\nprogram notes for week {n}\n{n}"
        for n in range(1, 5)
    ]

    kept = strip_running_lines(pages)

    for n, page in enumerate(kept, start=1):
        assert page.split("\n") == [f"## Week {n}", "| Exercise | Sets | Reps |", "|---|---|---|", "| Squat | 5 | 5 |", f"program notes for week {n}"]


def test_clean_keeps_short_list_lines_and_form_fields_apart():
    assert clean("Options:\na) rest\nb) deload") == "Options:\na) rest\nb) deload"
    assert clean("Equipment\nbarbell\nplates") == "Equipment\nbarbell\nplates"
    assert clean("Name: ......\nDate: ......") == "Name: …\nDate: …"
    assert clean("## **A** and **B**") == "## **A** and **B**"


def test_force_never_overwrites_a_txt_this_tool_did_not_write(tmp_path):
    mine = touch(tmp_path / "mine.pdf")
    (tmp_path / "mine.txt").write_text("source: mine.pdf | pages: 1 | method: text\n")
    notes = touch(tmp_path / "notes.pdf")
    (tmp_path / "notes.txt").write_text("frank's handwritten notes")

    assert find_pdfs([tmp_path], force=True) == [mine]


def test_clean_removes_false_strikethrough_that_splits_words():
    assert clean("2.1 ~~—~~ Opera ~~t~~ ions & Main ~~t~~ enance") == "2.1 — Operations & Maintenance"
