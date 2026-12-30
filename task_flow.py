"""Persist each submission before validation, and each accepted response before generation."""
from time import monotonic
from uuid import uuid4

from decision import RevisionNeeded, validate_answer
from dialogue import DIALOGUE_VERSION, OPENING_REQUEST, STAGES_PER_SCENARIO, SUPPORT, stream_followup
from model_api import DialogueError
from storage import Event, StaleSession
from task_prompt import completed_steps

INDEPENDENT_VERSION = "independent-" + DIALOGUE_VERSION


def _elapsed(start):
    return round((monotonic() - start) * 1000)


def begin_attempt(store, session, text, *, asking=False):
    history = session.data.get("current_dialogue", [])
    step = 1 + completed_steps(history)
    action = "ask" if asking else "confirm" if session.condition == "independent" else "send"
    attempt = Event("answer_submitted", {"content": text, "action": action},
                    step, uuid4().hex)
    store.record_event(session, attempt)
    return attempt


def check_attempt(store, session, attempt):
    """Commit the validation outcome and accepted text in one transaction."""
    started = monotonic()
    history = session.data.get("current_dialogue", [])
    text = attempt.payload["content"].strip()
    asking = attempt.payload["action"] == "ask"
    step, key = attempt.step, attempt.attempt_id
    try:
        if session.data.get("pending_help") or attempt.step != completed_steps(history) + 1:
            raise DialogueError("本页进度已更新，请刷新后继续。")
        record = validate_answer(text, history, session.data.get("scenarios", []))
        if asking and record["decision"] not in SUPPORT:
            raise RevisionNeeded("这条内容看起来是回答。请点「发送」提交，或写下想问助手的问题。",
                                 "answer_as_question", record)
    except RevisionNeeded as exc:
        store.record_event(session, Event("answer_validated", {
            "outcome": "duplicate" if exc.reason == "duplicate" else "revise",
            "source": "model" if exc.record else "local", "reason": exc.reason,
            "feedback": str(exc), "validation": exc.record, "duration_ms": _elapsed(started),
        }, step, key))
        raise
    except DialogueError as exc:
        store.record_event(session, Event("validation_failed", {
            "feedback": str(exc), "duration_ms": _elapsed(started),
            "error_type": getattr(exc, "error_type", type(exc).__name__),
        }, step, key))
        raise

    answer = {"role": "user", "content": text, "timestamp": attempt.at, "step": step,
              "validation": record, "attempt_id": key}
    outcome = record["decision"]
    updates = {"dialogue_version": INDEPENDENT_VERSION if session.condition == "independent"
               else DIALOGUE_VERSION}
    if outcome in SUPPORT:
        answer["kind"] = outcome
        updates["pending_help"] = answer
    else:
        updates["current_dialogue"] = [*history, answer]
    event = Event("answer_validated", {"outcome": outcome, "source": "model",
                                      "validation": record, "duration_ms": _elapsed(started)}, step, key)
    try:
        return store.save(session, stage="task", updates=updates, event=event)
    except StaleSession:
        store.record_event(session, Event("submission_superseded", {"validation": record}, step, key))
        raise


def generate_reply(store, session, efficacy_level, demographics, *, retry=False):
    """Resume from the persisted turn. A retry never submits the answer again."""
    history = session.data.get("current_dialogue", [])
    pending = session.data.get("pending_help")
    support = pending["kind"] if pending else None
    if session.condition == "independent" or (not pending and len(history) % 2):
        raise DialogueError("本页进度已更新，请刷新后继续。")
    completed = completed_steps(history)
    closing = completed == STAGES_PER_SCENARIO
    kind = support or ("summary" if closing else "question" if history else "opening")
    step = min(1 + completed, STAGES_PER_SCENARIO)
    messages = [*history, pending] if pending else history
    key = messages[-1].get("attempt_id") if messages else None
    request = {"request_id": uuid4().hex, "kind": kind, "retry": retry,
               "dialogue_version": DIALOGUE_VERSION}
    store.record_event(session, Event("ai_requested", request, step, key))
    started = monotonic()
    metadata = {}
    text = ""
    try:
        for text in stream_followup(
            session.condition, messages, efficacy_level, demographics=demographics,
            scenario_number=len(session.data.get("scenarios", [])) + 1,
            metadata=metadata, support=support,
        ):
            yield text
    except (DialogueError, GeneratorExit) as exc:
        store.record_event(session, Event("ai_failed", {
            **request, "error_type": getattr(exc, "error_type", type(exc).__name__),
            "feedback": str(exc), "partial_content": text, "metadata": metadata,
            "duration_ms": _elapsed(started),
        }, step, key))
        raise

    reply = {"role": "assistant", "content": text, "timestamp": metadata["completed_at"], "step": step,
             "metadata": metadata, "request_id": request["request_id"]}
    if support or closing:
        reply["kind"] = kind
    if pending:
        question = history[-1]
        exchanges = [*question.get("support", []), [pending, reply]]
        display = [*history[:-1], {**question, "support": exchanges}]
    else:
        display = [*history, reply]
    result = {**request, "content": text, "metadata": metadata}
    try:
        store.save(session, stage="task", updates={
            "current_dialogue": display, "pending_help": None,
            "dialogue_version": DIALOGUE_VERSION, "opening_request": OPENING_REQUEST,
        }, event=Event("ai_completed", result, step, key))
    except StaleSession:
        store.record_event(session, Event("ai_superseded", result, step, key))
        raise
