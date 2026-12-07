# Chinese catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Han has no Latin fallback by design: an English coverage line inside a Chinese answer is
# a defect (`tests/unit/test_coverage_lines.py`). Missing keys therefore stay silent until
# this file is completed, not English.

budget_exhausted_greeting =
    { $formality ->
        [informal] 你好！我在。
       *[formal] 您好！我在。
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] 你好，{ $name }！我在。
       *[formal] 您好，{ $name }！我在。
    }

social_continuation = 我在。

identity_name_stated =
    { $formality ->
        [informal] 你叫{ $name }。
       *[formal] 您叫{ $name }。
    }

identity_location_stated = 你住在 { $location }。

provenance_unverified = 该回答未获外部来源证实。
assumption_based_on = 该回答基于一项假设。
assumption_basis_optional_retrieval_empty = 在可用的来源中没有检索到内容。
assumption_basis_grounding_none_empty = 该问题未对外部来源进行核对。
assumption_basis_clarify_demoted_unjustified = 该回答未经过追问确认。
clarification_source_required = 我需要来源：请附上文件或指出能证实这一点的文档。

coverage_read_pages = 已读：{ $read } / { $total } 页。

coverage_partial_document = 已查看文档的一部分。
