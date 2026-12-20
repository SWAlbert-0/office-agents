"""Run locally with `python -m office_api.main` (one process per data directory)."""

import json
import os
import re
import threading
import unicodedata
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from office_flow import ExportError, ReportError, run_task
from office_flow.gateway import HandoffError
from office_flow.revision import suggest

from . import (
    accounts,
    activity,
    authoring,
    continuation,
    feeds,
    knowledge,
    providers,
    recovery,
    reviews,
    schedules,
    workspace,
    writing,
)
from .identity import as_actor
from .store import Store

ROOT = Path(__file__).resolve().parents[1]
AGENTS = {"manager", "planner", "data", "writer", "checker"}
Runner = Callable[[str, str, str, Path, Callable[[str, str], None]], str]


class ContinueTask(BaseModel):
    model_config = ConfigDict(extra='forbid')
    consent: bool = Field(strict=True)


class RequestTask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=2000)


def identify(prompt: str) -> str:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", prompt))
    tech, admin = "技术部" in text, "行政部" in text
    if tech == admin or "\x00" in text:
        raise HTTPException(422, "请明确指定一个部门（技术部或行政部）。")
    digits = str.maketrans('〇零一二三四五六七八九', '00123456789')
    text = re.sub(r'[二〇零一三四五六七八九]{4}(?=年)', lambda m: m[0].translate(digits), text)
    years = re.findall(r'(?<!\d)(\d{4})(?=年|[Qq]|[-./]\d)', text)
    quarters = re.findall(r'(?:第?([一二三四五六七八九十\d]+)季度|[Qq](\d+))', text)
    # A writing preference may mention a month in the selected quarter or next quarter's plan.
    months = re.findall(r'([一二三四五六七八九十\d]+)月', text)
    valid_months = ('4', '5', '6') if tech else ('1', '2', '3')
    relative = re.search(r'(?:上|下|本|这|前一|上一|下一)个?季度', text)
    if (
        (not quarters and (relative or months))
        or re.search(r'去年|明年', text)
        or any(m.translate(digits).lstrip('0') not in valid_months for m in months)
        or re.search(r'[上下]半年|\d{4}[-./]\d|[\d一二三四五六七八九十]月?(?:至|到|[-~—])[\d一二三四五六七八九十]+月', text)
    ):
        raise HTTPException(422, '当前仅支持完整季度。请选择 2026 年第二季度技术部或第一季度行政部，去掉其他时间范围。')
    formats = re.sub(r'(?:读取|根据|参考|使用|来自)(?:原始|源)?(?:word|docx?|excel|xlsx?)(?:文件|资料|表格|数据)?', '', text, flags=re.IGNORECASE)
    if re.search(r'(?<![a-z])(?:word|docx?|excel|xlsx?)(?![a-z])', formats, re.IGNORECASE):
        raise HTTPException(422, '示例季报不直接导出 Word 或 Excel。需要 Word 时请先生成报告，再通过“编辑副本”导出。')
    no_pdf = r'(?:不需要|无需|不要|不必|不)(?:导出|生成|提供|包含|输出)?(?:为)?pdf'
    if admin and 'pdf' in re.sub(no_pdf, '', text.lower()):
        raise HTTPException(422, '行政部目前仅导出 Markdown。请移除 PDF 要求，或选择技术部季报。')
    if tech and re.search(no_pdf, text, re.IGNORECASE):
        raise HTTPException(422, '技术部会同时生成 Markdown 和 PDF。请移除不生成 PDF 的要求，完成后可只下载 Markdown。')
    allowed = ("二", "2") if tech else ("一", "1")
    if any(y != "2026" for y in years) or any(
        (a or b) not in allowed for a, b in quarters
    ):
        raise HTTPException(422, "仅支持 2026 年第二季度技术部或第一季度行政部汇报。")
    return "tech" if tech else "admin"


def check_file(directory: Path, name: str) -> Path:
    path = directory / name
    # The caller supplies an allowlisted filename. Reject symlinks, junctions,
    # directories and hard links even if the workflow created them by accident.
    if (
        path.resolve(strict=True) != path
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or not path.stat().st_size
    ):
        raise ValueError("invalid report")
    return path


def execute(store: Store, task, runner: Runner | None):
    task_id = task["id"]
    directory = store.root / task_id

    def emit(agent: str, message: str, **details):
        if agent not in AGENTS:
            raise ValueError("unknown agent")
        # Never stream provider credentials from diagnostic messages into the UI.
        for name in ("OFFICE_API_KEY", "OPENCLAW_GATEWAY_TOKEN"):
            if secret := os.getenv(name):
                message = message.replace(secret, "[已隐藏]")
        message = re.sub(r"(?i)(?:bearer\s+|sk-)[\w.\-+/=]+", "[已隐藏]", message)
        store.emit(task_id, agent, message[:2000], **details)

    try:
        if task['scenario'] == 'author':
            authoring.execute(store, task_id, emit)
            return
        if task['scenario'] == 'studio':
            with store.connection() as db:
                doc = workspace.document(db, task['doc_id'], task['base'])
            selection = json.loads(task['selection']) if task['selection'] else None
            suggestion = suggest(task_id, doc, task['section'], task['prompt'], emit, selection=selection,
                                 gateway=continuation.SavedGateway(store, task, emit))
            store.finish(task_id, markdown=suggestion)
            return
        directory.mkdir()
        args = (task_id, task['scenario'], task['prompt'], directory, emit)
        markdown = (run_task(*args, progress=emit, gateway=continuation.SavedGateway(store, task, emit))
                    if runner is None else runner(*args))
        if not isinstance(markdown, str) or not markdown.strip():
            raise ValueError("missing markdown")
        check_file(directory, "report.md")
        if task["scenario"] == "tech":
            check_file(directory, "report.pdf")
    except ReportError as exc:
        store.finish(task_id, error=str(exc), keep_steps=isinstance(exc, ExportError))
    except HandoffError as exc:
        keep = exc.category not in ('reason', 'rejected', 'checkpoint', 'mismatch')
        store.finish(task_id, error='未能取得有效的协作回复。' + exc.explanation, keep_steps=keep)
    except Exception:  # noqa: BLE001 - failures in one workflow must not stop the queue
        # Raw exceptions may contain upstream responses, paths or API keys.
        store.finish(
            task_id, error="汇报生成失败，请检查模型配置、输入数据及导出环境后重试。"
        )
    else:
        store.finish(task_id, markdown=markdown)


def create_app(
    runner: Runner | None = None,
    data_dir: Path | None = None,
    web_dir: Path | None = None,
    *, team: bool | None = None,
) -> FastAPI:
    directory = Path(data_dir or os.getenv('OFFICE_API_DIR') or ROOT / '.runtime/api')
    if team is None:
        mode = os.getenv('OFFICE_MODE') or 'auto'
        if mode not in {'team', 'personal', 'auto'}:
            raise ValueError('OFFICE_MODE 必须为 team、personal 或 auto。')
        team = mode == 'team' or (mode == 'auto' and (directory / 'team-space.sqlite3').exists())
    store = Store(directory, team=team)
    wake = threading.Event()
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            wake.wait()
            wake.clear()
            while not stop.is_set() and (task := store.claim()):
                with as_actor(task['owner']):
                    execute(store, task, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.start()
        workspace.setup(store)
        authoring.setup(store)
        knowledge.setup(store)
        writing.setup(store)
        if store.team:
            accounts.setup(store)
            reviews.setup(store)
        recovery.setup(store)
        feeds.setup(store)
        schedules.setup(store)
        stop.clear()
        thread = threading.Thread(target=worker, name="office-worker", daemon=True)
        scheduler = threading.Thread(target=schedules.worker, args=(store, stop), name='office-calendar', daemon=True)
        thread.start()
        scheduler.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            thread.join()
            scheduler.join()

    app = FastAPI(title='办公汇报任务服务', lifespan=lifespan, dependencies=[Depends(accounts.guard(store))])

    @app.middleware('http')
    async def privacy(request, call_next):
        response = await call_next(request)
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        if request.url.path.startswith('/api/') or store.team:
            response.headers['Cache-Control'] = 'no-store'
        return response

    app.include_router(accounts.router(store))
    app.include_router(activity.router(store))
    app.include_router(recovery.router(store))
    app.include_router(writing.router(store))
    if store.team:
        app.include_router(reviews.router(store))
    app.include_router(workspace.router(store, wake))
    app.include_router(authoring.router(store, wake))
    app.include_router(knowledge.router(store))
    app.include_router(providers.router(store))
    app.include_router(feeds.router(store))
    app.include_router(schedules.router(store))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if request.url.path != '/api/tasks':
            return JSONResponse({'detail': '请检查输入内容、统计期间和章节长度。'}, status_code=422)
        return JSONResponse(
            {"detail": "请仅提供 prompt 字段，内容为 1 至 2000 字的汇报需求。"},
            status_code=422,
        )

    @app.get("/api/tasks")
    def tasks():
        return store.tasks()

    @app.post("/api/tasks", status_code=202)
    def submit(payload: RequestTask):
        task = store.submit(payload.prompt, identify(payload.prompt))
        wake.set()
        return task

    @app.get("/api/tasks/{task_id}")
    def detail(task_id: str):
        rows = store.tasks(task_id)
        if not rows:
            raise HTTPException(404, "任务不存在。")
        return rows[0]

    @app.post('/api/tasks/{task_id}/resume', status_code=202)
    def continue_interrupted(task_id: str, payload: ContinueTask):
        if not payload.consent:
            raise HTTPException(422, '请先核对本次继续处理的范围和费用。')
        child = continuation.resume(store, task_id)
        wake.set()
        return detail(child)

    @app.get("/api/tasks/{task_id}/files/{name}")
    def download(task_id: str, name: str):
        task = detail(task_id)
        if name not in {f"report.{ext}" for ext in task.get("files", {})}:
            raise HTTPException(404, "文件不存在。")
        try:
            path = check_file(store.root / task["id"], name)
        except (OSError, ValueError, RuntimeError):
            raise HTTPException(404, "文件不存在。") from None
        media = "application/pdf" if name == "report.pdf" else "text/markdown"
        label = '技术部_2026Q2' if task['scenario'] == 'tech' else '行政部_2026Q1'
        stamp = re.sub(r'\D', '', task['created_at'][:19])
        return FileResponse(
            path,
            media_type=media,
            filename=f'{label}_工作汇报_{stamp}Z_{task_id[:6]}{path.suffix}',
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    web = Path(web_dir or ROOT / "web")
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
