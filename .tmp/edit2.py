from pathlib import Path
p=Path("src/palatium_ai/application/services/intent_hitl_flow.py")
t=p.read_text(encoding="utf-8")
old="""        revision = turn_revision(formatted, final_state)
        if self._dialog_turn_store is not None:
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(formatted),
                task_id=task_id,
                payload=assistant_turn_payload(
                    formatted,
                    revision=revision,
                    response_shape=resolved_response_shape,
                    answer_source=resolved_answer_source,
                    clarify_answer_source=resolved_clarify_answer_source,
                    attachment_scope=resolved_attachment_scope,
                ),
            )"""
new="""        revision = turn_revision(formatted, final_state)
        if self._dialog_turn_store is not None and not is_turn_persistence_suppressed():
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(formatted),
                task_id=task_id,
                payload=assistant_turn_payload(
                    formatted,
                    revision=revision,
                    response_shape=resolved_response_shape,
                    answer_source=resolved_answer_source,
                    clarify_answer_source=resolved_clarify_answer_source,
                    attachment_scope=resolved_attachment_scope,
                ),
            )"""
assert t.count(old)==1, t.count(old)
t=t.replace(old,new)
old2="""        if self._dialog_turn_store is not None:
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(result),
                task_id=task_id,
                payload=assistant_turn_payload(result),
            )"""
new2="""        if self._dialog_turn_store is not None and not is_turn_persistence_suppressed():
            await self._dialog_turn_store.append_turn(
                thread_id=thread_id,
                role="assistant",
                content=assistant_turn_content(result),
                task_id=task_id,
                payload=assistant_turn_payload(result),
            )"""
assert t.count(old2)==1, t.count(old2)
t=t.replace(old2,new2)
p.write_text(t,encoding="utf-8")
print("ok")
