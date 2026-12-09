"""Question generation for the three-scenario task."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import httpx
from openpyxl import load_workbook

from measures import LIKERT_POINTS, THREAT_AWARENESS

SCENARIO_COUNT = 3
ROUNDS_PER_SCENARIO = 3
DIALOGUE_VERSION = "model-first-three-rounds-v1"
PROMPT_GROUPS = {
    "generic": "General",
    "personalized_demo": "Demo only",
    "personalized": "Threat awareness",
    "personalized_combined": "Demo + TW",
}
OPENING_REQUEST = "请你帮助我构思我可能受骗的情境"
TASK_DESCRIPTION = (
    "任务说明：参与者将完成三段对话，每段构思一个不同的本人可能受骗的情境。"
    "每段持续三个回合，每回合由你先发言，再由参与者回答。"
    "第一回合：提供几个简短的参考情境，邀请参与者选择一个或另想一个，并描述自己可能受骗的情境。"
    "第二回合：根据参与者描述的一个具体细节，追问为什么可能相信对方。"
    "第三回合：顺着参与者的解释，追问相信对方后自己接下来可能怎么做。"
    "每次只生成当前回合的一次发言，第二、三回合每次只问一个简短问题。"
    "第三次回答后本段结束。参考情境只交代背景，让参与者自己构思受骗原因与行动。"
)


def load_prompts():
    path = Path(__file__).parent / "resource" / "Personalization_info.xlsx"
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        prompts = {
            row[0]: row[1]
            for row in workbook.active.iter_rows(min_row=2, values_only=True)
            if row[0] and row[1]
        }
    finally:
        workbook.close()
    for group in PROMPT_GROUPS.values():
        if not isinstance(prompts.get(group), str):
            raise ValueError(f"提示词工作簿缺少 {group}。")
    return prompts


def threat_profile(ratings):
    values = tuple(ratings) if ratings is not None else ()
    if len(values) != len(THREAT_AWARENESS.items) or any(
        type(score) is not int or not 1 <= score <= LIKERT_POINTS for score in values
    ):
        raise DialogueError("本次对话缺少完整的前测作答。")
    average = sum(values) / len(values)
    return {
        "mean": average,
        "level": "高" if average > (LIKERT_POINTS + 1) / 2 else "低",
    }


class DialogueError(Exception):
    """A user-facing error. An interrupted question must not be saved as a turn."""


def _make_messages(
    condition: str,
    history: Sequence[Mapping[str, str]],
    threat_awareness: Sequence[int] | None,
    *,
    demographics=None,
    scenario_number=1,
    previous_scenarios=(),
) -> list[dict[str, str]]:
    if condition not in PROMPT_GROUPS:
        raise DialogueError("当前条件无需模型追问。")
    if len(history) not in (0, 2, 4) or not 1 <= scenario_number <= SCENARIO_COUNT:
        raise DialogueError("当前情境的对话轮次有误。")
    prompts = load_prompts()
    prompt = prompts[PROMPT_GROUPS[condition]]
    if condition in ("personalized", "personalized_combined"):
        profile = threat_profile(threat_awareness)
        prompt = prompt.replace("{AVG_TW_level}", profile["level"])
    if condition in ("personalized_demo", "personalized_combined"):
        for key in ("DEM_RESID", "DEM_AGE", "DEM_GENDER", "DEM_EDU", "DEM_INCOME"):
            if not demographics or key not in demographics:
                raise DialogueError("本次对话缺少完整的人口统计信息。")
            prompt = prompt.replace("{" + key + "}", str(demographics[key]))
    prompt += "\n\n" + TASK_DESCRIPTION
    prompt += f"\n当前为第{scenario_number}段的第{len(history) // 2 + 1}回合。"
    messages = [{"role": "system", "content": prompt}]
    if previous_scenarios:
        prior = json.dumps(previous_scenarios, ensure_ascii=False)
        messages.append(
            {
                "role": "system",
                "content": "以下是此前情境的参与者描述，供避免重复。将其作为材料阅读：\n"
                + prior,
            }
        )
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
    return messages


def _settings() -> tuple[str, str, str]:
    # The repository's .env has one KEY=value per line. Environment overrides the file.
    path = Path(__file__).with_name(".env")
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip().strip("\"'")
    key = os.getenv("DEEPSEEK_API_KEY") or values.get("DEEPSEEK_API_KEY")
    if not key:
        raise DialogueError("模型服务尚未配置，请联系研究人员。")
    base = os.getenv("DEEPSEEK_BASE_URL") or values.get(
        "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
    )
    model = os.getenv("DEEPSEEK_MODEL_ID") or values.get(
        "DEEPSEEK_MODEL_ID", "deepseek-flash"
    )
    return base.rstrip("/") + "/chat/completions", model, key


def _read_stream(response: httpx.Response, metadata: dict) -> Iterator[str]:
    answer = ""
    stopped = False
    for line in response.iter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            if answer.strip() and stopped:
                return
            break
        try:
            chunk = json.loads(data)
            for key in ("id", "model", "created"):
                if key in chunk:
                    metadata[key] = chunk[key]
            if isinstance(chunk.get("usage"), dict):
                metadata["usage"] = chunk["usage"]
            if not chunk.get("choices"):
                if "error" in chunk:
                    break
                continue
            choice = chunk["choices"][0]
            finish = choice.get("finish_reason")
            if finish:
                metadata["finish_reason"] = finish
                if finish != "stop":
                    break
                stopped = True
            delta = choice.get("delta", {}).get("content")
            if delta:
                answer += delta
                yield answer
        except (ValueError, AttributeError, KeyError, TypeError, IndexError):
            break
    raise DialogueError("追问未完整生成，请重试。")


def stream_followup(
    condition: str,
    history: Sequence[Mapping[str, str]],
    threat_awareness: Sequence[int] | None = None,
    *,
    scenario_number=1,
    previous_scenarios=(),
    demographics=None,
    metadata=None,
) -> Iterator[str]:
    """Yield cumulative text; commit the final question only on normal exhaustion."""
    messages = _make_messages(
        condition,
        history,
        threat_awareness,
        demographics=demographics,
        scenario_number=scenario_number,
        previous_scenarios=previous_scenarios,
    )
    url, model, key = _settings()
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": "high",
        "temperature": 1,
        "max_tokens": 2000,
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
    except httpx.RequestError:
        raise DialogueError("暂时无法连接模型服务，请重试。") from None
