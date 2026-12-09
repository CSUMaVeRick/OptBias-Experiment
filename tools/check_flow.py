"""Run a headless Chrome acceptance check for all five experiment conditions.

Run this file with a Python that has Playwright installed. The test servers
use the project's virtual environment and a temporary directory for all data.
Guided conditions call the configured DeepSeek API.
Example (Windows): python tools/check_flow.py
"""

import argparse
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
from storage import CONDITIONS


@contextmanager
def server(group, temp, python):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}))
    log = temp / f"{group}.log"
    args = [str(python), str(ROOT / "test_condition.py"), group,
            "--port", str(port), "--data-dir", str(temp)]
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
        window.chatWatcher?.disconnect();
        window.chatWatcher = new MutationObserver(() => {
            const chat = document.querySelector('#dialogue');
            const text = chat?.checkVisibility() ? chat.innerText : '';
            if (text && text !== window.chatSamples.at(-1)) window.chatSamples.push(text);
        });
        window.chatWatcher.observe(document.body, {
            subtree: true, childList: true, characterData: true, attributes: true
        });
    }""")


def assert_stream(page, question):
    samples = page.evaluate("() => { window.chatWatcher.disconnect(); return window.chatSamples; }")
    lengths = set()
    for sample in samples:
        for n in range(len(question), 3, -1):
            if question[:n] in sample:
                lengths.add(n)
                break
    assert len(question) in lengths and any(n < len(question) for n in lengths), (
        f"Expected intermediate and final question text in the browser (observed lengths {lengths}, "
        f"rendered snapshots {samples[-12:]!r})."
    )


SCENARIOS = [
    "等快递时收到包裹通知，我可能相信并回复。",
    "我正在为旅行找住宿，收到一条关于订单的信息。我可能把它当成酒店的真实通知。",
    "我在二手平台卖掉了一把椅子，看到新的交易提示。我可能以为那是买家的正常回复。",
]
ANSWER = "我那时手头有事，可能没有仔细核对消息来源。"


def check(browser, group, url, db_path):
    count_before = len(read_sessions(db_path))
    width = 390 if group == "personalized" else 1280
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

        for number, scenario in enumerate(SCENARIOS):
            expect(page.locator(".pagehead")).to_have_attribute("data-page", f"task/{number}")
            assert_sheet(page)
            field = page.locator("#scenario-input textarea")
            if group != "independent":
                expect(page.locator("#dialogue .interviewer")).to_have_count(1, timeout=70000)
                expect(page.locator("#send")).to_be_enabled(timeout=70000)
                expect(page.locator("#finish-scenario")).to_have_count(0)
                row = read_sessions(db_path)[-1]
                assert json.loads(row["data"])["opening_request"] == "请你帮助我构思我可能受骗的情境"
                if number == 0:
                    page.reload()
                    expect(page.locator("#dialogue .interviewer")).to_have_count(1, timeout=70000)
                    assert read_sessions(db_path)[-1]["revision"] == row["revision"]
            submit = page.locator("#continue" if group == "independent" else "#send")
            expect(page.locator("#entry-count")).to_have_text("已写 0 字")
            if number == 0:
                field.fill("字" * 19 + " \n")
                expect(page.locator("#entry-count")).to_have_text("已写 19 字")
                expect(submit).to_have_attribute("inert", "")
                submit.evaluate("button => button.click()")
                expect(page.get_by_text("请至少写 20 字。", exact=False).first).to_be_visible()
                field.fill("字" * 20)
                expect(page.locator("#entry-count")).to_have_text("已写 20 字")
                expect(submit).not_to_have_attribute("inert", "")
            if group == "independent":
                field.fill(scenario)
                page.locator("#continue").click()
            else:
                for turn, answer in enumerate((scenario, ANSWER, ANSWER)):
                    field.fill(answer)
                    if turn == 2:
                        expect(page.locator("#send")).to_have_count(0)
                        page.locator("#finish-scenario").click()
                        break
                    watch_chat(page)
                    page.locator("#send").click()
                    expect(page.locator("#dialogue .interviewer")).to_have_count(turn + 2, timeout=70000)
                    expect(field).to_have_value("", timeout=70000)
                    expect(field).to_be_enabled(timeout=70000)
                    turns = json.loads(read_sessions(db_path)[-1]["data"])["current_dialogue"]
                    question = turns[-1]["content"]
                    assert turns[-1]["role"] == "assistant"
                    assert_stream(page, question)
                if number < 2:
                    expect(page.locator(".pagehead")).to_have_attribute("data-page", f"task/{number + 1}")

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
        assert data["instrument_version"] == "likert7-v2"
        expect(page.locator("#completion-code textarea")).to_have_value(data["completion_code"])
        page.evaluate("""() => Object.defineProperty(navigator.clipboard, 'writeText',
            {value: async text => { window.copiedCode = text; }})""")
        page.locator("#completion-code button").click()
        assert page.evaluate("window.copiedCode") == data["completion_code"]
        visits = {v["page"] for v in data["page_visits"].values()}
        assert {"consent", "pre/0", "pre/5", "task/0", "task/1", "task/2", "risk", "post/0", "complete"} <= visits, visits
        assert all(message["timestamp"] for scenario in data["scenarios"] for message in scenario)
        if group != "independent":
            for scenario in data["scenarios"]:
                for message in scenario[::2]:
                    assert message["metadata"]["usage"]["total_tokens"] > 0
        assert data["scores"]["heuristic_processing"] == 3.5
        for section in PRETEST:
            for index, item in enumerate(section.items):
                assert data["answers"][item.key] == 7 - index % 7
        assert rows[-1]["stage"] == "complete" and data["consent"]["agreed"] is True
        assert [scenario[0 if group == "independent" else 1]["content"] for scenario in data["scenarios"]] == SCENARIOS
        expected_roles = ["user"] if group == "independent" else ["assistant", "user"] * 3
        assert all([turn["role"] for turn in scenario] == expected_roles for scenario in data["scenarios"])
        assert data["scores"]["fraud_risk_optimism_bias"] == 100
        for item in POST_GUIDED[0].items + POST_GUIDED[1].items:
            assert (item.key in data["answers"]) == (group != "independent")
        print(f"PASS {group}: three scenarios, risk order {original_order}, completion code, timing and dialogue.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    venv_python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    parser.add_argument("--server-python", type=Path, default=venv_python)
    parser.add_argument("--browser", choices=("chrome", "msedge", "chromium"), default="chrome")
    parser.add_argument("--condition", choices=CONDITIONS)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="optbias-check-") as directory, sync_playwright() as playwright:
        temp = Path(directory)
        channel = None if args.browser == "chromium" else args.browser
        browser = playwright.chromium.launch(channel=channel)
        try:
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
