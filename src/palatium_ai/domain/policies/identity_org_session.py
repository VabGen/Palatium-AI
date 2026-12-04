# src/palatium_ai/domain/policies/identity_org_session.py

"""Session-tenant org vs profile slot ask (alive SED identity — no re-ask loop).

When the user is authenticated into СЭД, ``org_id`` on the principal is SoT for
the tenant. Asking «В какой организации ты работаешь?» again is a loop: the
session already answers that axis. Profile ``user.org`` with ``origin=system``
is the same tenant fact — usable for an *explicit* org ask, never dumped into a
broad «что ты обо мне знаешь» overview (writer_memory_facts / I8 tests).
"""

from __future__ import annotations

from palatium_ai.domain.memory.profile_facts import ProfileFact, ProfileProjection, ProfileSlot

_ORG_SLOT: ProfileSlot = "user.org"

_SESSION_ORG_COPY: dict[str, str] = {
    "ru": "По сессии СЭД ты в организации {org}.",
    "en": "Your SED session is in organisation {org}.",
}


#: Bare post-ask org fills stay short (name / acronym). Longer nominal matches like
#: «создай новый документ» are imperatives SlotAnswer over-accepts — not org values.
_MAX_BARE_ORG_FILL_WORDS = 2


class IdentityOrgSessionPolicy:
    """Pure: when an explicit ``user.org`` ask may ask vs answer from session/tenant."""

    @staticmethod
    def session_org_id(raw: str | None) -> str | None:
        token = (raw or "").strip()
        return token or None

    @classmethod
    def tenant_org_value(
        cls,
        profile: ProfileProjection | None,
        *,
        session_org_id: str | None,
    ) -> str | None:
        """Best tenant org string: verified profile fact (any origin), then session id."""
        fact = profile.for_slot(_ORG_SLOT) if profile is not None else None
        if fact is not None:
            value = (fact.value or "").strip()
            if value and fact.trust == "verified":
                return value
        return cls.session_org_id(session_org_id)

    @classmethod
    def may_ask_org(
        cls,
        profile: ProfileProjection | None,
        *,
        session_org_id: str | None,
    ) -> bool:
        """False when session/tenant already answers the org axis."""
        return cls.tenant_org_value(profile, session_org_id=session_org_id) is None

    @classmethod
    def render_org_line(
        cls,
        profile: ProfileProjection | None,
        *,
        session_org_id: str | None,
        lang: str,
    ) -> str | None:
        """Explicit org-ask answer from tenant SoT; ``None`` → caller may ask."""
        org = cls.tenant_org_value(profile, session_org_id=session_org_id)
        if org is None:
            return None
        fact: ProfileFact | None = profile.for_slot(_ORG_SLOT) if profile is not None else None
        # User-stated org (non-system): plain value, same as other slots.
        if fact is not None and fact.origin != "system" and fact.asserts_user_fact:
            return f"{org}."
        template = _SESSION_ORG_COPY.get(lang) or _SESSION_ORG_COPY["ru"]
        return template.format(org=org)

    @classmethod
    def answered_open_org_slot(
        cls,
        *,
        prior_assistant_text: str | None,
        user_text: str,
    ) -> bool:
        """True when the user filled the open org ask (stated org or short bare name).

        Intent re-emitting ``identity_question``/``user.org`` after the shipped org
        question is a loop unless this returns True. SlotAnswer alone is not enough:
        three-word imperatives match its nominal rule without being org names.
        """
        _ = cls
        from palatium_ai.domain.memory.profile_slots import slot_question_templates
        from palatium_ai.domain.policies.copy_template import contains_any_template
        from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
        from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy

        prior = prior_assistant_text or ""
        if not contains_any_template(prior, slot_question_templates("user.org")):
            return False
        if ExtractAdmissionPolicy.profile_capture_signal(user_text) == "user.org":
            return True
        answer = SlotAnswerPolicy.resolve(prior_assistant_text=prior, user_text=user_text)
        if answer is None or answer.slot != "user.org":
            return False
        return len(answer.value.split()) <= _MAX_BARE_ORG_FILL_WORDS


__all__ = ["IdentityOrgSessionPolicy"]
