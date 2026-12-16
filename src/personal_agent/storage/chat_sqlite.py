"""Conversation persistence, separate from Harness task persistence."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

from ..errors import Conflict


def now():
    return datetime.now(timezone.utc).isoformat()


class SQLiteChatStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    active_message_id TEXT
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    role TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, request_id TEXT NOT NULL, run_id TEXT,
                    UNIQUE(conversation_id, request_id, role)
                );
            """)

            columns = {row["name"] for row in db.execute("PRAGMA table_info(conversations)")}
            if "mode" not in columns:
                db.execute("ALTER TABLE conversations ADD COLUMN mode TEXT NOT NULL DEFAULT 'chat'")
            if "brief" not in columns:
                db.execute("ALTER TABLE conversations ADD COLUMN brief TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_conversation(self, mode='chat', brief='', title='新会话'):
        identifier, timestamp = uuid4().hex, now()
        with self.connection() as db:
            db.execute("INSERT INTO conversations(id,title,created_at,updated_at,mode,brief) VALUES (?,?,?,?,?,?)",
                       (identifier, title, timestamp, timestamp, mode, brief))
        return self.conversation(identifier)

    def list_conversations(self):
        with self.connection() as db:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC, id").fetchall()
        return [dict(row) for row in rows]

    def conversation(self, conversation_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if row is None:
                raise KeyError(conversation_id)
            messages = db.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? ORDER BY seq", (conversation_id,),
            ).fetchall()
        return dict(row, messages=[dict(message) for message in messages])

    def enqueue(self, conversation_id, content, request_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if conversation is None:
                raise KeyError(conversation_id)
            existing = db.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? AND request_id=? AND role='user'",
                (conversation_id, request_id),
            ).fetchone()
            if existing:
                if existing["content"] != content:
                    raise Conflict("请求编号已用于另一条消息")
                reply = db.execute(
                    "SELECT id FROM chat_messages WHERE conversation_id=? AND request_id=? AND role='assistant'",
                    (conversation_id, request_id),
                ).fetchone()
                return reply["id"], False
            if conversation["active_message_id"]:
                raise Conflict("当前会话正在回复，请先停止或等待完成")
            assistant_id, timestamp = uuid4().hex, now()
            for role, text, status, identifier in (
                ("user", content, "completed", uuid4().hex),
                ("assistant", "", "queued", assistant_id),
            ):
                db.execute(
                    "INSERT INTO chat_messages(id,conversation_id,role,content,status,created_at,request_id) VALUES (?,?,?,?,?,?,?)",
                    (identifier, conversation_id, role, text, status, timestamp, request_id),
                )
            first = db.execute("SELECT COUNT(*) FROM chat_messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0] == 2
            title = content.replace("\n", " ")[:36] if first and conversation["title"] == "新会话" else conversation["title"]
            db.execute("UPDATE conversations SET title=?, updated_at=?, active_message_id=? WHERE id=?",
                       (title, timestamp, assistant_id, conversation_id))
        return assistant_id, True

    def attach_run(self, message_id, run_id):
        with self.connection() as db:
            db.execute("UPDATE chat_messages SET run_id=?, status='running' WHERE id=? AND status='queued'",
                       (run_id, message_id))

    def finish(self, message_id, status, content):
        with self.connection() as db:
            db.execute("UPDATE chat_messages SET status=?, content=? WHERE id=? AND status IN ('queued','running')",
                       (status, content, message_id))
            db.execute("UPDATE conversations SET active_message_id=NULL, updated_at=? WHERE active_message_id=?",
                       (now(), message_id))

    def interrupt_pending(self):
        with self.connection() as db:
            db.execute("UPDATE chat_messages SET status='interrupted', content='服务曾中断，这条回复没有自动重试。已保存成果保留，请先核对作品和未完成操作，再决定是否发送新指令。' WHERE status IN ('queued','running')")
            db.execute("UPDATE conversations SET active_message_id=NULL WHERE active_message_id IS NOT NULL")
