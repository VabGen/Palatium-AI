from pathlib import Path

p = Path("src/palatium_ai/domain/policies/continuity.py")
text = p.read_text(encoding="utf-8")
start = text.index("        # Elliptical deepen over a file-bound prior")
end = text.index("        return None\n\n    @staticmethod\n    def _apply_attachment_turn(")
new = '''        # Elliptical deepen over a file-bound prior («раскрой» / «tell me more» /
        # «поясни пункт 3»): Intent may tag social / expand, or leave transformation=none;
        # Contextualizer may start as ``new_topic``. Promote to format+expand so sticky
        # rehydrate runs (alive; structural length + prior_user_turn_was_file_bound).
        #
        # Intent ``transformation=expand`` with Contextualizer ``new_topic`` must still
        # remount format — otherwise sticky clears ``clear_pending:new_topic``.
        elliptical = (
            snap.raw_task in {"social_conversation", "knowledge_request", "response_formatting"}
            and snap.kind in {"answer", "format", "new_topic"}
            and user_text is not None
            and 0 < len(user_text.strip()) < SUBSTANTIVE_USER_PAYLOAD_CHARS
            and bool((assistant_prior or "").strip())
            and cls.prior_user_turn_was_file_bound(dialog)
        )
        if not elliptical:
            return None
        already_expand = (snap.transformation or "").strip() == "expand"
        if snap.transformation != TRANSFORM_DEFAULT and not already_expand:
            return None
        if snap.transformation == TRANSFORM_DEFAULT or (already_expand and snap.kind == "new_topic"):
            snap.kind = "format"
            snap.refers_to_prior = True
            snap.transformation = "expand"
            snap.raw_task = "knowledge_request"
            return "recovered elliptical expand over file"
'''
p.write_text(text[:start] + new + text[end:], encoding="utf-8")
print("patched", start, end)
