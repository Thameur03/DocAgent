import io
import zipfile

import pytest
from docx import Document as WordDocument
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.agents.deterministic import check_document
from app.core.errors import AppError
from app.models.schemas import Document, Paragraph
from app.services.documents import parse_upload, segment


def document(text):
    return Document(
        id="d",
        title="Test",
        version=1,
        paragraphs=[Paragraph(id=p["id"], text=p["text"]) for p in segment(text)],
    )


def pdf_bytes(text="A readable PDF"):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_docx_imports_through_isolated_parser(client):
    word = WordDocument()
    word.add_paragraph("First paragraph")
    word.add_table(rows=1, cols=2).rows[0].cells[0].text = "Table content"
    word.add_paragraph("Last paragraph")
    buffer = io.BytesIO()
    word.save(buffer)
    result = client.post(
        "/api/v1/documents/import", files={"file": ("test.docx", buffer.getvalue())}
    )
    assert result.status_code == 201
    assert [p["text"].strip() for p in result.json()["paragraphs"]] == [
        "First paragraph",
        "Table content",
        "Last paragraph",
    ]
    result = client.post("/api/v1/documents/import", files={"file": ("test.pdf", pdf_bytes())})
    assert result.status_code == 201
    assert result.json()["paragraphs"][0]["text"] == "A readable PDF"


def test_parser_limits_and_encoding(settings):
    assert parse_upload("f.txt", b"\xef\xbb\xbfHello", settings) == "Hello"
    with pytest.raises(AppError):
        parse_upload("f.txt", b"\xff\xfeinvalid", settings)
    with pytest.raises(AppError):
        parse_upload("f.txt", b"\x00binary", settings)
    settings.max_document_chars = 100
    with pytest.raises(AppError) as caught:
        parse_upload("f.txt", b"x" * 101, settings)
    assert caught.value.status == 413
    settings.max_zip_expanded_mb = 1
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "x" * 1_100_000)
    with pytest.raises(AppError) as caught:
        parse_upload("bomb.docx", buffer.getvalue(), settings)
    assert caught.value.code == "archive_too_large"


def test_numeric_and_missing_information_rules():
    text = "En 2024, 15000 visiteurs.\nLa fréquentation a augmenté de 20 %, soit 17000 visiteurs.\nLe responsable est :\nLes dépenses comprennent 3000 euros de matériel\net 2000 euros de transport.\nLe total est de 4000 euros.\n2 + 3 = 6"
    findings = check_document(document(text))
    assert [f.category for f in findings].count("numerical") == 3
    assert [f.category for f in findings].count("missing_information") == 1
    assert all(e.quote in text for f in findings for e in f.evidence)
    clean = (
        text.replace("17000", "18000")
        .replace("4000", "5000")
        .replace("2 + 3 = 6", "2 + 3 = 5")
        .replace("Le responsable est :", "Le responsable est : Lina")
    )
    assert check_document(document(clean)) == []


def test_no_unsupported_arithmetic_inference():
    assert (
        check_document(
            document("The office has 10 staff.\nThere are 20 chairs.\nThe total cost is 90 euros.")
        )
        == []
    )
    assert (
        check_document(document("Expenses include 100 euros and 20 dollars.\nTotal is 120 euros."))
        == []
    )
