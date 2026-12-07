# French catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Keys missing here fall back to the script family's shipped language (Latin → en).

budget_exhausted_greeting =
    { $formality ->
        [informal] Salut ! Je suis là.
       *[formal] Bonjour ! Je suis là.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] Salut, { $name } ! Je suis là.
       *[formal] Bonjour, { $name } ! Je suis là.
    }

social_continuation = Je suis là.

identity_name_stated =
    { $formality ->
        [informal] Tu t'appelles { $name }.
       *[formal] Vous vous appelez { $name }.
    }

identity_location_stated =
    { $formality ->
        [formal] Vous habitez à { $location }.
       *[informal] Tu habites à { $location }.
    }

provenance_unverified = Réponse non confirmée par des sources externes.
assumption_based_on = Cette réponse repose sur une hypothèse.
assumption_basis_optional_retrieval_empty = La recherche dans les sources disponibles n'a rien donné.
assumption_basis_grounding_none_empty = Aucune vérification auprès de sources externes n'a été effectuée pour cette question.
assumption_basis_clarify_demoted_unjustified = La réponse a été donnée sans question de clarification.
clarification_source_required = Il me faut une source : joignez un fichier ou nommez le document qui le confirme.

coverage_read_pages = Lu : { $read } sur { $total } pages.

coverage_partial_document = Une partie du document a été examinée.
