"""Run a headless Chrome acceptance check for all active experiment conditions.

Run this file with a Python that has Playwright installed. The test servers
use the project's virtual environment and a temporary directory for all data.
Use --entries-only to check entry points without calling the model.
Example (Windows): python tools/check_flow.py
"""

import argparse
import csv
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from measures import CONTROLS, POST_COMMON, POST_GUIDED, PRETEST
from decision import INDEPENDENT_QUESTIONS, REVISE
from dialogue import DIALOGUE_VERSION, OPENING_REQUEST, SCENARIO_COUNT
from storage import CONDITIONS
from tools.view_data import export_csv, session_events


@contextmanager
def server(group, temp, python):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}))
    log = temp / f"{group}.log"
    if group in ("demo", "study"):
        args = [str(python), str(ROOT / "app.py")]
        if group == "demo":
            args.append("--demo")
    else:
        args = [str(python), str(ROOT / "test_condition.py"), group]
    args.extend(["--port", str(port), "--data-dir", str(temp)])
    env = {**os.environ, "GRADIO_ANALYTICS_ENABLED": "False", "PYTHONUTF8": "1"}
    with log.open("wb") as output:
        process = subprocess.Popen(args, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with opener.open(f"{url}/config", timeout=2) as response:
                        if json.load(response).get("components"):
                            break
                except (OSError, URLError, ValueError):
                    time.sleep(0.25)
            else:
                raise RuntimeError(log.read_text(encoding="utf-8", errors="replace")[-1500:])
            yield url
        finally:
            if os.name == "nt" and process.poll() is None:
                # A Windows virtualenv's python.exe may have a child interpreter.
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW, check=False)
            elif process.poll() is None:
                process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def fill_item(page, item, value):
    field = page.locator(f"#q-{item.key}")
    expect(field).to_be_visible()
    if item.choices:
        caption = next(caption for caption, code in item.choices if code == value)
        if field.locator("select").is_visible():
            field.locator("select").select_option(label=caption)
        elif field.get_attribute("data-item"):
            field.locator(f'input[value="{value}"]').check()
        elif field.locator("input[type=radio]").count():
            field.get_by_text(caption, exact=True).click()
        else:
            field.locator("input").click()
            page.get_by_role("option", name=caption, exact=True).click()
    else:
        field.get_by_role("textbox").fill(str(value))


def surveys(page, sections):
    for section in sections:
        first = page.locator(f"#q-{section.items[0].key}")
        expect(first).to_be_visible()
        expect(page.locator(".sheet input[type=radio]:checked")).to_have_count(0)
        expect(page.locator(".pagehead")).not_to_contain_text(section.title)
        assert_sheet(page)
        matrix = first.get_attribute("data-item") is not None
        heading = first.locator("th" if matrix else '[data-testid="block-info"]')
        option = page.locator(".rating-matrix thead th").last if matrix else first.locator('label:has(input[type=radio]) span').first
        if matrix and first.locator("select").is_visible():
            option = first.locator("select")
            expect(option).to_have_value("")
        heading_size = heading.evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
        option_size = option.evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
        assert heading_size > option_size, (heading_size, option_size)
        if section == PRETEST[1]:
            page.locator("#continue").click()
            expect(page.get_by_text(f"请完成「{section.items[0].label}」", exact=False).first).to_be_visible()
            expect(first).to_be_visible()
        for index, item in enumerate(section.items):
            assert [code for _, code in item.choices] == list(range(1, 8))
            fill_item(page, item, 7 - index % 7)
            if matrix and not first.locator("select").is_visible() and index == 0:
                checked = first.locator("input:checked")
                assert checked.evaluate("""el => getComputedStyle(el).backgroundColor === 'rgb(23, 103, 181)'
                    && getComputedStyle(el).backgroundImage === 'none'
                    && getComputedStyle(el, '::after').content === 'none'""")
        page.locator("#continue").click()


def assert_sheet(page):
    progress = int(page.get_by_role("progressbar", name="总进度").get_attribute("value"))
    assert page.last_percent <= progress <= 100
    page.last_percent = progress
    expect(page.locator(".sheet a[href]")).to_have_count(0)
    expect(page.locator(".sheet")).not_to_contain_text("前测")
    expect(page.locator(".sheet")).not_to_contain_text("后测")
    box = page.locator(".sheet").bounding_box()
    assert box and abs(box["width"] - page.survey_box["width"]) <= 1, box
    assert abs(box["x"] - page.survey_box["x"]) <= 1, box
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), box


def risk_order(page):
    return page.locator("#q-self:visible, #q-other:visible").evaluate_all(
        "(fields) => fields.map(field => field.id.slice(2))"
    )


def read_sessions(db_path):
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM sessions ORDER BY created_at")]


def reject(browser, url, db_path):
    with browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True) as context:
        page = context.new_page()
        page.goto(url)
        expect(page.get_by_role("heading", name="知情同意书")).to_be_visible()
        page.locator("#decline").click()
        expect(page.get_by_role("heading", name="已退出研究")).to_be_visible()
        expect(page.locator("#q-threat_awareness_1")).to_be_hidden()
        rows = read_sessions(db_path)
        assert len(rows) == 1 and rows[0]["stage"] == "declined"
        assert json.loads(rows[0]["data"])["consent"]["agreed"] is False
        page.reload()
        expect(page.get_by_role("heading", name="已退出研究")).to_be_visible()
        latest = read_sessions(db_path)
        assert len(latest) == 1 and latest[0]["revision"] == rows[0]["revision"]
        expect(page.locator("#completion-code")).to_have_count(0)


def watch_chat(page):
    # Retain rendered text samples even when a stream chunk arrives between
    # Playwright polls. A single final render cannot satisfy the prefix check.
    page.evaluate("""() => {
        window.chatSamples = [];
        window.waitingBubble = null;
        window.streamedInWaitingBubble = false;
        window.chatWatcher?.disconnect();
        window.chatWatcher = new MutationObserver(() => {
            const live = document.querySelector('#reply-turn');
            const fragment = live?.querySelector('p')?.textContent;
            if (fragment === '思考中…' && !document.querySelector('#scenario-input textarea')?.value)
                window.waitingBubble = live;
            else if (fragment && live === window.waitingBubble) window.streamedInWaitingBubble = true;
            if (fragment && live?.checkVisibility() && fragment !== window.chatSamples.at(-1))
                window.chatSamples.push(fragment);
        });
        window.chatWatcher.observe(document.body, {
            subtree: true, childList: true, characterData: true, attributes: true
        });
    }""")


def assert_stream(page, question):
    samples = page.evaluate("() => { window.chatWatcher.disconnect(); return window.chatSamples; }")
    assert any(0 < len(part) < len(question) and question.startswith(part) for part in samples), samples
    expect(page.locator("#chat-history .interviewer p").last).to_have_text(question)


CASES = json.loads(Path(__file__).with_name("prompt_cases.json").read_text(encoding="utf-8-sig"))["dialogue"]
DIALOGUE = CASES[:SCENARIO_COUNT]
ANSWERS = [[turn["answer"] for turn in scene["turns"]] for scene in DIALOGUE]
INVALID = [
    "我有点想不出来？什么叫什么样的情况？你可以说说吗",
    "我还是没明白你这道题想问什么，可以帮我写个答案吗？",
    "今天下午的天气真不错，我很喜欢公园里那几棵开花的树。",
]


def check_revision(page, db_path, field, submit, draft):
    before = read_sessions(db_path)[-1]
    field.fill(draft)
    submit.click()
    if page.locator("#writing-area").count():
        expect(page.locator("#answer-feedback [role=status]")).to_be_visible()
    expect(page.locator("#answer-feedback [role=alert]")).to_be_visible(timeout=35000)
    expect(field).to_have_value(draft)
    expect(field).to_be_enabled()
    expect(page.locator("#finish-scenario")).to_have_count(0)
    assert read_sessions(db_path)[-1]["revision"] == before["revision"]


def check_help(page, db_path, field, submit, turn, probe):
    draft, kind = probe["ask"], probe["expect"]
    print(f"被试 · {draft}", flush=True)
    support = page.locator("#chat-history .interviewer.support")
    count = support.count()
    before = json.loads(read_sessions(db_path)[-1]["data"])["current_dialogue"]
    field.fill(draft)
    expect(submit).to_be_enabled()
    (page.locator("#ask-help") if kind == "clarify" else submit).click()
    expect(support).to_have_count(count + 1, timeout=60000)
    expect(field).to_have_value("")
    expect(page.locator("#conversation-progress [aria-current]")).to_have_count(1)
    expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(turn)
    expect(page.locator("#finish-scenario")).to_have_count(0)
    turns = json.loads(read_sessions(db_path)[-1]["data"])["current_dialogue"]
    assert len(turns) == len(before)
    request, reply = turns[-1]["support"][-1]
    print(f"助手 · {reply['content']}", flush=True)
    assert request["validation"]["decision"] == kind
    assert request["step"] == reply["step"] == turn + 1
    assert reply["content"].rstrip().endswith(("？", "?"))
    assert reply["metadata"]["usage"]["total_tokens"] > 0
    if not turn:
        page.reload()
        expect(support).to_have_count(count + 1)
    expect(support.last).to_be_in_viewport()


def check_tour_and_send(page, db_path, field, mobile):
    revision = read_sessions(db_path)[-1]["revision"]
    tour = page.locator("#chat-tour")
    forward = page.locator("#tour-next")
    expect(tour).to_be_visible()
    for step in range(4):
        expect(forward).to_be_in_viewport(ratio=1)
        if step == 1:
            page.locator("#tour-back").click()
            forward.click()
        forward.click()
    expect(tour).to_be_hidden()
    send = page.locator("#send")
    ask = page.locator("#ask-help")
    expect(page.locator("#entry-hint")).to_have_count(0)
    expect(send).to_be_disabled()
    blank = "　 \n"
    field.fill(blank)
    expect(page.locator("#entry-count")).to_have_text("已写 0 字")
    expect(send).to_be_disabled()
    expect(ask).to_be_disabled()
    send.evaluate("button => button.click()")
    if not mobile:
        field.press("Enter")
    expect(field).to_have_value(blank)
    expect(page.locator("#answer-feedback [role=alert]")).to_have_count(0)
    field.fill("急")
    expect(page.locator("#entry-count")).to_have_text("已写 1 字")
    expect(send).to_be_enabled()
    expect(ask).to_be_enabled()
    page.locator("#tour-replay").click()
    expect(tour).to_be_visible()
    if mobile:
        page.locator("#tour-skip").click()
    else:
        page.keyboard.press("Escape")
    # Wait for the dialog's close handler to restore focus before editing again.
    expect(tour).to_have_count(0)
    expect(field).to_have_value("急")
    expect(send).to_be_enabled()
    field.fill("")
    expect(field).to_have_value("")
    expect(page.locator("#entry-count")).to_have_text("已写 0 字")
    expect(send).to_be_disabled()
    expect(ask).to_be_disabled()
    expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(0)
    expect(page.locator("#chat-history .participant")).to_have_count(0)
    assert read_sessions(db_path)[-1]["revision"] == revision


def check_answer(page, db_path, field, submit, number, step, text, decision, *, keyboard=False):
    print(f"被试 · {text}", flush=True)
    replies = page.locator("#chat-history .interviewer:not(.support)")
    count = replies.count()
    field.fill(text)
    expect(submit).to_be_enabled()
    watch_chat(page)
    expect(page.locator("#finish-scenario")).to_have_count(0)
    expect(submit).to_be_in_viewport()
    if keyboard:
        field.press("Shift+Enter")
        expect(field).to_have_value(text + "\n")
        field.press("Enter")
    else:
        submit.click()
    expect(replies).to_have_count(count + 1, timeout=70000)
    row = read_sessions(db_path)[-1]
    turns = json.loads(row["data"])["current_dialogue"]
    answer, reply = turns[-2:]
    print(f"助手 · {reply['content']}", flush=True)
    assert answer["content"] == text and answer["step"] == step
    assert answer["validation"]["decision"] == decision, answer["validation"]
    completed = step if decision == "accept" else step - 1
    assert reply["role"] == "assistant" and reply["step"] == min(completed + 1, 3)
    assert page.evaluate("window.streamedInWaitingBubble")
    assert_stream(page, reply["content"])
    expect(replies.last).to_be_in_viewport()
    assert page.locator("#dialogue").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    progress = page.locator('#conversation-progress [data-status="已完成"]')
    expect(progress).to_have_count(completed)
    finished = completed == 3
    assert (reply.get("kind") == "summary") == finished
    if decision == "continue" or (finished and number == 0):
        page.reload()
        expect(replies).to_have_count(count + 1)
        expect(replies.last.locator("p")).to_have_text(reply["content"])
        expect(progress).to_have_count(completed)
        assert read_sessions(db_path)[-1]["revision"] == row["revision"]
    expect(page.locator(".pagehead")).to_have_attribute("data-page", f"task/{number}")
    expect(page.locator("#finish-scenario")).to_have_count(int(finished))
    if finished:
        expect(page.locator("#scenario-input")).to_have_count(0)
    else:
        expect(field).to_have_value("")
        expect(field).to_be_enabled()
        expect(submit).to_be_disabled()
        expect(page.locator("#chat-tour")).to_be_hidden()


def assert_writing_state(page, number, accepted):
    completed = len(accepted)
    expect(page.locator(".pagehead")).to_have_attribute("data-page", f"task/{number}")
    expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(completed)
    expect(page.locator("#writing-area textarea:enabled")).to_have_count(int(completed < 3))
    for index, question in enumerate(INDEPENDENT_QUESTIONS):
        step = page.locator(f"#writing-step-{index + 1}")
        expect(step).to_contain_text(question)
        field = step.locator("textarea")
        if index == completed:
            expect(step.locator("#scenario-input textarea")).to_be_enabled()
            expect(step.locator("#continue")).to_be_disabled()
            expect(step.locator("#entry-count")).to_have_text("已写 0 字")
            expect(step.locator(".entry-help")).to_have_attribute("data-min", "10")
        else:
            expect(field).to_be_disabled()
        expect(field).to_have_value(accepted[index] if index < completed else "")
    expect(page.locator("#finish-scenario")).to_have_count(int(completed == 3))
    expect(page.locator("#chat-tour, #tour-replay, #ask-help, #dialogue").filter(visible=True)).to_have_count(0)


def finish_scenario(page, number):
    last = number + 1 == SCENARIO_COUNT
    button = page.locator("#finish-scenario")
    expect(button).to_contain_text("继续" if last else "进入下一情境")
    button.click()
    next_page = "risk" if last else f"task/{number + 1}"
    expect(page.locator(".pagehead")).to_have_attribute("data-page", next_page)


def check_writing(page, db_path, number):
    answers = ANSWERS[number]
    tasks = ["scenario", "reason", "action"]
    field = page.locator("#scenario-input textarea")
    submit = page.locator("#continue")
    assert_writing_state(page, number, ())
    assert not json.loads(read_sessions(db_path)[-1]["data"]).get("current_dialogue")
    for index, answer in enumerate(answers):
        print(f"Checking independent scenario {number + 1}, field {index + 1}", flush=True)
        field.fill(answer[:9] + " \n")
        expect(page.locator("#entry-count")).to_have_text("已写 9 字")
        expect(submit).to_be_disabled()
        field.fill(answer[:10])
        expect(page.locator("#entry-count")).to_have_text("已写 10 字")
        expect(submit).to_be_enabled()
        if number == 0:
            check_revision(page, db_path, field, submit, INVALID[index])
            expect(page.locator("#answer-feedback [role=alert]")).to_have_text(REVISE)
            expect(page.locator(f"#writing-step-{index + 1} textarea")).to_have_value(INVALID[index])
            probe = DIALOGUE[number]["turns"][index]
            if "revise" in probe:
                check_revision(page, db_path, field, submit, probe["revise"])
                expect(page.locator("#answer-feedback [role=alert]")).to_have_text(REVISE)
            expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(index)
        field.fill(answer)
        submit.click()
        expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(index + 1, timeout=35000)
        accepted = answers[:index + 1]
        assert_writing_state(page, number, accepted)
        row = read_sessions(db_path)[-1]
        data = json.loads(row["data"])
        assert len(data.get("scenarios", [])) == number
        turns = data["current_dialogue"]
        assert [turn["role"] for turn in turns] == ["user"] * len(accepted)
        assert [turn["content"] for turn in turns] == list(accepted)
        assert [turn["validation"]["task"] for turn in turns] == tasks[:index + 1]
        if number == 0:
            page.reload()
            assert_writing_state(page, number, accepted)
            assert read_sessions(db_path)[-1]["revision"] == row["revision"]
    finish_scenario(page, number)
    data = json.loads(read_sessions(db_path)[-1]["data"])
    assert data["current_dialogue"] == []
    assert len(data["scenarios"]) == number + 1 and data["scenarios"][number] == turns


def check_independent_export(record, path):
    assert export_csv([record], path) == 1
    with path.open(encoding="utf-8-sig", newline="") as source:
        row, = csv.DictReader(source)
    assert row["scenarios_completed"] == str(SCENARIO_COUNT) and not row["opening_request"]
    assert f"scenario_{SCENARIO_COUNT + 1}_user_1" not in row
    scenes = json.loads(record["data"])["scenarios"]
    for number, answers in enumerate(ANSWERS, 1):
        for index, answer in enumerate(answers, 1):
            prefix = f"scenario_{number}_user_{index}"
            assert row[prefix] == answer
            assert row[prefix + "_at"] == scenes[number - 1][index - 1]["timestamp"]
            assert not row[f"scenario_{number}_assistant_{index}"]
        assert not row[f"scenario_{number}_summary"]


def check_transcripts(db_path, record, scenarios):
    guided = record["condition"] != "independent"
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        events = session_events(db, record["id"])
    boundaries = [(e["scenario"], e["step"], e["event_type"]) for e in events
                  if e["event_type"] in ("step_started", "step_completed")]
    assert boundaries == [(number, step, kind) for number in range(1, SCENARIO_COUNT + 1) for step in (1, 2, 3)
                          for kind in ("step_started", "step_completed")], boundaries
    outcomes = {e["attempt_id"]: (e["scenario"], e["step"], e["payload"]["outcome"])
                for e in events if e["event_type"] == "answer_validated"}
    for number, (spec, transcript) in enumerate(zip(DIALOGUE, scenarios, strict=True), 1):
        expected = []
        for step, probe in enumerate(spec["turns"], 1):
            if guided:
                expected.extend((step, "continue", text) for text in probe.get("partial", []))
            expected.append((step, "accept", probe["answer"]))
        roles = ["assistant", "user"] * len(expected) + ["assistant"] if guided else ["user"] * len(expected)
        assert [m["role"] for m in transcript] == roles
        answers = [m for m in transcript if m["role"] == "user"]
        assert [(m["step"], m["validation"]["decision"], m["content"]) for m in answers] == expected
        for answer in answers:
            assert outcomes[answer["attempt_id"]] == (number, answer["step"], answer["validation"]["decision"])
            assert answer["validation"]["usage"]["total_tokens"] > 0
        if guided:
            assert transcript[-1]["kind"] == "summary"
            assert all(m["metadata"]["usage"]["total_tokens"] > 0 for m in transcript[::2])


def check(browser, group, url, db_path):
    assert len(DIALOGUE) == SCENARIO_COUNT, "请在 prompt_cases.json 中补充情境测试用例。"
    count_before = len(read_sessions(db_path))
    width = 390 if group == "personalized_combined" else 1280
    with browser.new_context(viewport={"width": width, "height": 900}) as context:
        page = context.new_page()
        page.set_default_timeout(15000)
        page.goto(url)
        expect(page.locator("#decline")).to_be_visible()
        page.survey_box = page.locator(".sheet").bounding_box()
        page.last_percent = 0
        expect(page.get_by_role("progressbar")).to_have_attribute("value", "0")
        page.locator("#continue").click()
        surveys(page, PRETEST)
        expect(page.get_by_role("heading", name="请填写以下基本信息。")).to_be_visible()
        assert_sheet(page)
        control_values = (26, "woman", "bachelor", "city", 3000)
        for item, value in zip(CONTROLS[0].items, control_values):
            fill_item(page, item, value)
        page.locator("#continue").click()

        for number, scene in enumerate(DIALOGUE):
            expect(page.locator(".pagehead")).to_have_attribute("data-page", f"task/{number}")
            title = "构思受骗情境" if SCENARIO_COUNT == 1 else f"情境 {number + 1} / {SCENARIO_COUNT}"
            expect(page.locator(".pagehead h1")).to_have_text(title)
            field = page.locator("#scenario-input textarea")
            if group != "independent":
                expect(page.locator('#conversation-progress [data-status="已完成"]')).to_have_count(0)
                expect(page.locator("#chat-history .interviewer")).to_have_count(1, timeout=70000)
                expect(page.locator("#finish-scenario")).to_have_count(0)
                row = read_sessions(db_path)[-1]
                assert json.loads(row["data"])["opening_request"] == OPENING_REQUEST
                print(f"情境 {number + 1} · {scene['name']}　{scene['check']}", flush=True)
                print("助手 ·", json.loads(row["data"])["current_dialogue"][0]["content"], flush=True)
                if number == 0:
                    check_tour_and_send(page, db_path, field, width <= 760)
                    assert page.locator("#chat-history .interviewer p").inner_text().rstrip().endswith(("？", "?"))
                    page.reload()
                    expect(page.locator("#chat-history .interviewer")).to_have_count(1, timeout=70000)
                    assert read_sessions(db_path)[-1]["revision"] == row["revision"]
                expect(page.locator("#send")).to_be_disabled()
            expect(page.locator("#chat-tour")).to_be_hidden()
            assert_sheet(page)
            expect(page.locator(".scenario-guide")).to_have_js_property("open", True)
            expect(page.locator("#entry-count")).to_have_text("已写 0 字")
            expect(page.locator(".entry-help")).to_have_attribute("data-min", "10" if group == "independent" else "1")
            if group == "independent":
                check_writing(page, db_path, number)
            else:
                submit = page.locator("#send")
                for turn, probe in enumerate(scene["turns"]):
                    if "ask" in probe:
                        check_help(page, db_path, field, submit, turn, probe)
                    if "revise" in probe:
                        print("被试 ·", probe["revise"], flush=True)
                        check_revision(page, db_path, field, submit, probe["revise"])
                        expect(page.locator("#answer-feedback [role=alert]")).to_have_text(REVISE)
                        print(f"系统 · {REVISE}", flush=True)
                    for partial in probe.get("partial", []):
                        check_answer(page, db_path, field, submit, number, turn + 1, partial, "continue")
                    check_answer(page, db_path, field, submit, number, turn + 1, probe["answer"], "accept",
                                 keyboard=turn == 0 and number == 0 and width > 760)
                finish_scenario(page, number)

        expect(page.locator("#q-self")).to_be_visible()
        assert_sheet(page)
        original_order = risk_order(page)
        assert sorted(original_order) == ["other", "self"]
        row = read_sessions(db_path)[-1]
        assert row["condition"] == group
        assert original_order == (["self", "other"] if row["self_first"] else ["other", "self"])
        page.reload()
        expect(page.locator("#q-self")).to_be_visible()
        assert risk_order(page) == original_order
        assert read_sessions(db_path)[-1]["id"] == row["id"]
        expect(page.locator(".risk-rating output").first).to_have_text("未选择")
        page.locator("#continue").click()
        expect(page.get_by_text("请完成「", exact=False).first).to_be_visible()
        page.locator("#q-self").get_by_role("slider").press("Home")
        page.locator("#q-other").get_by_role("slider").press("End")
        expect(page.locator("#q-self output")).to_have_text("0")
        expect(page.locator("#q-other output")).to_have_text("100")
        page.locator("#continue").click()
        surveys(page, POST_COMMON)
        if group != "independent":
            surveys(page, POST_GUIDED)
        expect(page.get_by_role("heading", name="作答已完成")).to_be_visible()
        expect(page.get_by_role("progressbar")).to_have_attribute("value", "100")
        assert_sheet(page)
        page.reload()
        expect(page.get_by_role("heading", name="作答已完成")).to_be_visible()
        rows = read_sessions(db_path)
        assert len(rows) == count_before + 1 and rows[-1]["id"] == row["id"]
        data = json.loads(rows[-1]["data"])
        assert data["instrument_version"] == "likert7-v3"
        assert data["dialogue_version"] == ("independent-" if group == "independent" else "") + DIALOGUE_VERSION
        expect(page.locator("#completion-code textarea")).to_have_value(data["completion_code"])
        page.evaluate("""() => Object.defineProperty(navigator.clipboard, 'writeText',
            {value: async text => { window.copiedCode = text; }})""")
        page.locator("#completion-code button").click()
        assert page.evaluate("window.copiedCode") == data["completion_code"]
        visits = {v["page"] for v in data["page_visits"].values()}
        assert {"consent", "pre/0", "pre/6", "risk", "post/0", "complete"} <= visits, visits
        assert {v for v in visits if v.startswith("task/")} == {f"task/{i}" for i in range(SCENARIO_COUNT)}
        assert all(message["timestamp"] for scenario in data["scenarios"] for message in scenario)
        check_transcripts(db_path, rows[-1], data["scenarios"])
        assert data["scores"]["heuristic_processing"] == 3.5
        assert data["scores"]["anti_fraud_self_efficacy"] == 4.375
        assert data["scores"]["anti_fraud_self_efficacy_level"] == "高"
        for section in PRETEST:
            for index, item in enumerate(section.items):
                assert data["answers"][item.key] == 7 - index % 7
        assert rows[-1]["stage"] == "complete" and data["consent"]["agreed"] is True
        if group == "independent":
            check_independent_export(rows[-1], db_path.with_name("independent.csv"))
        assert data["scores"]["fraud_risk_optimism_bias"] == 100
        for item in POST_GUIDED[0].items + POST_GUIDED[1].items:
            assert (item.key in data["answers"]) == (group != "independent")
        print(f"PASS {group}: {SCENARIO_COUNT} scenario(s), risk order {original_order}, completion code, timing and dialogue.", flush=True)


def check_entries(browser, temp, python):
    """Check all demo links and study isolation without making model calls."""
    test_db = temp / "test.sqlite3"
    study_db = temp / "study.sqlite3"
    with server("demo", temp, python) as url, browser.new_context() as context:
        page = context.new_page()
        for index, group in enumerate(CONDITIONS, 1):
            page.goto(f"{url}/?condition={group}")
            expect(page.locator("#decline")).to_be_visible(timeout=15000)
            rows = read_sessions(test_db)
            assert len(rows) == index and rows[-1]["condition"] == group
        page.goto(url)
        expect(page.locator("#decline")).to_be_visible()
        demo_rows = read_sessions(test_db)
        assert len(demo_rows) == len(CONDITIONS) + 1 and demo_rows[-1]["condition"] in CONDITIONS
        page.goto(f"{url}/?condition={CONDITIONS[0]}")
        expect(page.locator("#decline")).to_be_visible()
        page.reload()
        expect(page.locator("#decline")).to_be_visible()
        for group in ("personalized_demo", "personalized"):
            page.goto(f"{url}/?condition={group}")
            expect(page.get_by_text("无效的演示组别")).to_be_visible(timeout=15000)
            expect(page.locator("#decline")).to_have_count(0)
        assert len(read_sessions(test_db)) == len(demo_rows)
        assert not study_db.exists()
    with server("study", temp, python) as url, browser.new_context() as context:
        page = context.new_page()
        page.goto(f"{url}/?condition=personalized")
        expect(page.locator("#decline")).to_be_visible(timeout=15000)
        initial, = read_sessions(study_db)
        assert initial["condition"] in CONDITIONS
        other = next(group for group in CONDITIONS if group != initial["condition"])
        page.goto(f"{url}/?condition={other}")
        expect(page.locator("#decline")).to_be_visible()
        resumed, = read_sessions(study_db)
        assert resumed["id"] == initial["id"] and resumed["condition"] == initial["condition"]
        assert len(read_sessions(test_db)) == len(demo_rows)
    print(f"PASS: {len(CONDITIONS)} active demo links, disabled links, random entry, recovery and separate study database.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    venv_python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    parser.add_argument("--server-python", type=Path, default=venv_python)
    parser.add_argument("--browser", choices=("chrome", "msedge", "chromium"), default="chrome")
    parser.add_argument("--condition", choices=CONDITIONS)
    parser.add_argument("--entries-only", action="store_true", help="Check demo and study entry points only")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="optbias-check-") as directory, sync_playwright() as playwright:
        temp = Path(directory)
        channel = None if args.browser == "chromium" else args.browser
        browser = playwright.chromium.launch(channel=channel)
        try:
            if args.entries_only:
                check_entries(browser, temp, args.server_python)
                return
            for group in ([args.condition] if args.condition else CONDITIONS):
                with server(group, temp, args.server_python) as url:
                    db = temp / "test.sqlite3"
                    if group == "independent":
                        reject(browser, url, db)
                    check(browser, group, url, db)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
