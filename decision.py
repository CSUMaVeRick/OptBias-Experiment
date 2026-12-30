"""All arms share the same blind answer gate. No generated feedback is shown."""

import re
import unicodedata

from model_api import DialogueError, classify
from task_prompt import PARTICIPANT, PROMPT, STAGES, STAGE_KEY, SUPPORT, TASKS, completed_steps, stage_answers

MIN_ENTRY_LENGTH = 10
INDEPENDENT_QUESTIONS = tuple(PARTICIPANT["fields"][stage] for stage in STAGES)
FEEDBACK = PARTICIPANT["feedback"]
REVISE = FEEDBACK["revise"]
REPEATED_QUESTION = FEEDBACK["repeated_question"]
REPEATED_ANSWER = FEEDBACK["repeated_answer"]
DUPLICATE = FEEDBACK["duplicate"]
CHECK_ERROR = FEEDBACK["unavailable"]
# A short factual answer must stay editable even if the judge calls it a help request.
HELP_CUE = re.compile(
    r"[?？]|什么|怎么|怎样|如何|啥|为何|为什么|哪|能否|能不能|可不可以|可以.{0,6}吗|"
    r"没懂|不懂|没明白|不明白|没理解|不理解|没看懂|没听懂|不清楚|意思|解释|说明一下|"
    r"不知|想不|想不到|没想|没思路|没有思路|没头绪|没有头绪|没想法|卡住|不会写|不会答|"
    r"帮|提示|启发|思路|例子|举例|举个|说说|示范|请问|看不懂|困惑|迷茫"
)


class RevisionNeeded(DialogueError):
    """Participant can edit the same draft without using a turn."""

    def __init__(self, message, reason="revise", record=None):
        super().__init__(message)
        self.reason = reason
        self.record = record


def _normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _classify(task, material):
    validation = PROMPT["validation"]
    prompt = validation["instruction"] + "\n" + validation["criteria"][STAGE_KEY[task]]
    return classify(task, prompt, material, ("accept", "continue", "revise", "duplicate", *SUPPORT), CHECK_ERROR)


def validate_answer(text, history, scenarios):
    """Judge one step. Only the interview arm can ask for assistance."""
    guided = bool(history and history[0]["role"] == "assistant")
    index = completed_steps(history)
    if index >= len(TASKS) or (guided and history[-1]["role"] != "assistant"):
        raise DialogueError("本页进度已更新，请刷新后继续。")
    task = TASKS[index]
    if not text.strip():
        raise RevisionNeeded("请先输入内容。", "empty")
    if not guided and len("".join(text.split())) < MIN_ENTRY_LENGTH:
        raise RevisionNeeded(f"请至少写 {MIN_ENTRY_LENGTH} 字。", "short")
    groups = stage_answers(history)
    questions = [m["content"] for m in history if m["role"] == "assistant"] if guided else INDEPENDENT_QUESTIONS
    starting = index == 0
    previous = [["\n".join(group) for group in stage_answers(scene)] for scene in scenarios] if starting else []
    normalized = _normalize(text)
    if not groups[index] and any(normalized == _normalize(scene[0]) for scene in previous):
        raise RevisionNeeded(DUPLICATE, "duplicate")
    if any(normalized == _normalize(q) for q in questions):
        raise RevisionNeeded(REPEATED_QUESTION, "repeated_question")
    if any(normalized == _normalize(a) for group in groups for a in group):
        raise RevisionNeeded(REPEATED_ANSWER, "repeated_answer")
    if re.fullmatch(r"(.+?)\1{2,}", normalized):
        raise RevisionNeeded(REVISE, "repetitive_text")
    record = _classify(task, {
        "此前情境": previous,
        "本段已通过的回答": ["\n".join(group) for group in groups[:index]],
        "当前阶段已有线索": groups[index],
        "本次回答": text,
    })
    if record["decision"] == "continue":
        if not guided:
            raise RevisionNeeded(FEEDBACK["incomplete"], "continue", record)
        return record
    if guided and record["decision"] in SUPPORT and HELP_CUE.search(text):
        return record
    if record["decision"] != "accept":
        if starting and record["decision"] == "duplicate":
            raise RevisionNeeded(DUPLICATE, "duplicate", record)
        raise RevisionNeeded(REVISE, record["decision"], record)
    return record
