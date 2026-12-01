"""CodeBlock.filename — basename-only chrome for Smart Code Blocks (Big Tech 2026)."""

from __future__ import annotations

import pytest

from pydantic import ValidationError

from palatium_ai.application.agents.formatter.document_markdown import document_to_markdown
from palatium_ai.domain.content import CodeBlock, ContentDocument, DocumentMeta
from palatium_ai.domain.content.code_text import parse_fence_info, sanitize_code_filename
from palatium_ai.domain.content.markdown_blocks import prose_to_blocks


def test_sanitize_code_filename_keeps_basename_only() -> None:
    assert sanitize_code_filename("src/app.py") == "app.py"
    assert sanitize_code_filename(r"C:\proj\main.ts") == "main.ts"
    assert sanitize_code_filename("  App.tsx  ") == "App.tsx"
    assert sanitize_code_filename("") is None
    assert sanitize_code_filename("..") is None
    assert sanitize_code_filename("a\nb") is None


def test_parse_fence_info_splits_language_and_filename() -> None:
    assert parse_fence_info("python") == ("python", None)
    assert parse_fence_info("python:app.py") == ("python", "app.py")
    assert parse_fence_info("python app.py") == ("python", "app.py")
    assert parse_fence_info("typescript:src/lib/util.ts") == ("typescript", "util.ts")
    assert parse_fence_info("app.py") == ("text", "app.py")
    assert parse_fence_info("") == ("text", None)


def test_code_block_rejects_path_and_keeps_basename() -> None:
    block = CodeBlock(language="python", content="x = 1\n", filename="pkg/mod.py")
    assert block.filename == "mod.py"


def test_code_block_empty_filename_becomes_none() -> None:
    block = CodeBlock(language="python", content="x = 1\n", filename="  ")
    assert block.filename is None


def test_markdown_fence_round_trip_preserves_filename() -> None:
    original = CodeBlock(language="python", content="x = 1\ny = 2", filename="demo.py")
    document = ContentDocument(
        locale="ru-RU",
        blocks=(original,),
        meta=DocumentMeta(confidence=1.0, requires_review=False),
    )
    markdown = document_to_markdown(document)
    assert "```python:demo.py\n" in markdown
    _title, blocks = prose_to_blocks(markdown)
    assert len(blocks) == 1
    assert isinstance(blocks[0], CodeBlock)
    assert blocks[0].language == "python"
    assert blocks[0].filename == "demo.py"
    assert blocks[0].content == "x = 1\ny = 2"


def test_prose_fence_with_filename_info_string() -> None:
    _title, blocks = prose_to_blocks("```css styles.css\nbody { margin: 0; }\n```\n")
    assert len(blocks) == 1
    assert isinstance(blocks[0], CodeBlock)
    assert blocks[0].language == "css"
    assert blocks[0].filename == "styles.css"


def test_legacy_payload_without_filename_still_validates() -> None:
    block = CodeBlock.model_validate({"type": "code", "language": "python", "content": "print(1)"})
    assert block.filename is None


def test_whitespace_only_content_still_rejected() -> None:
    with pytest.raises(ValidationError):
        CodeBlock(language="python", content="   ", filename="x.py")
