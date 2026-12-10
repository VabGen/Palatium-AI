from pathlib import Path
p=Path("src/palatium_ai/application/services/intent_service.py")
text=p.read_text(encoding="utf-8")
lines=text.splitlines(keepends=True)
start=next(i for i,l in enumerate(lines) if "async def _discard_failed_sed_turn" in l)
end=next(i for i,l in enumerate(lines[start:], start) if "async def _commit_turn_state" in l)
new='''    async def _claim_turn_replay(
        self,
        *,
        thread_id: str,
        task_id: str,
        content: str,
        payload: dict[str, object] | None,
    ) -> ReplayPlan:
        """Claim a repeated turn id before the retry runs (owner step 1.8).

        The widget heals ``sed_token_missing``/``sed_unauthorized`` by re-exchanging the
        host token and repeating the *same* turn id once. The store performs the whole
        decision in one transaction under the thread lock (``plan_turn_replay``):

        * the failed user/assistant pair is deleted **by row id** and the retry's user
          turn is appended — exactly once;
        * a finished answer with that id is never erased, and a retry that arrives while
          another tab already owns the id writes nothing (``is_duplicate``).

        Duplicate retries still answer their own tab; ``persist_turn=False`` only stops
        the transcript from gaining a second copy. A row without an id, a hole in ``seq``
        or a reused id earlier in the thread is fail-closed: nothing is deleted.
        """
        store = self._dialog_turn_store
        if store is None:
            return ReplayPlan(ReplayDecision.ORDINARY)
        plan = await store.claim_turn_replay(
            thread_id=thread_id,
            task_id=task_id,
            content=content,
            payload=dict(payload) if payload is not None else None,
        )
        log = logger.info if plan.decision is ReplayDecision.REPLAY else logger.warning
        log(
            "turn.replay_claim",
            thread_id=thread_id,
            task_id=task_id,
            decision=plan.decision.value,
            deleted=len(plan.delete_ids),
        )
        return plan

'''
lines[start:end]=[new]
p.write_text("".join(lines), encoding="utf-8")
print("replaced", start+1, end)
