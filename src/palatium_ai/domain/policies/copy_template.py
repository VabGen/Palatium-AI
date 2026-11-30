# src/palatium_ai/domain/policies/copy_template.py

"""Match a shipped copy template against text the user or the thread already holds.

Two different questions need the same primitive:

* the assistant asked a slot question («Как к тебе обращаться?») and the user answered it —
  the resolver must recognise *our own* question in the persisted previous answer;
* the thread already contains a greeting — the social renderer must recognise it before it
  greets a second time.

Both are comparisons against copy **this repository ships**, never phrase matching over
user text: the template is the single source (``format``-style ``{name}`` slot included), so
changing the wording updates detection with it. A prefix match is required because the
dialog window stores a truncated excerpt of a long answer.
"""

from __future__ import annotations

import re

from functools import lru_cache

#: ``{name}``-style placeholder in a shipped template: any non-empty run of characters.
_PLACEHOLDER = re.compile(r"\\\{[a-z_]+\\\}")


@lru_cache(maxsize=64)
def template_pattern(template: str) -> re.Pattern[str]:
    """Compile one template into a prefix pattern; whitespace is not significant."""
    collapsed = " ".join(template.split())
    if not collapsed:
        raise ValueError("an empty template cannot be matched")
    escaped = _PLACEHOLDER.sub(".+", re.escape(collapsed))
    return re.compile(rf"^{escaped}", re.IGNORECASE)


def matches_template(text: str, template: str) -> bool:
    """True when ``text`` starts with ``template`` (placeholders match any non-empty run)."""
    candidate = " ".join((text or "").split())
    if not candidate:
        return False
    return template_pattern(template).match(candidate) is not None


def matches_any_template(text: str, templates: tuple[str, ...]) -> bool:
    """True when ``text`` starts with at least one shipped template."""
    return any(matches_template(text, template) for template in templates if template.strip())


__all__ = ["matches_any_template", "matches_template", "template_pattern"]
