"""File types, names and local storage: what an upload may claim, and what is kept of it."""

import pytest

from rational.filetypes import (
    TypeRules,
    UnsupportedTypeError,
    check_type,
    clean_name,
    content_disposition,
    normalize_type,
    sniff,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
HTML = b"<!DOCTYPE html><html><script>alert(1)</script></html>"
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
ZIP = b"PK\x03\x04" + b"\x00" * 32


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (b"GIF89a....", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "audio/wav"),
        (b"\x00\x00\x00\x18ftypavif", "image/avif"),
        (b"\x00\x00\x00\x18ftypisom", "video/mp4"),
        (PDF, "application/pdf"),
        (ZIP, "application/zip"),
        (HTML, "text/html"),
        (b"\xef\xbb\xbf  \n<HTML>", "text/html"),
        (b"<!-- hi --><p>x", "text/html"),
        (SVG, "image/svg+xml"),
        (b"hello, world", None),
        (b"", None),
    ],
)
def test_the_first_bytes_show_the_common_formats(head, expected):
    assert sniff(head) == expected


def test_a_declared_type_is_reduced_to_a_bare_lower_case_type():
    assert normalize_type("IMAGE/PNG; charset=binary") == "image/png"
    assert normalize_type("") == normalize_type(None) == normalize_type("nonsense") == "application/octet-stream"
    assert normalize_type("text/html\r\nX: y") == "application/octet-stream"


def test_accept_takes_types_wildcards_and_extensions():
    rules = TypeRules.parse(["image/*", ".pdf", "Text/CSV"])
    assert rules.patterns == ("image/*", "application/pdf", "text/csv")
    assert TypeRules.parse("image/png").patterns == ("image/png",)
    assert TypeRules.parse(None).open and TypeRules.parse([]).open
    for bad in ("png", "image", ".nosuchextension", "image/png; q=1"):
        with pytest.raises(ValueError, match="accept"):
            TypeRules.parse([bad])


def test_a_wildcard_never_takes_in_html_or_svg_but_naming_them_does():
    assert TypeRules.parse("image/*").allows("image/png")
    assert not TypeRules.parse("image/*").allows("image/svg+xml")
    assert not TypeRules.parse("text/*").allows("text/html")
    assert TypeRules.parse("image/svg+xml").allows("image/svg+xml")
    assert TypeRules.parse(None).allows("text/html")


def test_a_file_that_is_what_it_says_is_accepted():
    images = TypeRules.parse("image/*")
    assert check_type("image/png", PNG, images) == "image/png"
    assert check_type("image/JPG", JPEG, images) == "image/jpeg"  # another name for jpeg
    assert TypeRules.parse("image/jpg").patterns == ("image/jpeg",)
    assert check_type("application/pdf", PDF, TypeRules.parse(".pdf")) == "application/pdf"
    docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert check_type(docx, ZIP, TypeRules.parse(docx)) == docx  # a zip inside
    assert check_type("text/csv", b"a,b\n1,2\n", TypeRules.parse("text/csv")) == "text/csv"


@pytest.mark.parametrize("body", [HTML, SVG, PDF, ZIP, b"just text", b""])
def test_a_png_that_is_something_else_is_refused(body):
    with pytest.raises(UnsupportedTypeError, match="does not match"):
        check_type("image/png", body, TypeRules.parse("image/png"))


def test_html_sent_as_an_image_is_refused_even_when_anything_goes():
    with pytest.raises(UnsupportedTypeError):
        check_type("image/png", HTML, TypeRules())


def test_a_type_that_is_not_listed_is_refused():
    with pytest.raises(UnsupportedTypeError, match="not accepted"):
        check_type("application/pdf", PDF, TypeRules.parse("image/*"))
    with pytest.raises(UnsupportedTypeError, match="not accepted"):
        check_type("image/svg+xml", SVG, TypeRules.parse("image/*"))


def test_html_declared_as_plain_text_is_refused_where_html_is_not_accepted():
    with pytest.raises(UnsupportedTypeError):
        check_type("text/plain", HTML, TypeRules.parse("text/*"))


def test_binary_data_declared_as_text_is_refused():
    with pytest.raises(UnsupportedTypeError, match="does not match"):
        check_type("text/csv", b"MZ\x90\x00\x03\x00\x00\x00", TypeRules.parse("text/csv"))


def test_an_unknown_type_takes_the_type_of_its_bytes():
    assert check_type("", PNG, TypeRules.parse("image/png")) == "image/png"
    assert check_type("application/octet-stream", b"opaque", TypeRules()) == "application/octet-stream"
    with pytest.raises(UnsupportedTypeError):  # nothing shows what it is, and the input is picky
        check_type("", b"opaque", TypeRules.parse("image/png"))
    with pytest.raises(UnsupportedTypeError):  # its bytes show a type the input does not take
        check_type("", HTML, TypeRules.parse("image/png"))


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("photo.png", "photo.png"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\evil.dll", "evil.dll"),
        ("a\x00b.png", "ab.png"),
        ("line\r\nbreak.txt", "linebreak.txt"),
        ("invoice‮fdp.exe", "invoicefdp.exe"),  # a right-to-left override would show it as .pdf
        ("\x01\x02\x03", "file"),
        ("..", "file"),
        ("", "file"),
        (" . hidden. ", "hidden"),
        ("café.txt", "café.txt"),
        ("x" * 500 + ".jpeg", "x" * 115 + ".jpeg"),
    ],
)
def test_a_file_name_becomes_plain_text(raw, clean):
    assert clean_name(raw) == clean


def test_only_a_short_list_of_types_is_shown_inline():
    assert content_disposition("a.png", "image/png").startswith("inline;")
    for dangerous in ("text/html", "image/svg+xml", "application/xhtml+xml", "application/pdf", "application/zip"):
        assert content_disposition("a", dangerous).startswith("attachment;")


def test_a_download_name_cannot_break_out_of_its_header():
    header = content_disposition('evil".html"; x=\r\nyé 中.txt', "text/plain")
    assert "\r" not in header and "\n" not in header
    assert header.count('"') == 2
    assert "filename*=UTF-8''" in header and "%C3%A9" in header and "%E4%B8%AD" in header
