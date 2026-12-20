"""Scenario writing, streamed interviews and end-of-scenario review."""

from html import escape
from time import monotonic, sleep

import gradio as gr

import measures as m
from decision import MIN_GUIDED_LENGTH, MIN_INDEPENDENT_LENGTH, validate_answer
from storage import Session
from ui.components import EVENT, page_header, timestamp
from dialogue import (
    DIALOGUE_VERSION,
    OPENING_REQUEST,
    ROUNDS_PER_SCENARIO,
    SCENARIO_COUNT,
    SUPPORT,
    DialogueError,
    stream_followup,
)


def bubble_body(speaker, text, *, waiting=False):
    status = ' class="thinking" role="status"' if waiting else ""
    return f"<small>{speaker}</small><p{status}>{escape(text)}</p>"


def transcript(messages):
    entries = []
    for message in messages:
        own = message["role"] == "user"
        speaker = "你" if own else "情境小结" if message.get("kind") == "summary" else "研究助手"
        css = "participant" if own else "interviewer"
        if message.get("kind") in SUPPORT:
            css += " support"
        entries.append(
            f'<div class="turn {css}">{bubble_body(speaker, message["content"])}</div>'
        )
        for exchange in message.get("support", []):
            entries.append(transcript(exchange))
    return "".join(entries)


def conversation_progress(history):
    completed = sum(message["role"] == "user" for message in history)
    steps = []
    for index, label in enumerate(("描述情境", "判断依据", "可能行动")):
        done = index < completed
        status = "已完成" if done else "进行中" if index == completed else "待完成"
        current = ' aria-current="step"' if index == completed else ""
        icon = "✓" if done else str(index + 1)
        steps.append(
            f'<li data-status="{status}"{current} aria-label="{label}，{status}">'
            f'<span aria-hidden="true">{icon}</span>{label}</li>'
        )
    return ('<aside aria-label="本次对话进度"><strong>本次对话</strong>'
            f'<ol>{"".join(steps)}</ol></aside>')


def draw_task(s: Session, cursor, save, store):
    scenarios = s.data.get("scenarios", [])
    history = s.data.get("current_dialogue", [])
    guided = s.condition != "independent"
    minimum = MIN_GUIDED_LENGTH if guided else MIN_INDEPENDENT_LENGTH
    number = len(scenarios) + 1
    final_answer_count = ROUNDS_PER_SCENARIO * 2
    awaiting_summary = guided and len(history) == final_answer_count
    next_stage = "risk" if number == SCENARIO_COUNT else "task"
    hint = "请想象一个你自己可能因电信网络诈骗损失钱财的情境。"
    if number > 1:
        hint = "请换一个不同的情境，想象自己可能怎样因电信网络诈骗损失钱财。"
    if guided:
        hint += "可以随时向助手提问，求助不计入作答。"
    page_header(s, f"情境 {number} / {SCENARIO_COUNT}", hint)
    guide = (
        '<details class="scenario-guide" open>'
        "<summary>电信网络诈骗的定义与常见类型</summary>"
        "<p>有人为了非法占有他人财物，利用电话、短信或互联网等渠道，在不与对方见面的情况下骗取钱财，这就是电信网络诈骗。</p>"
        "<p>公安部公布的高发类型包括刷单返利、虚假购物服务、虚假网络投资理财、冒充电商物流客服和网络游戏虚假交易等。</p></details>"
    )
    if guided:
        with gr.Row(elem_id="interview"):
            with gr.Column(elem_id="dialogue", min_width=0):
                gr.HTML(guide, container=False, padding=False)
                gr.HTML(transcript(history), elem_id="chat-history", container=False, padding=False)
                sent = gr.HTML(bubble_body("你", ""), elem_id="outgoing-turn",
                               container=False, padding=False)
                waiting = awaiting_summary or not history
                reply = gr.HTML(bubble_body("研究助手", "思考中…" if waiting else "", waiting=waiting),
                                elem_id="reply-turn", container=False, padding=False)
            gr.HTML(conversation_progress(history), elem_id="conversation-progress",
                    container=False, padding=False)
        if len(history) == final_answer_count + 1:
            label = "阅读完毕，继续" if number == SCENARIO_COUNT else "阅读完毕，进入下一情境"
            gr.Button(label, variant="primary", elem_id="finish-scenario").click(
                lambda: save(s, next_stage, scenarios=[*scenarios, history], current_dialogue=[],
                             dialogue_version=DIALOGUE_VERSION),
                None, cursor, **EVENT,
            )
            return
    else:
        gr.HTML(guide, container=False, padding=False)
        gr.HTML(
            '<p class="writing-prompt">你会怎样接触到这条信息？其中什么可能让你信以为真？如果相信了，你可能会怎么做？</p>',
            container=False,
            padding=False,
        )
    automatic = guided and (not history or awaiting_summary)
    with gr.Column(elem_id="composer" if guided else "writing-area", min_width=0):
        feedback = gr.HTML("", elem_id="answer-feedback", container=False, padding=False)
        entry = gr.Textbox(
            label="你的回答" if guided else "你的情境",
            show_label=not guided, container=not guided,
            key=("entry", number, s.revision),
            lines=1 if guided else 5, max_lines=4 if guided else 10,
            interactive=not automatic, visible=not awaiting_summary,
            placeholder="写下你的回答，或向助手提问…" if guided else "写下你想到的情境…",
            elem_id="scenario-input",
        )
        with gr.Row(elem_classes="compose-actions"):
            gr.HTML(
                f'<div class="entry-help" data-min="{minimum}">'
                '<output id="entry-count">已写 0 字</output>'
                f'<span>{"回答" if guided else ""}至少 {minimum} 字</span></div>',
                visible=not awaiting_summary, container=False, padding=False,
            )
            if guided:
                action = "重新生成小结" if awaiting_summary else "重新生成开场"
                retry_id = "retry-summary" if awaiting_summary else "retry-opening"
                send = gr.Button(
                    action if automatic else "发送", variant="primary", visible=not automatic,
                    key=("send", number, s.revision), min_width=0, scale=0,
                    elem_id=retry_id if automatic else "send",
                )

    def check_length(text):
        if not isinstance(text, str) or not text.strip():
            raise gr.Error("请先输入内容。")
        if not guided and len("".join(text.split())) < minimum:
            raise gr.Error(f"请至少写 {minimum} 字。")

    def with_answer(text):
        answer = {"role": "user", "content": text.strip(), "timestamp": timestamp()}
        answer["validation"] = validate_answer(text.strip(), history, scenarios)
        if answer["validation"]["decision"] in SUPPORT:
            answer["kind"] = answer["validation"]["decision"]
        return [*history, answer]

    def notice(exc):
        return f'<p role="alert">{escape(str(exc))}</p>'

    def finish(text):
        check_length(text)
        yield gr.skip(), gr.update(interactive=False), '<p role="status">正在核对回答…</p>'
        try:
            messages = with_answer(text)
        except DialogueError as exc:
            yield gr.skip(), gr.update(value=text, interactive=True), notice(exc)
            return
        result = save(
            s,
            next_stage,
            scenarios=[*scenarios, messages],
            current_dialogue=[],
            dialogue_version=DIALOGUE_VERSION,
        )
        yield result, "", ""

    finish_label = "提交并继续" if number == SCENARIO_COUNT else "提交并填写下一种"
    if not guided:
        gr.Button(
            finish_label, variant="primary", elem_id="continue", elem_classes="advance"
        ).click(finish, entry, [cursor, entry, feedback], **EVENT)
        return

    timer = gr.Timer(0.2, active=automatic)
    efficacy_level = None
    if s.condition in ("personalized", "personalized_combined"):
        efficacy_level = s.data["scores"].get("anti_fraud_self_efficacy_level")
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

    def respond(text):
        # A delayed timer must not repeat an opening already committed by a retry.
        if store.get(s.id).revision != s.revision:
            latest = store.get(s.id)
            yield (
                (latest.id, latest.revision),
                gr.skip(),
                gr.skip(),
                gr.skip(),
                gr.skip(),
                gr.update(active=False),
                gr.skip(),
            )
            return
        if not automatic:
            check_length(text)
        locked = gr.update(interactive=False)
        yield (gr.skip(), bubble_body("你", "" if automatic else text),
               bubble_body("研究助手", "思考中…", waiting=True),
               gr.update(value="", interactive=False), locked, gr.update(active=False), "")
        try:
            messages = history if automatic else with_answer(text)
            support = None if automatic else messages[-1].get("kind")
            if not automatic and not support and len(messages) == final_answer_count:
                # Persist only accepted answers. A summary retry never repeats validation.
                result = save(s, "task", current_dialogue=messages, dialogue_version=DIALOGUE_VERSION)
                yield (result, gr.skip(), gr.skip(), gr.skip(), gr.skip(), gr.skip(), "")
                return
            metadata = {}
            first_paint = None
            for text_so_far in stream_followup(
                s.condition,
                messages,
                efficacy_level,
                demographics=demographics,
                scenario_number=number,
                support=support,
                metadata=metadata,
            ):
                # Gradio polls its output queue every 50 ms. Keep the first delta
                # visible for one poll even if more SSE chunks arrive in a burst.
                if first_paint is None:
                    first_paint = monotonic()
                elif first_paint:
                    sleep(max(0, 0.065 - (monotonic() - first_paint)))
                    first_paint = 0
                speaker = "情境小结" if awaiting_summary else "研究助手"
                yield (gr.skip(), gr.skip(), bubble_body(speaker, text_so_far),
                       gr.skip(), gr.skip(), gr.skip(), gr.skip())
        except DialogueError as exc:
            yield (
                gr.skip(),
                bubble_body("你", ""),
                bubble_body("研究助手", ""),
                gr.update(value=text, interactive=not automatic),
                gr.update(visible=True, interactive=True),
                gr.skip(),
                notice(exc),
            )
            return
        assistant_message = {"role": "assistant", "content": text_so_far,
                             "timestamp": metadata["completed_at"], "metadata": metadata}
        if awaiting_summary:
            assistant_message["kind"] = "summary"
        display = [*messages, assistant_message]
        if support:
            assistant_message["kind"] = support
            question = history[-1]
            exchanges = [*question.get("support", []), [messages[-1], assistant_message]]
            display = [*history[:-1], {**question, "support": exchanges}]
        result = save(
            s,
            "task",
            current_dialogue=display,
            dialogue_version=DIALOGUE_VERSION,
            opening_request=OPENING_REQUEST,
        )
        yield (
            result,
            gr.skip(),
            gr.skip(),
            gr.update(value="", interactive=False),
            gr.update(interactive=False),
            gr.skip(),
            "",
        )

    outputs = [cursor, sent, reply, entry, send, timer, feedback]
    events = dict(concurrency_id=s.id, concurrency_limit=1, **EVENT)
    send.click(respond, entry, outputs, js=None if automatic else SEND_FEEDBACK, **events)
    if automatic:
        timer.tick(respond, entry, outputs, **events)


SEND_FEEDBACK = r"""text => {
    const field = document.querySelector('#scenario-input textarea');
    if (text.trim()) {
        document.querySelector('#outgoing-turn p').textContent = text.trim();
        const paragraph = document.querySelector('#reply-turn p');
        paragraph.textContent = '思考中…';
        paragraph.classList.add('thinking');
        paragraph.setAttribute('role', 'status');
        field.value = '';
        field.dispatchEvent(new Event('input', {bubbles: true}));
        const chat = document.querySelector('#dialogue');
        chat.dispatchEvent(new Event('answer-sent'));
        chat.scrollTop = chat.scrollHeight;
    }
    return [text];
}"""
