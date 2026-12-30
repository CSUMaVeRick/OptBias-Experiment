"""Model transport shared by the interview and participant answer validation."""

import json
import time
from collections.abc import Iterator
from datetime import datetime, timezone

import httpx

import settings


class DialogueError(Exception):
    """An incomplete response is never committed."""


def _settings() -> tuple[str, str, str]:
    try:
        return settings.model_settings()
    except ValueError:
        raise DialogueError("模型服务尚未配置，请联系研究人员。") from None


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


def classify(task, prompt, material, labels, error):
    url, model, key = _settings()
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": prompt},
                     {"role": "user", "content": json.dumps(material, ensure_ascii=False)}],
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"}, "temperature": 0, "max_tokens": 64,
        "stream": False,
    }
    started = time.monotonic()
    requested = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    try:
        response = httpx.post(url, headers={"Authorization": f"Bearer {key}"}, json=payload,
                              timeout=httpx.Timeout(25, connect=8))
        response.raise_for_status()
        result = response.json()
        choice = result["choices"][0]
        label = json.loads(choice["message"]["content"])
        if (choice["finish_reason"] != "stop" or not isinstance(label, dict)
                or set(label) != {"decision"} or label["decision"] not in labels):
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError, AttributeError) as exc:
        failure = DialogueError(error)
        failure.error_type = type(exc).__name__
        raise failure from None
    return {
        "task": task, "decision": label["decision"], "requested_at": requested,
        "completed_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "duration_ms": round((time.monotonic() - started) * 1000),
        "model": result.get("model", model), "id": result.get("id"), "usage": result.get("usage"),
    }
