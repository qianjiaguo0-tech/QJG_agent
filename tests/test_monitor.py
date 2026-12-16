import tempfile, unittest
from pathlib import Path
from personal_agent.storage.sqlite import SQLiteStore
from personal_agent.harness import Harness
from personal_agent.adapters.chat_mock import ChatMockModel
class MonitorTests(unittest.TestCase):
 def test_usage_is_scoped_durable_and_unknown_is_not_zero(self):
  with tempfile.TemporaryDirectory() as folder:
   store=SQLiteStore(Path(folder)/'runs.db');h=Harness(ChatMockModel(),store)
   a=h.create('a');b=h.create('b')
   from personal_agent.runtime.lifecycle import RunLifecycle
   RunLifecycle(store).claim(a)
   store.model_call('one',a,'running');self.assertTrue(store.monitor(a)['model_active'])
   store.model_call('one',a,'completed',120,{'prompt_tokens':12,'completion_tokens':3})
   store.model_call('two',a,'cancelled',50)
   store.model_call('three',b,'completed',200,{'prompt_tokens':99,'completion_tokens':88})
   result=SQLiteStore(store.path).monitor(a)
   self.assertEqual((result['model_calls'],result['usage_known_calls'],result['prompt_tokens'],result['completion_tokens'],result['model_elapsed_ms']),(2,1,12,3,170))
   self.assertFalse(result['model_active'])
