"""Password-protected, read-only researcher views mounted beside the study."""
import json
import secrets
from collections import deque
from pathlib import Path
from time import monotonic
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from jinja2 import Environment, FileSystemLoader
from starlette.routing import Mount, Route

import admin_data
from settings import admin_password
from storage import CONDITION_LABELS

STATUS = {"complete": "已完成", "active": "未完成", "declined": "未同意"}
EVENTS = {
    "session_started": "进入实验", "session_resumed": "恢复会话", "consent": "知情选择",
    "page_entered": "进入页面", "survey_submitted": "提交问卷", "survey_rejected": "问卷退回",
    "answer_submitted": "提交内容", "answer_validated": "作答判定", "validation_failed": "判定失败",
    "step_started": "进入阶段", "step_completed": "完成阶段",
    "ai_requested": "请求 AI", "ai_completed": "AI 回复", "ai_failed": "生成失败",
    "scenario_finished": "完成情境", "tour_opened": "打开导览", "tour_replayed": "重看导览",
    "tour_skipped": "跳过导览", "tour_completed": "完成导览",
    "submission_superseded": "重复提交", "ai_superseded": "回复未采用",
}
OUTCOMES = {"accept": "通过", "continue": "继续追问", "revise": "退回修改", "duplicate": "情境重复",
            "assist": "求助", "clarify": "澄清"}
COOKIE = "optbias_researcher"
TTL = 8 * 3600


def duration(seconds):
    if seconds is None:
        return "—"
    mins, secs = divmod(round(seconds), 60)
    return f"{mins} 分 {secs:02} 秒"


def stage_name(stage):
    if stage in STATUS:
        return STATUS[stage]
    if stage.startswith(("pre/", "post/")):
        return "前测" if stage.startswith("pre/") else "后测"
    return {"task": "情境任务", "risk": "风险判断", "consent": "待同意"}.get(stage, stage)


def transcript(data):
    scenes = list(data.get("scenarios", []))
    current = list(data.get("current_dialogue", []))
    if data.get("pending_help"):
        current.append(data["pending_help"])
    if current:
        scenes.append(current)
    for scene in scenes:
        turns = []
        for message in scene:
            turns.append(message)
            for exchange in message.get("support", []):
                turns.extend(exchange)
        yield turns


def describe(event):
    p = event["payload"]
    if event["event_type"] in ("step_started", "step_completed"):
        return {1: "描述情境", 2: "判断依据", 3: "可能行动"}.get(event["step"], "")
    if event["event_type"] == "consent":
        return "同意" if p.get("agreed") else "拒绝"
    if event["event_type"] == "answer_validated":
        return " · ".join(filter(None, (OUTCOMES.get(p.get("outcome")), p.get("feedback"))))
    if event["event_type"] == "ai_requested":
        return "重新生成" if p.get("retry") else p.get("kind")
    return p.get("content") or p.get("feedback") or event["page"]


templates = Environment(loader=FileSystemLoader(Path(__file__).parent / "ui" / "admin"),
                        autoescape=True, trim_blocks=True, lstrip_blocks=True)
templates.filters.update(duration=duration, stage=stage_name,
                         stamp=lambda t: (t or "").replace("T", " ")[:19],
                         pretty=lambda v: json.dumps(v, ensure_ascii=False, indent=2))
templates.globals.update(groups=CONDITION_LABELS, statuses=STATUS, events=EVENTS, describe=describe)


def render(view, status=200, **values):
    return HTMLResponse(templates.get_template(view + ".html").render(**values), status_code=status)


def admin_routes(directory, default_db):
    directory = Path(directory)
    dashboard = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    sessions = {}
    failures = {}
    password = admin_password()

    @dashboard.middleware("http")
    async def access(request, call_next):
        now = monotonic()
        token = request.cookies.get(COOKIE)
        relative = request.scope["path"].removeprefix(request.scope["root_path"]) or "/"
        origin = request.headers.get("origin")
        if (origin and origin != f"{request.url.scheme}://{request.url.netloc}") or (
            request.method == "POST" and request.headers.get("sec-fetch-site") == "cross-site"
        ):
            response = HTMLResponse("请求来源不匹配", 403)
        elif relative != "/login" and sessions.get(token, 0) <= now:
            if relative == "/" and request.method == "GET":
                response = render("login", configured=bool(password))
            else:
                response = HTMLResponse("请先登录研究后台。", 401)
        else:
            response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    @dashboard.post("/login")
    async def login(request: Request):
        if not password:
            return render("login", 503, configured=False)
        peer = request.client.host if request.client else ""
        recent = failures.setdefault(peer, deque())
        now = monotonic()
        while recent and recent[0] < now - 60:
            recent.popleft()
        if len(recent) >= 8:
            return render("login", 429, configured=True, error="尝试次数较多，请稍后再试。")
        form = await request.form()
        entered = form.get("password", "")
        if not isinstance(entered, str) or not secrets.compare_digest(entered.encode(), password.encode()):
            recent.append(now)
            return render("login", 401, configured=True, error="密码不正确，请重新输入。")
        failures.pop(peer, None)
        for key, expiry in list(sessions.items()):
            if expiry <= now or key == request.cookies.get(COOKIE):
                sessions.pop(key, None)
        token = secrets.token_urlsafe(32)
        sessions[token] = now + TTL
        response = RedirectResponse("./", 303)
        response.set_cookie(COOKIE, token, max_age=TTL, path=request.scope["root_path"] + "/",
                            httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @dashboard.post("/logout")
    async def logout(request: Request):
        sessions.pop(request.cookies.get(COOKIE), None)
        response = RedirectResponse("./", 303)
        response.delete_cookie(COOKIE, path=request.scope["root_path"] + "/")
        return response

    def filters(db, group, status):
        if db not in ("test", "study") or (group and group not in CONDITION_LABELS) or (status and status not in STATUS):
            raise HTTPException(400, "筛选条件无效")
        return directory / (db + ".sqlite3")

    @dashboard.get("/")
    def index(db: str = default_db, group: str = "", status: str = "", code: str = "",
              page: int = 1, session: str = "", tab: str = "dialogue"):
        path = filters(db, group, status)
        params = dict(db=db, group=group, status=status, code=code.strip(), page=max(1, page))

        def query(**updates):
            return "?" + urlencode({k: v for k, v in {**params, **updates}.items() if v})

        if session:
            record = admin_data.detail(path, session)
            if record is None:
                return render("missing", 404, db=db)
            return render("detail", db=db, record=record, tab=tab, query=query,
                          scenes=list(transcript(record["data"])), sections=admin_data.questionnaire(record))
        result = admin_data.overview(path, group, status, params["code"], params["page"])
        return render("dashboard", db=db, result=result, query=query, filters=params)

    @dashboard.get("/export/{fmt}")
    def export(fmt: str, db: str, group: str = "", status: str = "", code: str = "", session: str = ""):
        path = filters(db, group, status)
        if fmt not in ("json", "csv"):
            raise HTTPException(404)
        media = "text/csv" if fmt == "csv" else "application/json"
        return StreamingResponse(admin_data.export_chunks(path, fmt, group, status, code.strip(), session),
                                 media_type=media, headers={
                                     "Content-Disposition": f'attachment; filename="optbias-{db}.{fmt}"'})

    async def slash(request):
        return RedirectResponse("admin/" + ("?" + request.url.query if request.url.query else ""))

    return [Route("/admin", slash), Mount("/admin", app=dashboard)]
