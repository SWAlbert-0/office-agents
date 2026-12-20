"""Recover an exact local Ollama recipient reply when the sender damaged its envelope.

Only look at the two real sessions for the *current attempt* in this project's
controlled workspace. This never authorizes an incomplete or unverified reply.
"""

import json
import sqlite3
from contextlib import closing


def _messages(root, role, key):
    db = root / 'agents' / role / 'agent/openclaw-agent.sqlite'
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as conn:
        sessions = conn.execute(
            'SELECT session_id FROM session_windows WHERE session_key=? LIMIT 2', (key,)
        ).fetchall()
        if len(sessions) != 1:
            return []
        rows = conn.execute(
            """SELECT seq,message_role,event_json,event_zstd,event_utf8_bytes FROM transcript_events
                              WHERE session_id=? AND message_role IN ('assistant','toolResult') ORDER BY seq LIMIT 81""",
            (sessions[0][0],),
        ).fetchall()
    if len(rows) > 80:
        return []
    messages = []
    for seq, kind, raw, blob, size in rows:
        if not raw and blob:
            from .frames import unpack

            raw = unpack(blob, size)
        messages.append((seq, kind, json.loads(raw)['message']))
    return messages


def _items(rows, name):
    for seq, kind, msg in rows:
        if kind != 'assistant' or msg.get('provider') != 'ollama' or not isinstance(msg.get('model'), str):
            continue
        run = msg.get('__openclaw', {}).get('runId')
        for item in msg.get('content', []):
            if item.get('type') == 'toolCall' and item.get('name') == name and item.get('id'):
                yield seq, run, item


def exact_reply(root, sender, target, step):
    """Verify one send, its native result and a matching receiver read + final message."""
    try:
        destination = f'agent:{target}:office-{step}'
        outgoing = _messages(root, sender, f'agent:{sender}:office-{step}')
        (sent,) = list(_items(outgoing, 'sessions_send'))
        if sent[2]['arguments']['sessionKey'] != destination:
            return None
        (result,) = [
            msg
            for seq, kind, msg in outgoing
            if kind == 'toolResult'
            and seq > sent[0]
            and msg.get('toolCallId') == sent[2]['id']
            and msg.get('toolName') == 'sessions_send'
            and msg.get('isError') is False
        ]
        details = result['details']
        if details['status'] != 'ok' or details['sessionKey'] != destination or not details.get('runId'):
            return None
        run = details['runId']
        incoming = _messages(root, target, destination)
        (read,) = [
            (seq, item)
            for seq, rid, item in _items(incoming, 'read')
            if rid == run
            and (item['arguments'].get('path') or item['arguments'].get('file_path')) == f'inbox/{step}.json'
        ]
        (done,) = [
            seq
            for seq, kind, msg in incoming
            if kind == 'toolResult'
            and seq > read[0]
            and msg.get('toolCallId') == read[1]['id']
            and msg.get('toolName') == 'read'
            and msg.get('isError') is False
        ]
        (reply,) = [
            msg
            for seq, kind, msg in incoming
            if kind == 'assistant'
            and seq > done
            and msg.get('stopReason') == 'stop'
            and msg.get('provider') == 'ollama'
            and isinstance(msg.get('model'), str)
            and msg.get('__openclaw', {}).get('runId') == run
        ]
        (text,) = [item['text'] for item in reply['content'] if item.get('type') == 'text']
        if text == details['reply'] and isinstance(text, str):
            return text
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    return None
