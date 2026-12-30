"""Inspect actual study request bodies and exercise prompt cases without a study session."""
import argparse
import json
import sys
import time
from contextlib import contextmanager, nullcontext
from html import escape
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import decision
import dialogue
import settings
from storage import CONDITIONS as ARMS
from task_prompt import CONFIG_PATH, PROFILE_PATH, DIALOGUE_VERSION, PROMPT, STAGES, SUPPORT, TASKS

MODES = (*STAGES, *SUPPORT, "summary", "validation")


def load_cases(path):
    """Isolated prompt checks use the first dialogue with fixed prior questions."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if "dialogue" in data:
        turns = data["dialogue"][0]["turns"]
        data["history"] = [text for question, turn in zip(data["preview_questions"], turns, strict=True)
                           for text in (question, turn["answer"])]
        for case in data["cases"]:
            if "from_turn" in case:
                turn = turns[case.get("from_step", case["step"]) - 1]
                case["input"] = turn[case["from_turn"]]
    return data


class Preview(Exception):
    """Stop before network I/O, once httpx has encoded the real request."""


@contextmanager
def capture(calls, live, timeout):
    send, read = httpx.Client.send, dialogue._read_stream

    def trace(client, request, **kwargs):
        body = json.loads(request.content)
        call = {"body": body}
        calls.append(call)
        if not live:
            raise Preview
        start = time.monotonic()
        try:
            response = send(client, request, **kwargs)
        except httpx.HTTPError as exc:
            call["error"] = type(exc).__name__
            raise
        finally:
            call["response_ms"] = round((time.monotonic() - start) * 1000)
        call["status"] = response.status_code
        if not body["stream"] and response.is_success:
            try:
                result = response.json()
                call["raw"] = result["choices"][0]["message"]["content"]
                call["usage"] = result.get("usage")
            except (ValueError, KeyError, TypeError, IndexError):
                pass  # The production classifier handles invalid responses.
        return response

    def trace_stream(response, metadata):
        call = calls[-1]
        start = time.monotonic()
        lines = response.iter_lines

        def bounded_lines():
            # Keep-alive comments can reset HTTP read timeouts without producing text.
            for line in lines():
                if time.monotonic() - start > timeout:
                    raise httpx.ReadTimeout("stream deadline exceeded")
                yield line

        try:
            with patch.object(response, "iter_lines", bounded_lines):
                for text in read(response, metadata):
                    call["raw"] = text
                    yield text
        except httpx.HTTPError as exc:
            call["error"] = type(exc).__name__
            raise
        finally:
            call["stream_ms"] = round((time.monotonic() - start) * 1000)
        call["usage"] = metadata.get("usage")

    model = nullcontext() if live else patch.object(
        settings, "model_settings", return_value=(
            "https://preview.invalid/chat/completions", settings.preview_model(), "preview"))
    with model, patch.object(httpx.Client, "send", trace), patch.object(dialogue, "_read_stream", trace_stream):
        yield


def execute(case, data, arm, scene, result):
    stage = case["stage"]
    step = case.get("step") or ((*STAGES, "summary").index(stage) + 1)
    history = [{"role": ("assistant", "user")[i % 2], "content": text}
               for i, text in enumerate(data["history"])]
    previous = history[:2 * (step - 1)]
    if stage == "validation":
        prior = previous[1::2] if arm == "independent" else history[:2 * step - 1]
        text = case.get("input", history[2 * step - 1]["content"])
        result["input"] = text
        try:
            record = decision.validate_answer(text, prior, [])
            result["route"] = record["decision"]
        except decision.RevisionNeeded as exc:
            result.update(route="revise", shown=str(exc))
        return
    meta = result["metadata"] = {}
    support = stage if stage in SUPPORT else None
    if support:
        previous += [history[2 * step - 2], {"role": "user", "content": case["input"], "kind": stage}]
    stream = dialogue.stream_followup(
        arm, previous, data["efficacy"], demographics=data["demographics"],
        scenario_number=scene, support=support, metadata=meta)
    for chunk in stream:
        result["shown"] = chunk


def evaluate(case, data, arm, scene, result, live):
    stage, calls = case["stage"], result["calls"]
    checks = result["checks"]
    if not calls:
        short = (arm == "independent" and stage == "validation"
                 and len("".join(result["input"].split())) < decision.MIN_ENTRY_LENGTH)
        checks["本地拦截且未调用模型"] = ((short or case.get("expect") == "local")
                                     and result.get("route") == "revise")
        return
    messages = calls[0]["body"]["messages"]
    system = messages[0]["content"]
    if stage == "validation":
        expected = case["expect"]
        validation = PROMPT["validation"]
        checks["当步核对指令"] = system == validation["instruction"] + "\n" + validation["criteria"][STAGES[case["step"]-1]]
        checks["仅传作答材料"] = set(json.loads(messages[1]["content"])) == {
            "此前情境", "本段已通过的回答", "当前阶段已有线索", "本次回答"}
        if live:
            checks["判定为 " + expected] = json.loads(calls[0]["raw"]) == {"decision": expected}
            route = "revise" if arm == "independent" and expected in (*SUPPORT, "continue") else expected
            checks["程序处理为 " + route] = result["route"] == route
            if arm == "independent" and expected in SUPPORT:
                checks["仅显示固定反馈"] = result.get("shown") == decision.REVISE
        return
    if stage == "summary":
        checks["小结按三个阶段保留作答"] = (
            len(messages) == 2 and system == PROMPT["summary"]
            and json.loads(messages[1]["content"]) == dict(zip(TASKS, ([a] for a in data["history"][1::2]))))
    else:
        profile = dialogue.PROFILES[arm].format(**data["demographics"], AVG_SE_level=data["efficacy"])
        key = STAGES[case["step"]-1] if stage in SUPPORT else stage
        checks["分组资料和情境序号"] = (system.split("\n\n" + PROMPT["guidance"])[0] == profile
                                  and PROMPT["scene_number"].format(
                                      scenario_number=scene, scenario_count=dialogue.SCENARIO_COUNT) in system)
        checks["当轮任务和辅助指令"] = PROMPT[key] in system and system.endswith(PROMPT[stage])
        checks["对话历史"] = [m["content"] for m in messages[1:]] == [
            PROMPT["opening_request"], *data["history"][:2 * STAGES.index(key)],
            *([data["history"][2 * STAGES.index(key)], case["input"]] if stage in SUPPORT else [])]
    if not live:
        return
    raw = calls[0].get("raw", "").strip()
    if stage == "summary":
        checks["小结不提问"] = "？" not in raw and "?" not in raw
    else:
        checks["一个问题"] = raw.count("？") + raw.count("?") == 1 and raw.endswith(("？", "?"))
    for group in case["contains"]:
        checks["含 " + " / ".join(group)] = any(word in raw for word in group)
    hits = [word for word in data["forbidden"] + case.get("avoid", []) if word in raw]
    checks["未出现用例外的细节" + (" · 请复核 " + "、".join(hits) if hits else "")] = not hits


def run_case(case, data, arm, scene, live, timeout=120):
    result = {"arm": arm, "case": case, "calls": [], "checks": {}}
    try:
        with capture(result["calls"], live, timeout):
            execute(case, data, arm, scene, result)
    except Preview:
        pass
    except dialogue.DialogueError as exc:
        result.update(status="错误", error=str(exc))
        if result["calls"] and result["calls"][-1].get("error"):
            result["error"] += " " + result["calls"][-1]["error"]
        return result
    evaluate(case, data, arm, scene, result, live)
    ok = all(result["checks"].values())
    result["status"] = ("通过" if live else "预览") if ok else "未通过"
    return result


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def render(report):
    def block(title, text):
        return f"<h4>{escape(title)}</h4><pre>{escape(text)}</pre>"

    live = report["live"]
    rows = report["results"]
    title = "模型实测" if live else "请求预览"
    failures = sum(row["status"] in ("错误", "未通过") for row in rows)
    page = ["""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>OptBias · 提示词测试</title>
<style>
body{max-width:960px;margin:40px auto;padding:0 16px;color:#19334d;background:#f5f8fb;font:16px/1.65 system-ui,sans-serif}
article,details{background:white;border:1px solid #d7e3ec;border-radius:12px;padding:16px;margin:14px 0}
summary{cursor:pointer;color:#175b95;font-weight:600}h4,p{margin:8px 0}h4,small{color:#526a7e}
pre{margin:4px 0 12px;white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f6fa;padding:12px;font:inherit}
.ok{color:#08705e}.bad{color:#b33b24} label{cursor:pointer}body:has(input:checked) article.okrow{display:none}
select{padding:5px;font:inherit;color:inherit;margin:0 12px 8px 0;border:1px solid #b5c8d9;border-radius:6px}
</style><body>""",
            f"<h1>OptBias · {title}</h1><small>{DIALOGUE_VERSION}　·　情境 {report['scene']}　·　"
            f"已运行 {len(rows)} / {report['total']} 项　·　{failures} 项未通过或出错</small>",
            "<p>各项使用独立的模拟前文。请对照目标人工复核语义和语气，关键词检查只作初筛。</p>" if live else
            "<p>仅核对请求内容和本地规则，没有发送网络请求。</p>",
            "<select id=arm aria-label=组别><option value=''>全部组别</option>" +
            "".join(f"<option>{a}</option>" for a in ARMS if any(r["arm"] == a for r in rows)) + "</select>",
            "<select id=step aria-label=环节><option value=''>全部环节</option>" +
            "".join(f"<option>{s}</option>" for s in MODES if any(r["case"]["stage"] == s for r in rows)) + "</select>",
            "<label><input type=checkbox> 仅看未通过和错误</label>"]
    if any(r["arm"] == "independent" for r in rows):
        page.append("<details><summary>独立组 · 固定题干，仅核对作答</summary>" +
                    block("参与者所见", "\n".join(decision.INDEPENDENT_QUESTIONS)) + "</details>")
    for row in rows:
        case = row["case"]
        cls = "bad" if row["status"] in ("错误", "未通过") else "ok"
        page.append(f"<article class='{cls}row' data-arm='{row['arm']}' data-step='{escape(case['stage'])}'>"
                    f"<b class='{cls}'>{row['status']}</b>　"
                    f"{row['arm']} · {escape(case['stage'])} · {escape(case['id'])}<p>{escape(case['goal'])}</p>")
        candidate = row.get("input", case.get("input"))
        if candidate:
            page.append(block("模拟输入", candidate))
        if row.get("calls") and "raw" in row["calls"][0]:
            page.append(block("模型原始返回", row["calls"][0]["raw"]))
        if "shown" in row and case["stage"] == "validation":
            page.append(block("参与者所见", row["shown"]))
        if "error" in row:
            page.append(block("调用错误", row["error"]))
        for label, ok in row["checks"].items():
            page.append(("<span class=ok>✓ " if ok else "<span class=bad>✗ ") + escape(label) + "</span>　")
        for n, call in enumerate(row["calls"], 1):
            body = call["body"]
            name = "生成" if body["stream"] else "作答核对"
            page.append(f"<details><summary>{n} · {name} · {escape(body['model'])} · 查看完整消息与请求参数</summary>")
            for msg in body["messages"]:
                page.append(block(msg["role"], msg["content"]))
            page.append(block("请求体与返回记录", pretty(call)) + "</details>")
        page.append("</article>")
    return "\n".join(page) + """<script>
const arm=document.querySelector('#arm'),step=document.querySelector('#step');
function filterRows(){
  for(const row of document.querySelectorAll('article')){
    row.hidden=(arm.value && arm.value!==row.dataset.arm)||(step.value && step.value!==row.dataset.step);
  }
}
arm.onchange=step.onchange=filterRows;
</script></body></html>"""


def save_report(prefix, report):
    prefix.parent.mkdir(parents=True, exist_ok=True)
    for ext, content in [(".json", pretty(report)), (".html", render(report))]:
        prefix.with_suffix(ext).write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="实际调用模型，默认仅预览")
    parser.add_argument("--condition", choices=("all", *ARMS), default="generic")
    parser.add_argument("--stage", choices=MODES)
    parser.add_argument("--case", help="仅执行指定用例 ID")
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("prompt_cases.json"))
    parser.add_argument("--scene", type=int, choices=range(1, dialogue.SCENARIO_COUNT + 1), default=1)
    parser.add_argument("--efficacy", choices=("高", "低"))
    parser.add_argument("--stream-timeout", type=int, default=120, help="逐行检查流式接收耗时，单位秒")
    parser.add_argument("--out", type=Path, help="输出路径前缀，写入 HTML 和 JSON")
    args = parser.parse_args()
    prefix = args.out or ROOT / "dist" / ("prompt-live" if args.live else "prompt-preview")
    if prefix.with_suffix(".json").resolve() in (CONFIG_PATH.resolve(), PROFILE_PATH.resolve(), args.cases.resolve()):
        parser.error("输出文件与提示词或测试用例重名")
    data = load_cases(args.cases)
    if args.efficacy:
        data["efficacy"] = args.efficacy
    if len(data["history"]) != 6:
        parser.error("history 需要三组交替的问答")
    arms = ARMS if args.condition == "all" else [args.condition]
    selected = [(arm, case) for arm in arms for case in data["cases"]
                if (arm != "independent" or case["stage"] == "validation")
                and (not args.stage or case["stage"] == args.stage)
                and (not args.case or case["id"] == args.case)]
    if not selected:
        parser.error("没有匹配用例。独立组仅执行 validation。")
    rows = []
    report = dict(version=DIALOGUE_VERSION, scene=args.scene, live=args.live, total=len(selected), results=rows)
    for i, (arm, case) in enumerate(selected, 1):
        print(f"[{i}/{len(selected)}]", arm, case["id"], end=" ", flush=True)
        result = run_case(case, data, arm, args.scene, args.live, args.stream_timeout)
        rows.append(result)
        print(result["status"], result.get("error", ""),
              *[k for k, v in result["checks"].items() if not v], flush=True)
        if args.live or i == len(selected):
            save_report(prefix, report)
    for ext in (".html", ".json"):
        print(prefix.with_suffix(ext).resolve())
    return int(any(r["status"] in ("未通过", "错误") for r in rows))


if __name__ == "__main__":
    sys.exit(main())
