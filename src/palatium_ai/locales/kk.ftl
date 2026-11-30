# Palatium AI — user-facing copy for machine reason codes (ADR 0020, SPEC-007).
#
# This is a catalog of *guarantees*: the copy a turn owes when a model call is not
# allowed or not left (budget exhausted, refusal, measured coverage, repeat fuse).
# Conversation itself is written by the model; these lines are system text.
#
# Format: Fluent (fluent.runtime). Placeables are `{ $name }`; the runtime adapter
# `application/i18n.py` projects them onto the shipped Python `{name}` templating, so
# a template that is also matched against earlier answers (copy_template.py) keeps
# working. A message may select on `$formality` (unset/formal/informal).
#
# Parity contract: `en` is the canonical locale and must carry every key; other
# locales fall back per key to `en`. See docs/specs/i18n.md.

coverage_read_pages = Оқылды: { $read } / { $total } бет.

coverage_read_units = Оқылды: { $read } / { $total } бөлік.

coverage_size_unknown = Оқылды: { $read } — дереккөз көлемі анықталмаған.

coverage_evidence = Дәл дәйектелген тармақтар: { $with_evidence } / { $total }.

grounded_summary_body = Дәйектелген тармақтар: { $findings }.

provenance_unverified = Жауап сыртқы дереккөздермен расталмаған.
assumption_based_on = Бұл жауап болжамға негізделген.
assumption_basis_optional_retrieval_empty = Қолжетімді дереккөздерден ештеңе табылмады.
assumption_basis_grounding_none_empty = Бұл сұрақ бойынша сыртқы дереккөздерге тексеру жүргізілген жоқ.
assumption_basis_clarify_demoted_unjustified = Жауап нақтылау сұрағынсыз берілді.
