"""Personal writing defaults and safe, server-derived gateway status."""

import json
import os
from http.client import HTTPConnection
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import Field, StrictBool

from office_flow.metrics import runtime

from . import workspace as ws


class Blank(ws.Input):
    title: str = Field(min_length=1, max_length=120, pattern=r'^[^\x00-\x1f]+$')
    department: str = Field(min_length=1, max_length=100, pattern=r'^[^\x00-\x1f]+$')
    period: str = Field(pattern=r'^[1-9]\d{3}(Q[1-4]|-(0[1-9]|1[0-2]))?$')


class Preferences(ws.Input):
    lead: StrictBool = False
    concise: StrictBool = False
    owner: StrictBool = False
    tone: Literal['default', 'formal', 'plain'] = 'default'
    note: str = Field(default='', max_length=200, pattern=r'^[^\x00-\x1f<>]+$|^$')
    version: int = Field(default=0, ge=0, strict=True)


def setup(store):
    with store.connection(write=True) as db:
        db.execute(
            'CREATE TABLE IF NOT EXISTS writing_preferences (owner TEXT PRIMARY KEY, version INTEGER NOT NULL, settings TEXT NOT NULL)'
        )


def preferences(db):
    row = db.execute('SELECT version,settings FROM writing_preferences WHERE owner=actor()').fetchone()
    return Preferences(**json.loads(row['settings']), version=row['version']) if row else Preferences()


def phrases(prefs):
    lines = []
    if prefs.lead:
        lines.append('先写结论，再说明依据。')
    if prefs.concise:
        lines.append('只写有依据的具体事项，省略口号和套话。')
    if prefs.owner:
        lines.append('建议尽量说明负责岗位，未指定的责任人须标为待确认。')
    if prefs.tone == 'formal':
        lines.append('使用正式、克制的汇报语气。')
    if prefs.tone == 'plain':
        lines.append('用短句和日常用语，便于同事阅读。')
    if prefs.note:
        lines.append(prefs.note)
    return lines


def inference():
    port = int(os.getenv('OFFICE_PORT', '18799'))
    root = Path(os.getenv('OFFICE_TEAM_DIR', '.runtime/team'))
    info = runtime(root, port)
    available = False
    if (root / 'token').is_file():
        conn = HTTPConnection('127.0.0.1', port, timeout=0.65)
        try:
            conn.request('GET', '/readyz')
            available = conn.getresponse().status == 200
        except OSError:
            pass
        finally:
            conn.close()
    name = {'online': '在线模型', 'ollama': '本机 Ollama', 'unknown': '模型来源未确认'}[info['provider']]
    label = f'{name} · {info["model"]}' if info['model'] else name
    return dict(info, available=available, label=label if available else '未检测到可用网关')


def router(store):
    api = APIRouter(prefix='/api')

    @api.get('/inference')
    def backend():
        return inference()

    @api.post('/reports/blank')
    def blank(data: Blank):
        with store.connection(write=True) as db:
            return ws.insert_doc(
                db,
                data.title,
                data.department,
                data.period,
                {},
                [{'key': 'body', 'heading': '正文', 'text': ''}],
            )

    @api.get('/writing-preferences')
    def read():
        with store.connection() as db:
            prefs = preferences(db)
            return {**prefs.model_dump(), 'phrases': phrases(prefs)}

    @api.put('/writing-preferences')
    def save(data: Preferences):
        with store.connection(write=True) as db:
            ws.require(preferences(db).version == data.version, '偏好已在别处更新，请重新打开核对。', 409)
            settings = data.model_dump(exclude={'version'}, exclude_defaults=True)
            db.execute(
                """INSERT INTO writing_preferences VALUES(actor(),?,?)
                          ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings,version=excluded.version""",
                (data.version + 1, ws.dump(settings)),
            )
            return {'version': data.version + 1, 'phrases': phrases(data)}

    return api
