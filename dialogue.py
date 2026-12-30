"""Adaptive, participant-grounded questions and summaries, streamed as received."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from collections.abc import Iterator, Mapping, Sequence

import httpx

from model_api import DialogueError, _read_stream, _settings
from task_prompt import (
    DIALOGUE_VERSION, PROFILES, PROMPT, SCENARIO_COUNT, STAGE_KEY, SUPPORT, TASKS, completed_steps, stage_answers,
)

STAGES_PER_SCENARIO = len(TASKS)
OPENING_REQUEST = PROMPT["opening_request"]


def _step(history, support):
    if support is not None and (not history or support not in SUPPORT):
        raise DialogueError("当前步骤无法提供提示，请刷新后重试。")
    index = completed_steps(history[:-1] if support else history)
    if index > len(TASKS) or (support and index == len(TASKS)):
        raise DialogueError("当前阶段已完成，请刷新后继续。")
    return TASKS[index] if index < STAGES_PER_SCENARIO else "summary"


def _make_messages(
    condition: str,
    history: Sequence[Mapping[str, str]],
    efficacy_level: str | None,
    *,
    demographics=None,
    scenario_number=1,
    support=None,
) -> list[dict[str, str]]:
    if condition not in PROFILES:
        raise DialogueError("当前条件无需模型追问。")
    if len(history) % 2 or not 1 <= scenario_number <= SCENARIO_COUNT:
        raise DialogueError("当前情境的对话轮次有误。")
    step = _step(history, support)
    if step == "summary":
        # Closing is a separate transformation, without the interviewer role or profile.
        return [
            {"role": "system", "content": PROMPT["summary"]},
            {"role": "user", "content": json.dumps(
                dict(zip(TASKS, stage_answers(history))), ensure_ascii=False
            )},
        ]
    prompt = PROFILES[condition]
    if condition in ("personalized", "personalized_combined"):
        if efficacy_level not in ("高", "低"):
            raise DialogueError("本次对话缺少有效的反诈自我效能感等级。")
        prompt = prompt.replace("{AVG_SE_level}", efficacy_level)
    if condition in ("personalized_demo", "personalized_combined"):
        for key in ("DEM_RESID", "DEM_AGE", "DEM_GENDER", "DEM_EDU", "DEM_INCOME"):
            if not demographics or key not in demographics:
                raise DialogueError("本次对话缺少完整的人口统计信息。")
            prompt = prompt.replace("{" + key + "}", str(demographics[key]))
    scene = PROMPT["scene_number"].format(scenario_number=scenario_number, scenario_count=SCENARIO_COUNT)
    instructions = [prompt, PROMPT["guidance"], scene, PROMPT[STAGE_KEY[step]]]
    if support:
        instructions.append(PROMPT[support])
    elif history and history[-1].get("validation", {}).get("decision") == "continue":
        instructions.append(PROMPT["continue"])
    prompt = "\n\n".join(instructions)
    messages = [{"role": "system", "content": prompt}]
    messages.append({"role": "user", "content": OPENING_REQUEST})
    for index, message in enumerate(history):
        role = "assistant" if index % 2 == 0 else "user"
        content = message.get("content")
        if (
            message.get("role") != role
            or not isinstance(content, str)
            or not content.strip()
        ):
            raise DialogueError("请先填写当前的情境或回答。")
        messages.append({"role": role, "content": content.strip()})
        for exchange in message.get("support", []):
            messages.extend({"role": m["role"], "content": m["content"]} for m in exchange)
    return messages


def stream_followup(
    condition: str,
    history: Sequence[Mapping[str, str]],
    efficacy_level: str | None = None,
    *,
    scenario_number=1,
    demographics=None,
    metadata=None,
    support=None,
) -> Iterator[str]:
    """Yield cumulative text; commit the final question only on normal exhaustion."""
    messages = _make_messages(
        condition,
        history,
        efficacy_level,
        demographics=demographics,
        scenario_number=scenario_number,
        support=support,
    )
    url, model, key = _settings()
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "thinking": {"type": "disabled"},
        "temperature": 0.3,
        "max_tokens": 384,
    }
    if metadata is None:
        metadata = {}
    started = time.monotonic()
    metadata.update(model=model, requested_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), usage=None)
    try:
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as client:
            with client.stream(
                "POST", url, headers={"Authorization": f"Bearer {key}"}, json=payload
            ) as response:
                if response.is_error:
                    raise DialogueError(
                        f"模型服务暂时无法生成追问（HTTP {response.status_code}），请重试或联系研究人员。"
                    )
                yield from _read_stream(response, metadata)
                metadata["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                metadata["duration_ms"] = round((time.monotonic() - started) * 1000)
    except httpx.RequestError as exc:
        failure = DialogueError("暂时无法连接模型服务，请重试。")
        failure.error_type = type(exc).__name__
        raise failure from None
