import sys
sys.path.insert(0, "tests/unit")
import test_skill_catalog_budget as t

mine = {
 "palatium_ai.domain.types.axes",
 "palatium_ai.domain.policies.general_task",
 "palatium_ai.domain.policies.file_reference",
 "palatium_ai.domain.policies.answer_source",
 "palatium_ai.domain.policies.continuity",
 "palatium_ai.domain.policies.presentation",
 "palatium_ai.domain.policies.provenance",
 "palatium_ai.domain.hitl.interaction_policy",
 "palatium_ai.application.agents.intent_classifier.parsing",
 "palatium_ai.application.agents.intent_classifier.prompts",
 "palatium_ai.application.agents.formatter.lead",
}
loaded = sorted(n for n in sys.modules if n.startswith("palatium_ai"))
print("loaded palatium modules:", len(loaded))
print("MY MODULES LOADED:", sorted(mine & set(loaded)))
print("--- loaded:"); [print(" ", n) for n in loaded]
