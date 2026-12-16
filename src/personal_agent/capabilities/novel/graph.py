"""Chapter-bounded projections of accepted facts. No second mutable fact store."""
import json

from .memory.retrieval import page
from .memory.schema import identifier


def validate_edge(fact):
    if "target" in fact and fact["target"] is not None:
        identifier(fact["target"])
        if fact["target"] == fact["entity"]:
            raise ValueError("关系不能指向自身")


def check_transition(old, fact):
    from ...errors import Conflict
    if old and old.get("locked") and (
        old["value"] != fact["value"] or old.get("target") != fact.get("target")
        or ("target" in old) != ("target" in fact)
    ):
        raise Conflict("正式事实已锁定，请先由用户解锁")
    if "target" in fact and fact["target"] is None:
        if not old or not old.get("target"):
            raise Conflict("只能结束已有关系")
    if old and "target" in old and "target" not in fact:
        raise Conflict("关系变更必须指定 target，结束关系请传 null")


def timeline(db, project, chapter):
    versions = dict(db.execute(
        "SELECT name, MAX(revision) FROM documents WHERE project=? GROUP BY name", (project,)))
    tracks = {}
    for rev, payload in db.execute(
            "SELECT revision,payload FROM canon_events WHERE project=? ORDER BY revision", (project,)):
        event = json.loads(payload)
        for fact in event.get("facts", []):
            start = fact["valid_from"]
            if start > chapter:
                continue
            track = tracks.setdefault(fact["id"], [])
            if event.get("type") == "user_lock":
                if track:
                    track[-1]["locked"] = fact["locked"]
                continue
            # A correction within one chapter supersedes the earlier version.
            if track and track[-1]["valid_from"] == start:
                track.pop()
            if track:
                track[-1]["valid_until"] = start
            track.append(dict(fact, valid_until=None, accepted_revision=rev,
                              stale_source=versions.get(fact["source"]) != fact["source_revision"]))
    return tracks


def query(works, project, *, entity, chapter, mode, offset):
    if entity != "*":
        identifier(entity)
    if type(chapter) is not int or chapter < 0 or mode not in ("current", "history"):
        raise ValueError("Invalid graph query")
    with works.connection() as db:
        db.execute("BEGIN")
        revision = works.canon.head(db, project)
        tracks = timeline(db, project, chapter)
    rows = []
    for track in tracks.values():
        for fact in (track if mode == "history" else track[-1:]):
            if entity != "*" and entity not in (fact["entity"], fact.get("target")):
                continue
            if "target" in fact and fact["target"] is None and mode == "current":
                continue
            rows.append(fact)
    rows.sort(key=lambda f: (-f["valid_from"], f["id"]))
    return dict(page(rows, offset), chapter=chapter, canon_revision=revision,
                interval="valid_from 含本章，valid_until 不含该章，null 表示截至查询章未见后续变化")


def review_context(works, run_id):
    state = works.state(run_id)
    cards = state.get("chapter_cards", {})
    chapters = sorted({cards[n]["chapter"] for n in state["written"] if n in cards})
    result = {"by_chapter": {}, "without_card": [n for n in state["written"] if n not in cards]}
    if not chapters:
        return result
    budget = 14000
    with works.connection() as db:
        db.execute("BEGIN")
        tracks = timeline(db, state["project"], chapters[-1])
        for index, chapter in enumerate(chapters):
            rows = []
            for track in tracks.values():
                fact = next((f for f in reversed(track) if f["valid_from"] <= chapter), None)
                if fact:
                    # Never leak a later transition into an earlier chapter's review.
                    rows.append({k: v for k, v in fact.items() if k != "valid_until"})
            rows.sort(key=lambda f: (not f["locked"], "target" not in f, -f["valid_from"]))
            share = budget // (len(chapters) - index)
            selected = []
            for row in rows:
                cost = len(json.dumps(row, ensure_ascii=False)) + 2
                if cost <= share:
                    selected.append(row)
                    share -= cost
                    budget -= cost
                if len(selected) == 30 or share < 100:
                    break
            result["by_chapter"][str(chapter)] = {
                "facts": selected, "omitted": len(rows) - len(selected)}
    return result
