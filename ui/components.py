"""Shared survey components and Gradio event settings."""

from datetime import datetime, timezone
from html import escape

import gradio as gr

import measures as m
from dialogue import SCENARIO_COUNT

GRADIO_6 = int(gr.__version__.split(".")[0]) >= 6
EVENT = {"api_visibility": "private"} if GRADIO_6 else {"api_name": False}
EVENT["show_progress"] = "hidden"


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
        '<table class="rating-matrix"><thead><tr><th scope="col">陈述</th>'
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


def page_header(session, title, subtitle="", *, chat_tour=False):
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
        + ('<button id="tour-replay" type="button" aria-haspopup="dialog">操作指引</button>' if chat_tour else "")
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


RISK_VALUES = """() => [JSON.stringify(Object.fromEntries(
    Array.from(document.querySelectorAll('.risk-rating input'), el => [el.dataset.key, el.dataset.answer ?? ''])
))]"""

SESSION_JS = """() => {
    const condition = ALLOW_SELECTION ? new URLSearchParams(location.search).get('condition') || '' : '';
    const key = 'optbias/DB_NAME' + (condition ? '/' + condition : '');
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
    return [token, device, condition];
}"""
