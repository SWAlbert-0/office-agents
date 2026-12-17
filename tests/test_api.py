import os
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api.store import Store

TECH = "生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF"
ADMIN = "生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown"


def report(task_id, scenario, prompt, output, emit):
    for agent in ("manager", "planner", "data", "writer", "checker"):
        emit(agent, f"{agent} 执行完成")
    markdown = f"# {scenario} 汇报"
    (output / "report.md").write_text(markdown, encoding="utf-8")
    if scenario == "tech":
        (output / "report.pdf").write_bytes(b"%PDF-1.7")
    return markdown


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.web = self.root / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("office web", encoding="utf-8")
        self.data = self.root / "data"

    def client(self, runner=report):
        return TestClient(
            create_app(runner=runner, data_dir=self.data, web_dir=self.web)
        )

    def submit(self, client, prompt):
        response = client.post("/api/tasks", json={"prompt": prompt})
        self.assertEqual(response.status_code, 202)
        task = response.json()
        self.assertEqual(task["prompt"], prompt)
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["events"], [])
        self.assertIsNotNone(datetime.fromisoformat(task["created_at"]).tzinfo)
        return task["id"]

    def wait(self, client, tid, expected="completed"):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = client.get(f"/api/tasks/{tid}")
            self.assertEqual(response.status_code, 200)
            task = response.json()
            if task["status"] in ("failed", "completed"):
                self.assertEqual(task["status"], expected, task)
                return task
            time.sleep(0.02)
        self.fail("Task did not settle")

    def test_static_api_and_both_download_formats(self):
        with self.client() as client:
            self.assertEqual(client.get("/").text, "office web")
            self.assertEqual(client.get("/api/tasks").json(), [])
            self.assertEqual(client.get("/api/tasks/missing").status_code, 404)
            for prompt, scenario in [(TECH, "tech"), (ADMIN, "admin")]:
                tid = self.submit(client, prompt)
                task = self.wait(client, tid)
                self.assertEqual(task["scenario"], scenario)
                self.assertEqual(
                    [e["agent"] for e in task["events"]],
                    ["manager", "planner", "data", "writer", "checker"],
                )
                for event in task["events"]:
                    self.assertIsNotNone(datetime.fromisoformat(event["time"]).tzinfo)
                md = client.get(task["files"]["md"])
                self.assertEqual(md.text, task["markdown"])
                self.assertIn("attachment", md.headers["content-disposition"])
                self.assertEqual(md.headers["x-content-type-options"], "nosniff")
                if scenario == "tech":
                    self.assertTrue(
                        client.get(task["files"]["pdf"]).content.startswith(b"%PDF")
                    )
                else:
                    self.assertNotIn("pdf", task["files"])
                    self.assertEqual(
                        client.get(f"/api/tasks/{tid}/files/report.pdf").status_code,
                        404,
                    )
            self.assertEqual(
                [t["scenario"] for t in client.get("/api/tasks").json()],
                ["admin", "tech"],
            )
        with self.client() as client:
            self.assertEqual(client.get(f"/api/tasks/{tid}").json(), task)
            self.assertEqual(client.get(task["files"]["md"]).text, task["markdown"])

    def test_reject_invalid_prompts(self):
        with self.client() as client:
            for prompt in [
                None,
                1,
                "  ",
                "技术部" * 1000,
                "技术部和行政部",
                "2025年技术部",
                "行政部 Q2",
                "行政部第三季度",
                "技术部2026Q1",
                "销售部工作汇报",
            ]:
                with self.subTest(prompt=str(prompt)[:30]):
                    response = client.post("/api/tasks", json={"prompt": prompt})
                    self.assertEqual(response.status_code, 422)
                    self.assertIsInstance(response.json()["detail"], str)
            self.assertEqual(client.get("/api/tasks").json(), [])

    def test_serial_order_and_live_events(self):
        started, release = threading.Event(), threading.Event()
        calls = []

        def blocked(tid, scenario, prompt, output, emit):
            calls.append(tid)
            if len(calls) == 1:
                emit("manager", "处理中")
                started.set()
                release.wait(5)
            return report(tid, scenario, prompt, output, emit)

        with self.client(blocked) as client:
            first = self.submit(client, TECH)
            try:
                self.assertTrue(started.wait(3))
                second = self.submit(client, ADMIN)
                first_task = client.get(f"/api/tasks/{first}").json()
                self.assertEqual(first_task["status"], "running")
                self.assertEqual(first_task["events"][0]["message"], "处理中")
                self.assertEqual(
                    client.get(f"/api/tasks/{second}").json()["status"], "queued"
                )
                self.assertEqual(calls, [first])
            finally:
                release.set()
            self.wait(client, second)
            self.assertEqual(calls, [first, second])

    def test_interrupted_jobs_are_not_replayed(self):
        store = Store(self.data)
        store.start()
        store.submit(TECH, "tech")
        store.claim()
        store.submit(ADMIN, "admin")
        with (
            patch.dict(os.environ, {"OFFICE_API_DIR": str(self.data)}),
            TestClient(create_app(report, web_dir=self.web)) as client,
        ):
            tasks = client.get("/api/tasks").json()
            self.assertEqual(len(tasks), 2)
            for task in tasks:
                self.assertEqual(task["status"], "failed")
                self.assertIn("中断", task["error"])

    def test_failures_redact_secrets_and_allow_next_job(self):
        def failing(tid, scenario, prompt, output, emit):
            if scenario == "tech":
                emit("manager", "Bearer fake-token private-key")
                raise RuntimeError("secret-payload /path/to/config")
            return report(tid, scenario, prompt, output, emit)

        with (
            patch.dict(os.environ, {"OFFICE_API_KEY": "private-key"}),
            self.client(failing) as client,
        ):
            task = self.wait(client, self.submit(client, TECH), "failed")
            for secret in (
                "fake-token",
                "private-key",
                "secret-payload",
                "/path/to/config",
            ):
                self.assertNotIn(secret, str(task))
            self.assertNotIn("files", task)
            self.wait(client, self.submit(client, ADMIN))

    def test_missing_output_and_unsafe_downloads(self):
        with self.client(lambda *args: "No artifacts") as client:
            self.wait(client, self.submit(client, TECH), "failed")
        with self.client() as client:
            tid = self.submit(client, ADMIN)
            task = self.wait(client, tid)
            directory = self.data / tid
            (directory / "secret.txt").write_text("private")
            for name in [
                "secret.txt",
                "report.pdf",
                "..%2Ftasks.sqlite3",
                "..%5Ctasks.sqlite3",
            ]:
                self.assertEqual(
                    client.get(f"/api/tasks/{tid}/files/{name}").status_code, 404
                )
            link = directory / "report.md"
            link.unlink()
            self.assertEqual(client.get(task["files"]["md"]).status_code, 404)
            link.hardlink_to(directory / "secret.txt")
            self.assertEqual(client.get(task["files"]["md"]).status_code, 404)
