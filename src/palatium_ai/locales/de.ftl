# German catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Keys missing here fall back to the script family's shipped language (Latin → en).

budget_exhausted_greeting =
    { $formality ->
        [informal] Hallo! Ich bin da.
       *[formal] Guten Tag! Ich bin da.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] Hallo, { $name }! Ich bin da.
       *[formal] Guten Tag, { $name }! Ich bin da.
    }

social_continuation = Ich bin da.

identity_name_stated =
    { $formality ->
        [informal] Du heißt { $name }.
       *[formal] Sie heißen { $name }.
    }

identity_location_stated =
    { $formality ->
        [formal] Sie wohnen in { $location }.
       *[informal] Du wohnst in { $location }.
    }

provenance_unverified = Antwort nicht durch externe Quellen bestätigt.
assumption_based_on = Diese Antwort beruht auf einer Annahme.
assumption_basis_optional_retrieval_empty = Die Suche in den verfügbaren Quellen ergab nichts.
assumption_basis_grounding_none_empty = Für diese Frage wurde keine Prüfung gegen externe Quellen durchgeführt.
assumption_basis_clarify_demoted_unjustified = Die Antwort wurde ohne Rückfrage gegeben.
clarification_source_required = Ich brauche eine Quelle: Fügen Sie eine Datei bei oder nennen Sie das Dokument, das es bestätigt.

coverage_read_pages = Gelesen: { $read } von { $total } Seiten.

coverage_partial_document = Ein Teil des Dokuments wurde geprüft.
