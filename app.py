"""Participant-facing Gradio app for the fraud risk optimism bias experiment."""

import argparse
import hashlib
import json
import os
import warnings
from html import escape
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
for proxy_key in ("NO_PROXY", "no_proxy"):
    os.environ[proxy_key] = ",".join(
        filter(None, (os.environ.get(proxy_key), "localhost", "127.0.0.1"))
    )
import gradio as gr

import measures as m
from admin import admin_routes
from dialogue import DIALOGUE_VERSION, SCENARIO_COUNT
from storage import CONDITIONS, DEFAULT_DATA_DIR, Event, StaleSession, Store
from task_flow import INDEPENDENT_VERSION
from task_prompt import scenario_quantity
from ui.components import (
    EVENT, GRADIO_6, MATRIX_VALUES, RISK_VALUES, SESSION_JS, draw_item, draw_matrix,
    page_header, timestamp,
)
from ui.task import draw_task

ROOT = Path(__file__).resolve().parent
PRE = m.PRETEST + m.CONTROLS
CONSENT_VERSION = f"2026-12-30-v4-n{SCENARIO_COUNT}"

UI = ROOT / "ui"


def instance_marker(store):
    identity = f"{store.path.resolve()}|{m.INSTRUMENT_VERSION}|{DIALOGUE_VERSION}|{CONDITIONS}"
    if store.fixed_condition:
        identity += f"|{store.fixed_condition}"
    marker = hashlib.sha256(identity.encode()).hexdigest()
    return f'<meta name="optbias-instance" content="{marker}">'


def appearance(store):
    return dict(
        theme=gr.themes.Soft(),
        css="\n".join((UI / file).read_text(encoding="utf-8") for file in ("study.css", "chat.css")),
        # The modal lives outside Gradio's component tree and needs unscoped media queries.
        head=instance_marker(store) + '<meta name="theme-color" content="#f3f6f8">'
        + '<style>' + (UI / "tour.css").read_text(encoding="utf-8") + '</style><script>'
        + "\n".join((UI / file).read_text(encoding="utf-8") for file in ("tour.js", "study.js")) + "</script>",
    )


def create_app(store):
    def save(session, stage, *, event=None, **updates):
        if stage == "task" and session.stage != "task":
            updates["dialogue_version"] = INDEPENDENT_VERSION if session.condition == "independent" else DIALOGUE_VERSION
        try:
            latest = store.save(session, stage=stage, updates=updates, event=event)
        except StaleSession:
            latest = store.get(session.id)
        return (latest.id, latest.revision)

    def start(token, device_type, condition):
        try:
            session = store.start(token, device_type=device_type, requested_condition=condition)
        except ValueError as exc:
            raise gr.Error(str(exc)) from None
        return (session.id, session.revision)

    def record_page_time(report):
        if report["page"] not in (*m.survey_pages(True, SCENARIO_COUNT), "declined"):
            raise ValueError("无效的页面。")
        store.record_visit(report["session"], report["page"], report["visit"], report["ms"])

    def record_tour(report):
        action = report["action"]
        if action not in ("opened", "replayed", "completed", "skipped"):
            raise ValueError("无效的操作指引记录。")
        session = store.get(report["session"])
        if session.stage == "task" and session.condition != "independent":
            store.record_event(session, Event("tour_" + action, {}))

    block_options = {} if GRADIO_6 else appearance(store)
    with gr.Blocks(
        title="诈骗风险认知研究", analytics_enabled=False, **block_options
    ) as demo:
        cursor = gr.State(None)
        token_input = gr.Textbox(visible=False)
        device_input = gr.Textbox(visible=False)
        condition_input = gr.Textbox(visible=False)
        gr.Button(visible=False).click(record_page_time, gr.JSON(visible=False), None,
                                       api_name="record_page_time", queue=False)
        gr.Button(visible=False).click(record_tour, gr.JSON(visible=False), None,
                                       api_name="record_tour", queue=False)
        gr.HTML(
            '<div class="masthead"><span class="study-mark" aria-hidden="true"></span>诈骗风险认知研究</div>',
            container=False,
            padding=False,
        )
        session_scope = store.path.stem
        if store.fixed_condition:
            session_scope += f"_{store.fixed_condition}"
        demo.load(
            start,
            [token_input, device_input, condition_input],
            cursor,
            js=SESSION_JS.replace(
                "DB_NAME", f"{session_scope}/{m.INSTRUMENT_VERSION}/{DIALOGUE_VERSION}"
            ).replace("ALLOW_SELECTION", json.dumps(store.allow_selection)),
            **EVENT,
        )

        @gr.render(inputs=cursor, triggers=[cursor.change], show_progress="hidden")
        def draw(cursor_value):
            if not cursor_value:
                return
            s = store.get(cursor_value[0])
            is_guided = s.condition != "independent"
            post = m.POST_COMMON + (m.POST_GUIDED if is_guided else ())
            with gr.Column(elem_classes="sheet", key=(s.stage, s.revision)):
                if s.stage == "consent":
                    page_header(
                        s, "知情同意书", "我们想了解人们如何判断电信网络诈骗风险。请阅读以下说明，再决定是否参加。"
                    )
                    gr.HTML(
                        f'<dl class="consent"><dt>你将做什么</dt><dd>填写问卷，构思{scenario_quantity(SCENARIO_COUNT)}自己可能遇到的受骗情境，'
                        "再判断受骗的可能性。系统会随机分配任务，部分参与者将与 AI 对话。</dd>"
                        "<dt>作答记录如何使用</dt><dd>研究将保存问卷回答、情境文字和各页停留时间，用于研究分析。"
                        "DeepSeek 会核对情境回答是否符合题意，系统会记录处理时间和模型用量。"
                        "如参与 AI 对话，研究还会记录对话内容。DeepSeek 会处理对话内容，"
                        "并可能结合你填写的基本信息和你对自己识别、应对诈骗的信心来提问。</dd>"
                        "<dt>自愿参与</dt><dd>你可以自行决定是否参加，也可以随时关闭页面退出。</dd></dl>",
                        container=False,
                        padding=False,
                    )
                    with gr.Row(elem_classes="actions"):
                        accept = gr.Button(
                            "同意并开始", variant="primary", elem_id="continue"
                        )
                        decline = gr.Button("不参加", elem_id="decline")
                    accept.click(
                        lambda: save(
                            s,
                            "pre/0",
                            event=Event("consent", {"agreed": True, "version": CONSENT_VERSION}),
                            consent={
                                "agreed": True,
                                "version": CONSENT_VERSION,
                                "at": timestamp(),
                            },
                        ),
                        None,
                        cursor,
                        **EVENT,
                    )
                    decline.click(
                        lambda: save(
                            s,
                            "declined",
                            event=Event("consent", {"agreed": False, "version": CONSENT_VERSION}),
                            consent={
                                "agreed": False,
                                "version": CONSENT_VERSION,
                                "at": timestamp(),
                            },
                        ),
                        None,
                        cursor,
                        **EVENT,
                    )
                elif s.stage in ("declined", "complete"):
                    complete = s.stage == "complete"
                    page_header(
                        s,
                        "作答已完成" if complete else "已退出研究",
                        (
                            "感谢你的参与。请复制下方完成码，粘贴到招募平台提交。"
                            if complete
                            else "你已结束本次参与，可以关闭页面。"
                        ),
                    )
                    if complete:
                        copy_option = {"buttons": ["copy"]} if GRADIO_6 else {"show_copy_button": True}
                        gr.Textbox(value=s.data["completion_code"], label="完成码", interactive=False,
                                   elem_id="completion-code", **copy_option)
                elif s.stage == "task":
                    draw_task(s, cursor, save, store)
                else:
                    pretest = s.stage.startswith("pre/")
                    if s.stage == "risk":
                        by_key = {item.key: item for item in m.RISK_ITEMS}
                        section = m.Section(
                            "risk",
                            "风险判断",
                            m.RISK_INSTRUCTION,
                            tuple(by_key[k] for k in s.risk_order),
                        )
                        next_stage = "post/0"
                    else:
                        index = int(s.stage.split("/")[1])
                        sections = PRE if pretest else post
                        section = sections[index]
                        next_stage = (
                            ("task" if pretest else "complete")
                            if index == len(sections) - 1
                            else (
                                f"pre/{index + 1}" if pretest else f"post/{index + 1}"
                            )
                        )
                    instruction = "请选择你对下列陈述的同意程度。"
                    if section.instruction == m.DESCRIBE_7:
                        instruction = "请选择下列陈述与你实际情况的符合程度。"
                    elif section.key == "controls":
                        instruction = "请填写以下基本信息。"
                    elif section.key == "risk":
                        instruction = "请判断下列情况发生的可能性。"
                    elif section.key == "difficulty":
                        instruction = "请根据刚才的作答经历选择。"
                    hint = section.instruction
                    if section.key == "controls":
                        hint = "请按目前的实际情况填写。收入请填写每月大致金额，单位为元。"
                    elif len(section.items) > 1 and section.key != "risk":
                        hint = "每行选一项。" + hint
                    page_header(s, instruction, hint)
                    matrix = len(section.items) > 1 and all(
                        item.minimum == 1
                        and item.choices == section.items[0].choices
                        and item.choices
                        for item in section.items
                    )
                    risk = section.key == "risk"
                    if risk:
                        for item in section.items:
                            gr.HTML(f'<div class="risk-rating" id="q-{item.key}">'
                                    f'<label for="range-{item.key}">{escape(item.label)}</label>'
                                    f'<input id="range-{item.key}" data-key="{item.key}" type="range" '
                                    'min="0" max="100" step="1" value="50" aria-valuetext="未选择">'
                                    '<div class="range-values"><span>0 · 完全不可能</span><output>未选择</output>'
                                    '<span>100 · 相当确定</span></div></div>', container=False, padding=False)
                        fields = [gr.Textbox(visible=False)]
                    elif matrix:
                        draw_matrix(section)
                        fields = [gr.Textbox(visible=False)]
                    else:
                        fields = [draw_item(item) for item in section.items]
                    button = gr.Button(
                        "提交并完成" if next_stage == "complete" else "继续",
                        variant="primary",
                        elem_id="continue",
                        elem_classes="advance",
                    )

                    def submit_section(*values):
                        raw = None
                        try:
                            raw = (
                                json.loads(values[0])
                                if matrix or risk
                                else dict(zip((x.key for x in section.items), values))
                            )
                            if not isinstance(raw, dict):
                                raise ValueError("请重新选择本页各题的答案。")
                            new = m.validate_items(section.items, raw)
                        except ValueError as exc:
                            store.record_event(s, Event("survey_rejected", {
                                "answers": raw if isinstance(raw, dict) else None,
                                "feedback": str(exc),
                            }))
                            raise gr.Error(str(exc)) from None
                        answers = {**s.data.get("answers", {}), **new}
                        scores = s.data.get("scores", {}).copy()
                        if next_stage == "task":
                            scores.update(m.score_pretest(answers))
                            scores.update(m.code_controls(answers))
                        if s.stage == "risk":
                            scores.update(m.score_outcomes(answers))
                        if next_stage == "complete":
                            scores.update(m.score_posttest(answers, is_guided))
                        next_cursor = save(
                            s, next_stage, event=Event("survey_submitted", {
                                "answers": new, "next_stage": next_stage,
                            }), answers=answers, scores=scores
                        )
                        # Reset the outgoing controls before Gradio reconciles the next form.
                        return next_cursor, *([None] * len(fields))

                    button.click(
                        submit_section,
                        fields,
                        [cursor, *fields],
                        js=RISK_VALUES if risk else MATRIX_VALUES if matrix else None,
                        **EVENT,
                    )

        demo.queue(default_concurrency_limit=16)
    return demo


def launch(
    *, fixed_condition=None, testing=False, host="127.0.0.1", port=7860, data_dir=DEFAULT_DATA_DIR
):
    store = Store(data_dir, fixed_condition=fixed_condition, testing=testing)
    print(f"SQLite: {store.path.resolve()}", flush=True)
    print("研究者后台 /admin/", flush=True)
    demo = create_app(store)
    options = (
        dict(footer_links=[], **appearance(store)) if GRADIO_6 else {"show_api": False}
    )
    try:
        demo.launch(
            server_name=host,
            server_port=port,
            share=False,
            app_kwargs={"routes": admin_routes(store.path.parent, store.path.stem)},
            **options,
            blocked_paths=[
                str(store.path.parent.resolve()),
                str(DEFAULT_DATA_DIR.resolve()),
                str(ROOT / "config.yaml"),
                str(ROOT / ".env"),
                str(ROOT / "ui" / "admin"),
                str(ROOT / "dist"),
                str(ROOT / "resource"),
                str(ROOT / ".git"),
            ],
        )
    except OSError as exc:
        if "Cannot find empty port" not in str(exc):
            raise
        url = f"http://127.0.0.1:{port}"
        try:
            with build_opener(ProxyHandler({})).open(
                url + "/config", timeout=2
            ) as response:
                existing_head = json.load(response).get("head", "")
        except (OSError, ValueError, AttributeError):
            existing_head = ""
        if instance_marker(store) in (existing_head or ""):
            print(f"此实验入口已在运行，请打开 {url}")
            return
        raise SystemExit(
            f"端口 {port} 已占用。请用 --port 指定另一个空闲端口。"
        ) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动诈骗风险认知研究，默认正式随机分组。")
    parser.add_argument("--demo", action="store_true", help="使用测试库，允许通过 ?condition= 指定组别")
    parser.add_argument("--host", default="127.0.0.1", help="服务监听地址")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="SQLite 数据目录")
    args = parser.parse_args()
    launch(testing=args.demo, host=args.host, port=args.port, data_dir=args.data_dir)
