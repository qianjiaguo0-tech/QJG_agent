"""Scoped, versioned writing artifacts. No filesystem paths accepted from models."""
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
import json
import sqlite3
from ...errors import Conflict


class WritingStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS documents(
              project TEXT, name TEXT, revision INTEGER, content TEXT, source TEXT,
              created TEXT, PRIMARY KEY(project,name,revision));
            CREATE TABLE IF NOT EXISTS approvals(
              project TEXT, name TEXT, revision INTEGER, PRIMARY KEY(project,name));
            CREATE TABLE IF NOT EXISTS writing_runs(
              id TEXT PRIMARY KEY, project TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS writing_ops(
              run_id TEXT, operation_id TEXT, fingerprint TEXT, result TEXT,
              PRIMARY KEY(run_id,operation_id));
            """)

        from .memory.store import MemoryStore
        self.memory = MemoryStore(self)
        from .canon import CanonStore
        self.canon = CanonStore(self)

    def review_graph(self, run_id):
        from .graph import review_context
        return review_context(self, run_id)

    def memory_call(self, run_id, operation, tool, args):
        return self.memory.execute(run_id, operation, tool, args)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    def bind(self, run_id, project, objective):
        state = {"objective": objective, "plan": "", "reads": {}, "written": {},
                 "reviews": [], "phase": "ready"}
        with self.connection() as db:
            db.execute("INSERT INTO writing_runs VALUES(?,?,?)",
                       (run_id, project, json.dumps(state, ensure_ascii=False)))

    def state(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM writing_runs WHERE id=?", (run_id,)).fetchone()
        if row is None: raise KeyError(run_id)
        return dict(json.loads(row["payload"]), project=row["project"])

    def update(self, run_id, **changes):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM writing_runs WHERE id=?", (run_id,)).fetchone()
            state = json.loads(row["payload"])
            state.update(changes)
            db.execute("UPDATE writing_runs SET payload=? WHERE id=?",
                       (json.dumps(state, ensure_ascii=False), run_id))

    def list(self, project):
        with self.connection() as db:
            rows = db.execute("""
                SELECT d.name,d.revision,length(d.content) AS chars,
                COALESCE(a.revision,0) AS confirmed_revision
                FROM documents d LEFT JOIN approvals a ON a.project=d.project AND a.name=d.name
                WHERE d.project=? AND d.revision=(SELECT MAX(x.revision) FROM documents x
                WHERE x.project=d.project AND x.name=d.name) ORDER BY d.name
            """, (project,)).fetchall()
        return [dict(row) for row in rows]

    def read(self, project, name, revision=0):
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE project=? AND name=? AND (?=0 OR revision=?) ORDER BY revision DESC LIMIT 1",
                (project, name, revision, revision)).fetchone()
        if row is None: raise KeyError(name)
        return dict(row)

    def versions(self, project, name):
        with self.connection() as db:
            rows=db.execute("SELECT revision,source,created,length(content) AS chars FROM documents WHERE project=? AND name=? ORDER BY revision DESC",(project,name)).fetchall()
        return [dict(row) for row in rows]

    def write(self, run_id, operation_id, name, content, expected):
        fingerprint = json.dumps([name,content,expected], ensure_ascii=False)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            cached=db.execute("SELECT fingerprint,result FROM writing_ops WHERE run_id=? AND operation_id=?",(run_id,operation_id)).fetchone()
            if cached:
                if cached["fingerprint"] != fingerprint: raise Conflict("Operation changed")
                return json.loads(cached["result"])
            row=db.execute("SELECT * FROM writing_runs WHERE id=?",(run_id,)).fetchone()
            if row is None: raise KeyError(run_id)
            project=row["project"]
            state=json.loads(row["payload"])
            current=db.execute("SELECT COALESCE(MAX(revision),0) FROM documents WHERE project=? AND name=?",(project,name)).fetchone()[0]
            if current != expected: raise Conflict("版本已改变，请重新读取")
            if not state["plan"]: raise Conflict("请先保存任务计划")
            if current and state["reads"].get(name) != current: raise Conflict("覆盖前必须读取当前版本")
            revision=current+1
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",
                       (project,name,revision,content,run_id,datetime.now(timezone.utc).isoformat()))
            state["written"][name]=revision
            state["phase"]="writing"
            db.execute("UPDATE writing_runs SET payload=? WHERE id=?",(json.dumps(state,ensure_ascii=False),run_id))
            result={"saved":name,"revision":revision,"status":"draft"}
            db.execute("INSERT INTO writing_ops VALUES(?,?,?,?)",(run_id,operation_id,fingerprint,json.dumps(result)))
        return result

    def confirm(self, project, name, expected):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current=db.execute("SELECT MAX(revision) FROM documents WHERE project=? AND name=?",(project,name)).fetchone()[0]
            if current != expected: raise Conflict("草稿已变化，请重新查看再确认")
            db.execute("INSERT OR REPLACE INTO approvals VALUES(?,?,?)",(project,name,expected))
        return {"confirmed":name,"revision":expected}

    def restore(self, project, name, revision, expected):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current=db.execute("SELECT MAX(revision) FROM documents WHERE project=? AND name=?",(project,name)).fetchone()[0]
            if current != expected: raise Conflict("草稿已变化，请重新查看")
            old=db.execute("SELECT content FROM documents WHERE project=? AND name=? AND revision=?",(project,name,revision)).fetchone()
            if old is None: raise KeyError(name)
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(project,name,current+1,old[0],"user_restore",datetime.now(timezone.utc).isoformat()))
        return {"restored":name,"revision":current+1}

    def directory(self, project):
        docs=self.list(project)
        return {"documents":docs[:40],"total":len(docs),"next_offset":40 if len(docs)>40 else None}

    def latest_task(self, project):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM writing_runs WHERE project=? ORDER BY rowid DESC LIMIT 1", (project,)).fetchone()
        if not row:
            return {}
        task = json.loads(row[0])
        return {key:task[key] for key in ('phase','plan','written') if key in task}

    def workspace(self, project):
        with self.connection() as db:
            rows=db.execute("SELECT id,payload FROM writing_runs WHERE project=? ORDER BY rowid DESC LIMIT 10",(project,)).fetchall()
        return {"canon":self.canon.snapshot(project),"memories":self.memory.items(project),"progress":self.memory.progress(project),"documents":self.list(project),"tasks":[dict(json.loads(row["payload"]),run_id=row["id"]) for row in rows]}

    def interrupt_pending(self):
        with self.connection() as db:
            rows=db.execute("SELECT id,payload FROM writing_runs").fetchall()
            for row in rows:
                state=json.loads(row["payload"])
                if state["phase"] not in {"completed","failed","cancelled","exhausted","interrupted","needs_review","blocked","review_failed"}:
                    state["phase"]="interrupted"
                    db.execute("UPDATE writing_runs SET payload=? WHERE id=?",(json.dumps(state,ensure_ascii=False),row["id"]))
