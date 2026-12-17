"""Run locally with `python -m office_api.main` (one process per data directory)."""

import os
import re
import threading
import unicodedata
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .store import Store

ROOT = Path(__file__).resolve().parents[1]
AGENTS = {"manager", "planner", "data", "writer", "checker"}
Runner = Callable[[str, str, str, Path, Callable[[str, str], None]], str]


class RequestTask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=2000)


def identify(prompt: str) -> str:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", prompt))
    tech, admin = "技术部" in text, "行政部" in text
    if tech == admin or "\x00" in text:
        raise HTTPException(422, "请明确指定一个部门（技术部或行政部）。")
    years = re.findall(r"(?<!\d)(\d{4})(?=年|[Qq])", text)
    quarters = re.findall(r"(?:第?([一二三四\d]+)季度|[Qq](\d+))", text)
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

    def emit(agent: str, message: str):
        if agent not in AGENTS:
            raise ValueError("unknown agent")
        # Never stream provider credentials from diagnostic messages into the UI.
        for name in ("OFFICE_API_KEY", "OPENCLAW_GATEWAY_TOKEN"):
            if secret := os.getenv(name):
                message = message.replace(secret, "[已隐藏]")
        message = re.sub(r"(?i)(?:bearer\s+|sk-)[\w.\-+/=]+", "[已隐藏]", message)
        store.emit(task_id, agent, message[:2000])

    try:
        if runner is None:
            from office_flow import run_task

            runner = run_task
        directory.mkdir()
        markdown = runner(task_id, task["scenario"], task["prompt"], directory, emit)
        if not isinstance(markdown, str) or not markdown.strip():
            raise ValueError("missing markdown")
        check_file(directory, "report.md")
        if task["scenario"] == "tech":
            check_file(directory, "report.pdf")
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
) -> FastAPI:
    store = Store(
        Path(data_dir or os.getenv("OFFICE_API_DIR") or ROOT / ".runtime/api")
    )
    wake = threading.Event()
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            wake.wait()
            wake.clear()
            while not stop.is_set() and (task := store.claim()):
                execute(store, task, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.start()
        stop.clear()
        thread = threading.Thread(target=worker, name="office-worker", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            thread.join()

    app = FastAPI(title="办公汇报任务服务", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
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
        return FileResponse(
            path,
            media_type=media,
            filename=name,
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
