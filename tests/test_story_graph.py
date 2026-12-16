import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from personal_agent.capabilities.novel.store import WritingStore
from personal_agent.errors import Conflict


class StoryGraphTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s = WritingStore(Path(folder.name) / "novel.db")
        self.s.bind("run", "book", "测试")
        self.s.update("run", plan="测试")
        self.call("plan_chapters", chapters="c1,c2,c3", expected_revision=0)

    def call(self, tool, **args):
        return self.s.memory_call("run", uuid4().hex, tool, args)

    def stage(self, n, target, value="持有钥匙"):
        name = f"c{n}"
        self.s.write("run", name, name, value, 0)
        card = self.call("save_chapter_card", name=name, chapter=n, goal=value,
                         constraints="归属", expected_revision=0)
        self.call("save_memory", name=name, kind="summary", content=value, source=name,
                  source_revision=1, expected_revision=0)
        self.s.update("run", chapter_cards={name: card},
                      reviews=[dict(passed=True, versions={name: 1}, cards={name: 1})])
        fact = dict(id="key_owner", entity="key", attribute="owner", target=target,
                    value=value, quote=value, valid_from=n)
        self.call("stage_chapter", name=name, document_revision=1, card_revision=1,
                  expected_revision=0, facts_json=json.dumps([fact]))

    def accept(self, n):
        self.s.canon.accept("book", dict(name=f"c{n}", candidate_revision=1))

    def lookup(self, chapter, entity="*", mode="current"):
        return self.call("query_graph", chapter=chapter, entity=entity, mode=mode, offset=0)["items"]

    def test_transfer_end_and_cutoff(self):
        self.stage(1, "lin")
        self.assertFalse(self.lookup(1))
        self.accept(1)
        self.stage(2, "su")
        self.accept(2)
        self.stage(3, None, "钥匙已遗失")
        self.accept(3)
        self.assertFalse(self.lookup(0))
        self.assertIsNone(self.lookup(1, "lin")[0]["valid_until"])
        self.assertFalse(self.lookup(2, "lin"))
        self.assertEqual(self.lookup(2, "su")[0]["entity"], "key")
        self.assertFalse(self.lookup(3))
        history = self.lookup(3, "key", "history")
        self.assertEqual([(f["target"], f["valid_until"]) for f in history],
                         [(None, None), ("su", 3), ("lin", 2)])
        self.assertEqual(self.lookup(3, "lin", "history")[0]["valid_until"], 2)
        self.s.bind("other", "other_book", "测试")
        result = self.s.memory_call("other", "op", "query_graph",
                    dict(chapter=3, entity="*", mode="history", offset=0))
        self.assertEqual(result["total"], 0)
        self.s.update("run", chapter_cards={"c1": {"chapter": 1}})
        review = self.s.review_graph("run")["by_chapter"]["1"]["facts"]
        self.assertEqual(review[0]["target"], "lin")
        self.assertNotIn("valid_until", review[0])

    def test_lock_blocks_target_change_even_with_identical_text(self):
        self.stage(1, "lin")
        self.accept(1)
        self.s.canon.lock("book", dict(id="key_owner", locked=True, expected_revision=1))
        self.stage(2, "su")
        with self.assertRaises(Conflict):
            self.accept(2)
        history = self.lookup(2, "key", "history")
        self.assertEqual(len(history), 1)
        self.assertTrue(history[0]["locked"])

    def test_reject_invalid_target_and_phantom_end(self):
        with self.assertRaises(ValueError):
            self.stage(1, "key")
        self.stage(2, None)
        with self.assertRaises(Conflict):
            self.accept(2)
        self.assertFalse(self.lookup(2))

    def test_stale_source_and_validation(self):
        self.stage(1, "lin")
        self.accept(1)
        self.s.update("run", reads={"c1": 1})
        self.s.write("run", "edit", "c1", "改稿", 1)
        self.assertTrue(self.lookup(1)[0]["stale_source"])
        for args in [(-1,), (True,), (1, "bad id"), (1, "*", "bad")]:
            with self.assertRaises(ValueError):
                self.lookup(*args)
