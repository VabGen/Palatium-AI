"""Repro: what the worker-writer parser does with a double-escaped coder summary."""

from palatium_ai.application.agents.formatter.markdown_parser import gfm_source_blocks

REAL = """```python
def clean_and_sort(numbers: list) -> list:
    # dedupe + sort
    return sorted(set(numbers))
```

```html
<!DOCTYPE html>
<html lang="ru"><body><h1>Привет</h1></body></html>
```
"""

# Same draft, but the model double-escaped newlines inside the JSON string:
# json.loads gives literal backslash-n instead of a line break.
DOUBLE = REAL.replace("\n", "\\n")

for name, text in (("real newlines", REAL), ("literal \\n", DOUBLE)):
    _title, blocks = gfm_source_blocks(text)
    print(f"{name}: blocks={len(blocks)} types={[b.type for b in blocks]}")
    for block in blocks:
        lang = getattr(block, "language", None)
        content = getattr(block, "content", None) or getattr(block, "text", "")
        print(f"   lang={lang!r} first80={content[:80]!r}")
