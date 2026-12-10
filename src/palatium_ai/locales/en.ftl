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

mcp_empty_result = No results found for the request.

mcp_tool_error = Could not retrieve data. Try again later.

sed_auth_required = The EDMS link dropped: the access expired or was not supplied. Reconnect to the EDMS and repeat the request — search and cards become available again.

sed_forbidden = Your EDMS account has no rights for this operation. Ask the EDMS administrator to review the rights.

sed_not_found = The EDMS has no such object — check the number, date or title, and refine the request.

sed_request_invalid = The EDMS rejected the request parameters. Refine the wording and try again.

sed_unavailable = The EDMS is not responding, so I could not retrieve data from it. Repeat the request later — some questions can be answered from attached files.

sed_write_failed = The EDMS rejected the change — the document was not modified. Try again later, or check the card in the EDMS.

sed_write_unconfirmed = The request reached the EDMS, but there is no confirmation of the outcome: I am not asserting the change was applied. Check the card in the EDMS before repeating.

mcp_server_unavailable = The corporate search module is temporarily unavailable. Try again later, or refine the request — some questions can be answered without the external base.

mcp_server_unavailable_with_files = The corporate search module is temporarily unavailable, so I cannot search the corporate base right now. I can still analyse the files attached to this message.

connector_not_connected = This service is not connected to your account, so I cannot perform the action and will not invent a result. Connect the account in the Plugins section — the tool becomes available after that.

connector_expired = Access to this service has expired: the account connection no longer works. Reconnect the account in the Plugins section — until then the tool is not called.

connector_not_configured = This service is not configured by the deployment administrator, so the tool is unavailable. Please contact your Palatium administrator.

connector_unavailable = This service's tools are not published in this deployment yet, so I cannot perform the action. Try again later or tell your administrator.

attachment_text_unavailable = Could not extract text from the attached file. Try another format, or check the scan quality.

grounding_required_no_evidence = After searching the requested fields in the inspected source fragments, I found no confirmation. I am not asserting missing data — name the field to look for, or attach another file.

grounding_required_field_absent_document = The document was read in full and the requested fields are not stated in it — { $fields }. The document carries no confirmation.

grounding_required_field_absent_partial = The document was not read in full: the requested fields were not found in the part reviewed — { $fields }. I am not asserting they are absent from the document.

coverage_read_pages = Read: { $read } of { $total } pages.

coverage_partial_document = Part of the document was reviewed.

citation_source_unnamed = file { $number }

budget_exhausted_honest_exit = I could not finish checking the answer: the turn hit its model-call limit. I am not asserting anything unverified — below is only what was confirmed, and what was missing.

budget_exhausted_greeting = Hello! I'm here.

budget_exhausted_greeting_named = Hello, { $name }! I'm here.

social_continuation = I'm here.

repeat_suppressed = I am repeating the same answer to the same request — that is a fault on my side. Tell me what to change: the content, the format, or the source.

budget_exhausted_missing = What was missing: { $items }

clarification_source_required = I need a source to answer: attach a file or name the document that confirms it.

clarification_dialog_withheld = I can't read this conversation's transcript right now, so I won't retell it from memory. Send the request again, or tell me which part you need.

budget_exhausted_intent_unknown = I did not get to work out what is being asked: the turn hit its model-call limit before the first step. Send the request again and I will continue from there.

budget_exhausted_missing_intent = an understanding of the task

budget_exhausted_capability_intro = Here is what I can do:

budget_exhausted_capability_documents = read an attached document and answer from it with citations

budget_exhausted_capability_search = search corporate systems while access to them is available

budget_exhausted_capability_memory = remember confirmed facts about you across sessions

budget_exhausted_capability_clarify = ask a clarifying question when the data for an answer is missing

grounded_summary_title = What the source confirms

grounded_partial_title = Partial answer: partly verified

grounded_summary_body = Confirmed findings: { $findings }.

grounded_missing_line = What was missing: { $items }

grounded_absent_title = Field not stated in the document

grounded_absent_line = Not stated in the document: { $items }

grounded_partial_absence_title = Not found in the part reviewed

grounded_partial_absence_line = Not found in the part of the document reviewed: { $items }

provenance_unverified = Answer not confirmed by external sources.

grounded_kind_fact = Facts

grounded_kind_risk = Risks

grounded_kind_violation = Violations

grounded_kind_recommendation = Recommendations

grounded_kind_gap = Gaps in the document

lead_document_analysis = Understood: you want an analysis of the attached document. Reading it and collecting confirmed points.

lead_document_generic = Understood. Working through the material and assembling the answer.

lead_search = Understood: this needs a corporate search. Looking for sources.

lead_plan = Understood: you want an action plan. Assembling the steps.

lead_comparison = Understood: you want a comparison. Lining up the objects by attribute.

off_graph_attachment_analysis_empty = The attachment was analysed, but no details could be retrieved.

off_graph_attachment_indexed = The attachment is indexed in the knowledge base.

off_graph_attachment_restored = The attachment is restored from quarantine.

off_graph_memory_saved = The entry is saved to memory.

off_graph_memory_forgotten = The entry is removed from memory.

off_graph_memory_cleared = Memory is cleared; the graph will be updated in the background.

# P1-1: the clear ran into its thread page. The sentence must not read like a complete erase.
off_memory_cleared_partial = Memory is cleared for the { $limit } most recently active threads; older threads are outside this clear's scope.

off_graph_memory_verified = The fact is confirmed and will be used as reliable.

off_graph_memory_rejected = The fact is rejected: the entry is marked unreliable and will not be used as a fact.

off_graph_memory_extraction_queued = Fact extraction from this conversation is queued.

off_graph_skill_created = The skill “{ $skill }” is created.

off_graph_skill_updated = The skill “{ $skill }” is updated.

off_graph_skill_deleted = The skill “{ $skill }” is deleted.

off_graph_skill_managed = The skill action is complete.

off_graph_code_executed = Python Run finished.

off_graph_code_execute_result = Python Run: { $outcome }{ $detail }

# ── Identity (SPEC-005 §4/§7, I8). English has no ты/вы distinction, so these lines carry
# ── no $formality select; the register is still stated in the ru/uk/be/de/fr/es/zh files.
identity_name_stated = Your name is { $name }.

identity_name_restated = I remember: your name is { $name }. What should I do?

identity_location_stated = You live in { $location }.

identity_correction_ack = Sorry, I got that wrong — { $statement }

address_preference_ack = Okay, { $name }.

assumption_based_on = This answer relies on an assumption.
# Why the turn proceeded on an assumption (closed code → one factual sentence, ADR 0023).
assumption_basis_optional_retrieval_empty = The search of available sources returned nothing.
assumption_basis_grounding_none_empty = No check against external sources was run for this question.
assumption_basis_clarify_demoted_unjustified = The answer was given without a clarifying question.
