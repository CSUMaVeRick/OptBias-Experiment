"""Scenario writing, streamed interviews and end-of-scenario summaries."""

from html import escape
from time import monotonic, sleep

import gradio as gr

import measures as m
from decision import INDEPENDENT_QUESTIONS, MIN_ENTRY_LENGTH
from storage import Event, Session, StaleSession
from task_flow import INDEPENDENT_VERSION, begin_attempt, check_attempt, generate_reply
from task_prompt import PARTICIPANT, STAGES, completed_steps, scenario_quantity
from ui.components import EVENT, page_header
from dialogue import (
    DIALOGUE_VERSION,
    SCENARIO_COUNT,
    SUPPORT,
    DialogueError,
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


def conversation_progress(history, guided=True):
    completed = completed_steps(history)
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
    title = "本次对话" if guided else "本次构思"
    return (f'<aside aria-label="{title}进度"><strong>{title}</strong>'
            f'<ol>{"".join(steps)}</ol></aside>')


def entry_counter(*, guided=False, visible=True):
    minimum = 1 if guided else MIN_ENTRY_LENGTH
    hint = "" if guided else f'<span id="entry-hint">回答至少 {minimum} 字</span>'
    gr.HTML(
        f'<div class="entry-help" data-min="{minimum}">'
        f'<output id="entry-count">已写 0 字</output>{hint}</div>',
        visible=visible, container=False, padding=False,
    )


def notice(exc):
    return f'<p role="alert">{escape(str(exc))}</p>'


def draw_writing(s, history, cursor, store):
    """Only the active field is accepted as input. Locked values come from SQLite."""
    current = len(history)
    for index, question in enumerate(INDEPENDENT_QUESTIONS):
        active = index == current
        done = index < current
        status = "done" if done else "active" if active else "pending"
        with gr.Column(elem_id=f"writing-step-{index + 1}", elem_classes=["writing-step", status], min_width=0):
            badge = '<span class="locked-answer">已锁定</span>' if done else ""
            gr.HTML(
                f'<div class="writing-question"><span>{index + 1}. {escape(question)}</span>{badge}</div>',
                container=False, padding=False,
            )
            if not active:
                gr.Textbox(
                    value=history[index]["content"] if done else "",
                    label=question, show_label=False, container=False, interactive=False,
                    placeholder="" if done else "完成上一题后解锁", lines=1, max_lines=8,
                    key=("locked", s.revision, index), elem_classes="locked-field",
                )
                continue
            with gr.Column(elem_id="composer", min_width=0):
                feedback = gr.HTML("", elem_id="answer-feedback", container=False, padding=False)
                entry = gr.Textbox(
                    label=question, show_label=False, container=False, interactive=True,
                    key=("writing", s.revision), lines=1, max_lines=6,
                    placeholder="写下你的回答…", elem_id="scenario-input",
                )
                with gr.Row(elem_classes="compose-actions"):
                    entry_counter()
                    submit = gr.Button("确认回答", variant="primary", elem_id="continue",
                                       min_width=0, scale=0, key=("confirm", s.revision))

    if current == len(INDEPENDENT_QUESTIONS):
        return

    def confirm(text):
        latest = store.get(s.id)
        if latest.revision != s.revision:
            yield (latest.id, latest.revision), gr.skip(), gr.skip(), gr.skip()
            return
        attempt = begin_attempt(store, s, text)
        yield (gr.skip(), gr.update(interactive=False), gr.update(interactive=False),
               '<p role="status">正在核对回答…</p>')
        try:
            latest = check_attempt(store, s, attempt)
        except StaleSession:
            latest = store.get(s.id)
        except DialogueError as exc:
            yield gr.skip(), gr.update(value=text, interactive=True), gr.update(interactive=True), notice(exc)
            return
        yield (latest.id, latest.revision), gr.skip(), gr.skip(), ""

    submit.click(confirm, entry, [cursor, entry, submit, feedback],
                 concurrency_id=s.id, concurrency_limit=1, **EVENT)


def draw_task(s: Session, cursor, save, store):
    scenarios = s.data.get("scenarios", [])
    history = s.data.get("current_dialogue", [])
    guided = s.condition != "independent"
    number = len(scenarios) + 1
    stages_done = completed_steps(history) == len(STAGES)
    finished = stages_done and (not guided or history[-1].get("kind") == "summary")
    awaiting_summary = guided and stages_done and not finished
    pending = s.data.get("pending_help")
    automatic = guided and (pending is not None or not history or history[-1]["role"] == "user")
    can_reply = guided and not automatic and not stages_done
    next_stage = "risk" if number >= SCENARIO_COUNT else "task"
    quantity = scenario_quantity(SCENARIO_COUNT) + ("不同的" if SCENARIO_COUNT > 1 else "")
    hint = PARTICIPANT["next_scene"] if number > 1 else PARTICIPANT["instruction"].format(scenario_quantity=quantity)
    if not guided:
        hint += "每题核对通过后将锁定，无法修改。"
    title = "构思受骗情境" if SCENARIO_COUNT == 1 else f"情境 {number} / {SCENARIO_COUNT}"
    page_header(s, title, hint, chat_tour=can_reply)
    guide = (
        '<details class="scenario-guide" open>'
        "<summary>电信网络诈骗的定义与常见类型</summary>"
        "<p>有人为了非法占有他人财物，利用电话、短信或互联网等渠道，在不与对方见面的情况下骗取钱财，这就是电信网络诈骗。</p>"
        "<p>公安部公布的高发类型包括刷单返利、虚假购物服务、虚假网络投资理财、冒充电商物流客服和网络游戏虚假交易等。</p></details>"
    )
    with gr.Row(elem_id="interview"):
        if guided:
            with gr.Column(elem_id="dialogue", min_width=0):
                gr.HTML(guide, container=False, padding=False)
                gr.HTML(transcript([*history, pending] if pending else history),
                        elem_id="chat-history", container=False, padding=False)
                sent = gr.HTML(bubble_body("你", ""), elem_id="outgoing-turn",
                               container=False, padding=False)
                waiting = automatic
                reply = gr.HTML(bubble_body("研究助手", "思考中…" if waiting else "", waiting=waiting),
                                elem_id="reply-turn", container=False, padding=False)
        else:
            with gr.Column(elem_id="writing-area", min_width=0):
                gr.HTML(guide, container=False, padding=False)
                draw_writing(s, history, cursor, store)
        gr.HTML(conversation_progress(history, guided), elem_id="conversation-progress",
                container=False, padding=False)

    if finished:
        label = "继续" if next_stage == "risk" else "进入下一情境"
        gr.Button(("阅读完毕，" if guided else "") + label, variant="primary", elem_id="finish-scenario").click(
            lambda: save(s, next_stage, event=Event("scenario_finished", {"next_stage": next_stage}),
                         scenarios=[*scenarios, history], current_dialogue=[],
                         dialogue_version=DIALOGUE_VERSION if guided else INDEPENDENT_VERSION),
            None, cursor, **EVENT,
        )
        return
    if not guided:
        return
    with gr.Column(elem_id="composer", min_width=0):
        feedback = gr.HTML("", elem_id="answer-feedback", container=False, padding=False)
        entry = gr.Textbox(
            label="你的回答", show_label=False, container=False,
            key=("entry", number, s.revision),
            lines=1, max_lines=4,
            interactive=not automatic, visible=not awaiting_summary,
            placeholder="写下你的回答，或向助手提问…",
            elem_id="scenario-input",
        )
        with gr.Row(elem_classes="compose-actions"):
            entry_counter(guided=True, visible=not awaiting_summary)
            if can_reply:
                ask = gr.Button(
                    "提问", variant="secondary", min_width=0, scale=0,
                    key=("ask", number, s.revision), elem_id="ask-help",
                )
            if awaiting_summary:
                action, retry_id = "重新生成小结", "retry-summary"
            elif history:
                action, retry_id = "重新生成回复", "retry-reply"
            else:
                action, retry_id = "重新生成开场", "retry-opening"
            send = gr.Button(
                action if automatic else "发送", variant="primary", visible=not automatic,
                key=("send", number, s.revision), min_width=0, scale=0,
                elem_id=retry_id if automatic else "send",
            )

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

    def respond(text, asking=False, retry=False):
        latest = store.get(s.id)
        if latest.revision != s.revision:
            yield ((latest.id, latest.revision), gr.skip(), gr.skip(), gr.skip(),
                   gr.skip(), gr.update(active=False), gr.skip())
            return
        if not automatic:
            attempt = begin_attempt(store, s, text, asking=asking)
        yield (gr.skip(), bubble_body("你", "" if automatic else text),
               bubble_body("情境小结" if awaiting_summary else "研究助手", "思考中…", waiting=True),
               gr.update(value="", interactive=False), gr.update(interactive=False),
               gr.update(active=False), "")
        try:
            if not automatic:
                # The new revision starts generation from the saved input, also after a reload.
                latest = check_attempt(store, s, attempt)
            else:
                first_paint = None
                for text_so_far in generate_reply(store, s, efficacy_level, demographics, retry=retry):
                    # Keep the first delta visible for one Gradio queue poll.
                    if first_paint is None:
                        first_paint = monotonic()
                    elif first_paint:
                        sleep(max(0, 0.065 - (monotonic() - first_paint)))
                        first_paint = 0
                    speaker = "情境小结" if awaiting_summary else "研究助手"
                    yield (gr.skip(), gr.skip(), bubble_body(speaker, text_so_far),
                           gr.skip(), gr.skip(), gr.skip(), gr.skip())
                latest = store.get(s.id)
        except StaleSession:
            latest = store.get(s.id)
        except DialogueError as exc:
            yield (gr.skip(), bubble_body("你", ""), bubble_body("研究助手", ""),
                   gr.update(value=text, interactive=not automatic),
                   gr.update(visible=True, interactive=True), gr.skip(), notice(exc))
            return
        yield ((latest.id, latest.revision), gr.skip(), gr.skip(),
               gr.update(value="", interactive=False), gr.update(interactive=False),
               gr.skip(), "")

    outputs = [cursor, sent, reply, entry, send, timer, feedback]
    events = dict(concurrency_id=s.id, concurrency_limit=1, **EVENT)
    if can_reply:
        send.click(respond, entry, outputs, js=SEND_FEEDBACK, **events)

        def ask_assistant(text):
            yield from respond(text, asking=True)

        ask.click(ask_assistant, entry, outputs, js=SEND_FEEDBACK, **events)
    if automatic:
        def retry_generation(text):
            yield from respond(text, retry=True)

        send.click(retry_generation, entry, outputs, **events)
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
