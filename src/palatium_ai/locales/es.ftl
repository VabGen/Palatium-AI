# Spanish catalog — draft copy, not reviewed by a native speaker yet.
# needs-review: 2026-11-23
#
# Keys missing here fall back to the script family's shipped language (Latin → en).

budget_exhausted_greeting =
    { $formality ->
        [informal] ¡Hola! Estoy aquí.
       *[formal] ¡Buenos días! Estoy aquí.
    }

budget_exhausted_greeting_named =
    { $formality ->
        [informal] ¡Hola, { $name }! Estoy aquí.
       *[formal] ¡Buenos días, { $name }! Estoy aquí.
    }

social_continuation = Estoy aquí.

identity_name_stated =
    { $formality ->
        [informal] Te llamas { $name }.
       *[formal] Usted se llama { $name }.
    }

identity_location_stated =
    { $formality ->
        [formal] Usted vive en { $location }.
       *[informal] Vives en { $location }.
    }

provenance_unverified = Respuesta no confirmada por fuentes externas.
assumption_based_on = Esta respuesta se basa en una suposición.
assumption_basis_optional_retrieval_empty = La búsqueda en las fuentes disponibles no dio resultados.
assumption_basis_grounding_none_empty = No se realizó ninguna comprobación con fuentes externas para esta pregunta.
assumption_basis_clarify_demoted_unjustified = La respuesta se dio sin una pregunta aclaratoria.
clarification_source_required = Necesito una fuente: adjunta un archivo o nombra el documento que lo confirma.

coverage_read_pages = Leídas: { $read } de { $total } páginas.

coverage_partial_document = Se revisó una parte del documento.
