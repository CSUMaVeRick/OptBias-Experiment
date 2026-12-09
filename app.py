"""Participant-facing Gradio app for the fraud risk optimism bias experiment."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
for proxy_key in ("NO_PROXY", "no_proxy"):
    os.environ[proxy_key] = ",".join(
        filter(None, (os.environ.get(proxy_key), "localhost", "127.0.0.1"))
    )
import gradio as gr

import measures as m
from dialogue import (
    DIALOGUE_VERSION,
    OPENING_REQUEST,
    ROUNDS_PER_SCENARIO,
    SCENARIO_COUNT,
    DialogueError,
    load_prompts,
    stream_followup,
    threat_profile,
)
from storage import DEFAULT_DATA_DIR, Session, StaleSession, Store

ROOT = Path(__file__).resolve().parent
PRE = m.PRETEST + m.CONTROLS
CONSENT_VERSION = "2026-12-09"
GRADIO_6 = int(gr.__version__.split(".")[0]) >= 6
EVENT = {"api_visibility": "private"} if GRADIO_6 else {"api_name": False}
EVENT["show_progress"] = "hidden"
MIN_ENTRY_LENGTH = 20


def draw_matrix(section):
    choices = section.items[0].choices
    columns = "".join(f'<th scope="col">{label}</th>' for label, _ in choices)
    rows = []
    for item in section.items:
        key = escape(item.key)
        label = escape(item.label)
        cells = "".join(
            f'<td class="rating-cell"><label><input type="radio" name="{key}" value="{value}" '
            f'aria-label="{label} {caption}"></label></td>'
            for caption, value in choices
        )
        options = "".join(
            f'<option value="{value}">{caption}</option>' for caption, value in choices
        )
        rows.append(
            f'<tr id="q-{key}" data-item="{key}"><th scope="row">{label}</th>{cells}'
            f'<td class="compact-choice"><select aria-label="{label}"><option value="">请选择</option>'
            f"{options}</select></td></tr>"
        )
    gr.HTML(
        '<table class="rating-matrix"><thead><tr><th scope="col">题目</th>'
        + columns
        + "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>",
        container=False,
        padding=False,
        key=section.key,
        preserved_by_key=[],
    )


MATRIX_VALUES = """() => [JSON.stringify(Object.fromEntries(
    Array.from(document.querySelectorAll('.rating-matrix tr[data-item]'), row =>
        [row.dataset.item, row.querySelector('input:checked')?.value ?? ''])
))]"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def page_header(session, title, subtitle=""):
    page = session.stage
    if page == "task":
        page = f"task/{len(session.data.get('scenarios', []))}"
    pages = m.survey_pages(session.condition != "independent", SCENARIO_COUNT)
    bar = ""
    if page != "declined":
        percent = round(100 * pages.index(page) / (len(pages) - 1))
        bar = (
            f'<div class="overall-progress"><progress aria-label="总进度" max="100" value="{percent}"></progress>'
            f"<span>{percent}%</span></div>"
        )
    gr.HTML(
        bar
        + f'<header class="pagehead" data-page="{escape(page)}" data-session="{session.id}">'
        + f'<h1 tabindex="-1">{escape(title)}</h1>'
        + (f'<p class="intro">{escape(subtitle)}</p>' if subtitle else "")
        + "</header>",
        container=False,
        padding=False,
    )


def draw_item(item):
    options = dict(
        label=item.label,
        elem_id=f"q-{item.key}",
        key=item.key,
        preserved_by_key=[],
        value=None,
    )
    if not item.choices:
        # An empty textbox represents a genuinely unanswered rating, including on mobile.
        return gr.Textbox(
            placeholder="请输入整数", max_lines=1, elem_classes="number-item", **options
        )
    if item.minimum is not None:
        return gr.Radio(list(item.choices), elem_classes="scale-item", **options)
    if len(item.choices) > 4:
        return gr.Dropdown(list(item.choices), filterable=False, **options)
    return gr.Radio(list(item.choices), **options)


def instance_marker(store):
    identity = f"{store.path.resolve()}|{m.INSTRUMENT_VERSION}|{DIALOGUE_VERSION}"
    if store.fixed_condition:
        identity += f"|{store.fixed_condition}"
    marker = hashlib.sha256(identity.encode()).hexdigest()
    return f'<meta name="optbias-instance" content="{marker}">'


def appearance(store):
    return dict(
        theme=gr.themes.Soft(),
        css=(ROOT / "study.css").read_text(encoding="utf-8"),
        head=instance_marker(store) + HEAD,
    )


def create_app(store):
    load_prompts()

    def save(session, stage, **updates):
        try:
            latest = store.save(session, stage=stage, updates=updates)
        except StaleSession:
            latest = store.get(session.id)
        return (latest.id, latest.revision)

    def start(token, device_type):
        session = store.start(token, device_type=device_type)
        return (session.id, session.revision)

    def record_page_time(report):
        if report["page"] not in (*m.survey_pages(True, SCENARIO_COUNT), "declined"):
            raise ValueError("无效的页面。")
        store.record_visit(report["session"], report["page"], report["visit"], report["ms"])

    block_options = {} if GRADIO_6 else appearance(store)
    with gr.Blocks(
        title="诈骗风险认知研究", analytics_enabled=False, **block_options
    ) as demo:
        cursor = gr.State(None)
        token_input = gr.Textbox(visible=False)
        device_input = gr.Textbox(visible=False)
        gr.Button(visible=False).click(record_page_time, gr.JSON(visible=False), None,
                                       api_name="record_page_time", queue=False)
        gr.HTML(
            '<div class="masthead">诈骗风险认知研究</div>',
            container=False,
            padding=False,
        )
        session_scope = store.path.stem
        if store.fixed_condition:
            session_scope += f"_{store.fixed_condition}"
        demo.load(
            start,
            [token_input, device_input],
            cursor,
            js=SESSION_JS.replace(
                "DB_NAME", f"{session_scope}/{m.INSTRUMENT_VERSION}/{DIALOGUE_VERSION}"
            ),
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
                        s, "知情同意书", "本研究关注人们如何判断电信网络诈骗风险。"
                    )
                    gr.HTML(
                        '<dl class="consent"><dt>参与内容</dt><dd>你将填写一份问卷，构思三个自己可能遇到的'
                        "受骗情境，随后完成风险判断。研究会随机分配任务形式，部分参与者将与 AI 对话。</dd>"
                        "<dt>作答记录</dt><dd>研究将保存你的问卷回答、情境文字、页面停留时间，以及对话内容、时间和模型用量，用于研究分析。"
                        "在对话任务中，DeepSeek 将处理对话内容，并可能使用你填写的个人资料及对诈骗威胁的评价来生成提问。</dd>"
                        "<dt>自愿参与</dt><dd>你可以自行决定是否参加，也可以在作答过程中随时关闭页面退出。</dd></dl>",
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
                            "请复制完成码，粘贴到招募平台提交。"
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
                    page_header(s, instruction, section.instruction)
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
                                    '<div class="range-values"><span>0</span><output>未选择</output>'
                                    '<span>100</span></div></div>', container=False, padding=False)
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
                            raise gr.Error(str(exc)) from None
                        answers = {**s.data.get("answers", {}), **new}
                        scores = s.data.get("scores", {}).copy()
                        if next_stage == "task":
                            scores.update(m.score_pretest(answers))
                            scores.update(m.code_controls(answers))
                            scores["threat_awareness_level"] = threat_profile(
                                [answers[item.key] for item in m.THREAT_AWARENESS.items]
                            )["level"]
                        if s.stage == "risk":
                            scores.update(m.score_outcomes(answers))
                        if next_stage == "complete":
                            scores.update(m.score_posttest(answers, is_guided))
                        next_cursor = save(
                            s, next_stage, answers=answers, scores=scores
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


def transcript(messages):
    entries = []
    for message in messages:
        own = message["role"] == "user"
        speaker = "你" if own else "研究助手"
        css = "participant" if own else "interviewer"
        entries.append(
            f'<div class="turn {css}"><small>{speaker}</small>'
            f'<p>{escape(message["content"])}</p></div>'
        )
    return "".join(entries)


def draw_task(s: Session, cursor, save, store):
    scenarios = s.data.get("scenarios", [])
    history = s.data.get("current_dialogue", [])
    guided = s.condition != "independent"
    number = len(scenarios) + 1
    page_header(
        s,
        "构思受骗情境",
        f"请构思三种你本人可能因电信网络诈骗遭受财物损失的情境。现在请写第{('一', '二', '三')[number - 1]}种。",
    )
    gr.HTML(
        '<details class="scenario-guide"'
        + (" open" if number == 1 and not history else "")
        + ">"
        "<summary>什么是电信网络诈骗？</summary>"
        "<p>有人为了非法占有他人财物，利用电话、短信或互联网等渠道，在不与对方见面的情况下骗取钱财，这就是电信网络诈骗。</p>"
        "<p>公安部公布的高发类型包括刷单返利、虚假购物服务、虚假网络投资理财、冒充电商物流客服和网络游戏虚假交易等。</p></details>",
        container=False,
        padding=False,
    )
    if guided:
        chat = gr.HTML(
            transcript(history),
            key=("chat", number, len(history)),
            elem_id="dialogue",
            max_height=400,
            autoscroll=True,
            padding=False,
        )
    else:
        gr.HTML(
            '<p class="writing-prompt">你会怎样接触到这条信息？其中什么可能让你信以为真？如果相信了，你可能会怎么做？</p>',
            container=False,
            padding=False,
        )
    entry = gr.Textbox(
        label="你的回答" if guided else "你的情境",
        key=("entry", number, len(history)),
        lines=3,
        max_lines=10,
        interactive=not guided or bool(history),
        placeholder="写下你的想法…",
        elem_id="scenario-input",
    )
    gr.HTML(
        f'<div class="entry-help" data-min="{MIN_ENTRY_LENGTH}"><span>至少写 {MIN_ENTRY_LENGTH} 字。</span>'
        '<output id="entry-count">已写 0 字</output></div>',
        container=False,
        padding=False,
    )

    def with_answer(text):
        if not isinstance(text, str) or len("".join(text.split())) < MIN_ENTRY_LENGTH:
            raise gr.Error(f"请至少写 {MIN_ENTRY_LENGTH} 字。")
        return [*history, {"role": "user", "content": text.strip(), "timestamp": timestamp()}]

    def finish(text):
        messages = with_answer(text)
        result = save(
            s,
            "risk" if number == SCENARIO_COUNT else "task",
            scenarios=[*scenarios, messages],
            current_dialogue=[],
            dialogue_version=DIALOGUE_VERSION,
        )
        return result, ""

    finish_label = "提交并继续" if number == SCENARIO_COUNT else "提交并填写下一种"
    if not guided:
        gr.Button(
            finish_label, variant="primary", elem_id="continue", elem_classes="advance"
        ).click(finish, entry, [cursor, entry], **EVENT)
        return

    if history and len(history) == ROUNDS_PER_SCENARIO * 2 - 1:
        gr.Button(
            finish_label,
            variant="primary",
            elem_id="finish-scenario",
            key=("finish", number, len(history)),
        ).click(finish, entry, [cursor, entry], **EVENT)
        return

    send = gr.Button(
        "发送回答" if history else "重新生成开场",
        variant="primary",
        visible=bool(history),
        key=("send", number, len(history)),
        elem_id="send" if history else "retry-opening",
    )
    timer = gr.Timer(0.2, active=not history)
    ratings = None
    if s.condition in ("personalized", "personalized_combined"):
        ratings = [s.data["answers"][item.key] for item in m.THREAT_AWARENESS.items]
    demographics = None
    if s.condition in ("personalized_demo", "personalized_combined"):
        answers = s.data["answers"]
        labels = {
            item.key: dict((value, label) for label, value in item.choices)
            for item in m.CONTROLS[0].items
            if item.choices
        }
        demographics = {
            "DEM_RESID": labels["residence"][answers["residence"]],
            "DEM_AGE": answers["age"],
            "DEM_GENDER": labels["gender"][answers["gender"]],
            "DEM_EDU": labels["education"][answers["education"]],
            "DEM_INCOME": answers["disposable_income"],
        }
    previous = [
        [message["content"] for message in scenario if message["role"] == "user"]
        for scenario in scenarios
    ]

    def respond(text):
        # A delayed timer must not repeat an opening already committed by a retry.
        if store.get(s.id).revision != s.revision:
            latest = store.get(s.id)
            yield (
                (latest.id, latest.revision),
                gr.skip(),
                gr.skip(),
                gr.skip(),
                gr.update(active=False),
            )
            return
        messages = with_answer(text) if history else []
        locked = gr.update(interactive=False)
        yield (gr.skip(), transcript(messages), locked, locked, gr.update(active=False))
        try:
            metadata = {}
            for text_so_far in stream_followup(
                s.condition,
                messages,
                ratings,
                demographics=demographics,
                scenario_number=number,
                previous_scenarios=previous,
                metadata=metadata,
            ):
                display = [*messages, {"role": "assistant", "content": text_so_far}]
                yield (gr.skip(), transcript(display), gr.skip(), gr.skip(), gr.skip())
        except DialogueError as exc:
            gr.Warning(str(exc))
            yield (
                gr.skip(),
                transcript(history),
                gr.update(interactive=bool(history)),
                gr.update(visible=True, interactive=True),
                gr.skip(),
            )
            return
        display[-1].update(timestamp=metadata["completed_at"], metadata=metadata)
        result = save(
            s,
            "task",
            current_dialogue=display,
            dialogue_version=DIALOGUE_VERSION,
            opening_request=OPENING_REQUEST,
        )
        yield (
            result,
            transcript(display),
            gr.update(value="", interactive=False),
            gr.update(interactive=False),
            gr.skip(),
        )

    outputs = [cursor, chat, entry, send, timer]
    events = dict(concurrency_id=s.id, concurrency_limit=1, **EVENT)
    send.click(respond, entry, outputs, **events)
    if not history:
        timer.tick(respond, entry, outputs, **events)


RISK_VALUES = """() => [JSON.stringify(Object.fromEntries(
    Array.from(document.querySelectorAll('.risk-rating input'), el => [el.dataset.key, el.dataset.answer ?? ''])
))]"""

SESSION_JS = """() => {
    const key = 'optbias/DB_NAME';
    let token = sessionStorage.getItem(key);
    if (!token) {
        if (crypto.randomUUID) token = crypto.randomUUID();
        else {
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            bytes[6] = (bytes[6] & 15) | 64;
            bytes[8] = (bytes[8] & 63) | 128;
            const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
            token = [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join('-');
        }
        sessionStorage.setItem(key, token);
    }
    const ua = navigator.userAgent;
    let device = 'unknown';
    if (/iPad|Tablet/i.test(ua) || (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1) ||
        (/Android/i.test(ua) && !/Mobile/i.test(ua))) device = 'tablet';
    else if (/iPhone|iPod|Mobile/i.test(ua) || navigator.userAgentData?.mobile) device = 'phone';
    else if (/Windows|Macintosh|X11|CrOS|Linux/i.test(ua)) device = 'computer';
    return [token, device];
}"""

HEAD = r"""<meta name="theme-color" content="#f6f7fb">
<script>
function initializeSurvey() {
    function chooseRisk(event) {
        const el = event.target;
        if (!el.matches('.risk-rating input[type=range]')) return;
        el.dataset.answer = el.value;
        el.setAttribute('aria-valuetext', el.value);
        el.closest('.risk-rating').querySelector('output').value = el.value;
    }
    document.addEventListener('input', chooseRisk);
    document.addEventListener('click', chooseRisk);
    document.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') chooseRisk(event);
    });
    let visit, visibleSince, elapsed;
    function reportTime() {
        if (!visit) return;
        const ms = Math.round(elapsed + (visibleSince == null ? 0 : performance.now() - visibleSince));
        const url = new URL('gradio_api/run/record_page_time', document.baseURI);
        const body = new Blob([JSON.stringify({data: [{...visit, ms}]})], {type: 'application/json'});
        if (!navigator.sendBeacon(url, body)) fetch(url, {method: 'POST', body, keepalive: true}).catch(() => {});
    }
    function pauseTime() {
        if (visibleSince != null) elapsed += performance.now() - visibleSince;
        visibleSince = null;
        reportTime();
    }
    function resumeTime() {
        if (visit && !document.hidden && visibleSince == null) visibleSince = performance.now();
    }
    document.addEventListener('visibilitychange', () => document.hidden ? pauseTime() : resumeTime());
    window.addEventListener('pagehide', pauseTime);
    window.addEventListener('pageshow', resumeTime);
    setInterval(() => { if (visibleSince != null) reportTime(); }, 10000);
    document.addEventListener('change', event => {
        const row = event.target.closest('.rating-matrix tr[data-item]');
        if (!row) return;
        const value = event.target.value;
        row.querySelector('select').value = value;
        row.querySelectorAll('input').forEach(radio => radio.checked = radio.value === value);
    });
    function updateCounter() {
        const field = document.querySelector('#scenario-input textarea');
        const help = document.querySelector('.entry-help');
        if (!field || !help) {
            document.querySelectorAll('.entry-too-short').forEach(button => {
                button.removeAttribute('inert');
                button.classList.remove('entry-too-short');
            });
            return;
        }
        const count = Array.from(field.value.replace(/[\p{White_Space}\u001c-\u001f]/gu, '')).length;
        const output = help.querySelector('output');
        const label = '已写 ' + count + ' 字';
        if (output.textContent !== label) output.textContent = label;
        const short = count < Number(help.dataset.min);
        document.querySelectorAll('#continue,#send,#finish-scenario').forEach(button => {
            button.toggleAttribute('inert', short);
            button.classList.toggle('entry-too-short', short);
        });
    }
    document.addEventListener('input', event => {
        if (event.target.matches('#scenario-input textarea')) updateCounter();
    });
    let page;
    new MutationObserver(() => {
        updateCounter();
        const header = document.querySelector('.pagehead');
        if (header && page !== header.dataset.page) {
            reportTime();
            page = header.dataset.page;
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            visit = {page, session: header.dataset.session,
                     visit: Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')};
            elapsed = 0;
            visibleSince = null;
            resumeTime();
            reportTime();
            document.querySelectorAll('.number-item textarea, .number-item input').forEach(el => el.inputMode = 'numeric');
            window.scrollTo(0, 0);
            header.querySelector('h1')?.focus({preventScroll: true});
        }
    }).observe(document.body, {childList: true, subtree: true});
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initializeSurvey);
else initializeSurvey();
</script>"""


def launch(
    *, fixed_condition=None, testing=False, port=7860, data_dir=DEFAULT_DATA_DIR
):
    store = Store(data_dir, fixed_condition=fixed_condition, testing=testing)
    demo = create_app(store)
    options = (
        dict(footer_links=[], **appearance(store)) if GRADIO_6 else {"show_api": False}
    )
    try:
        demo.launch(
            server_name="127.0.0.1",
            server_port=port,
            share=False,
            **options,
            blocked_paths=[
                str(store.path.parent.resolve()),
                str(ROOT / ".env"),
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
    parser = argparse.ArgumentParser(description="启动诈骗风险认知研究（随机分组）。")
    parser.add_argument("--port", type=int, default=7860)
    args = parser.parse_args()
    launch(port=args.port)
