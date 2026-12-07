from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy
for a in ["дай по нему рекомендации", "что в этом файле?", "какие реквизиты договора"]:
    print(a, ValueGroundingPolicy.classify_ask(a), ValueGroundingPolicy.expected_fields_for_ask(a))
