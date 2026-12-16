import json,tempfile,unittest
from pathlib import Path
from personal_agent.capabilities.novel.store import WritingStore
from personal_agent.errors import Conflict
class CanonTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.s=WritingStore(Path(self.temp.name)/'test.db');self.s.bind('r','p','write');self.s.update('r',plan='write')
  self.s.write('r','w','chapter_001','林雨不会游泳。',0)
  self.call('plan_chapters',{'chapters':'chapter_001','expected_revision':0})
  self.call('save_memory',{'name':'summary','kind':'summary','content':'林雨不会游泳','source':'chapter_001','source_revision':1,'expected_revision':0})
  self.s.update('r',reviews=[{'passed':True,'versions':{'chapter_001':1},'cards':{'chapter_001':1}}]);self.card()
 def call(self,tool,args):
  from uuid import uuid4
  return self.s.memory_call('r',uuid4().hex,tool,args)
 def card(self,expected=0):
  return self.call('save_chapter_card',{'name':'chapter_001','expected_revision':expected,'chapter':1,'goal':'介绍林雨','constraints':'不能游泳'})
 def stage(self,expected=0,card=1,value='不会游泳',quote='林雨不会游泳。'):
  return self.call('stage_chapter',{'name':'chapter_001','document_revision':1,'card_revision':card,'expected_revision':expected,'facts_json':json.dumps([{'id':'hero_swim','entity':'linyu','attribute':'swimming','value':value,'valid_from':1,'quote':quote}])})
 def test_candidate_is_not_canon_and_acceptance_is_idempotent(self):
  self.stage();self.assertEqual(self.s.canon.snapshot('p')['facts'],[])
  args={'name':'chapter_001','candidate_revision':1};first=self.s.canon.accept('p',args)
  self.assertEqual(first,self.s.canon.accept('p',args));self.assertEqual(self.s.canon.snapshot('p')['revision'],1)
  self.assertEqual(self.s.canon.snapshot('other')['facts'],[])
 def test_evidence_version_and_lock_conflicts(self):
  with self.assertRaises(Conflict):self.stage(quote='不存在的原句')
  self.stage();self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':1})
  self.s.canon.lock('p',{'id':'hero_swim','expected_revision':1,'locked':True})
  self.card(1);self.s.update('r',reviews=[{'passed':True,'versions':{'chapter_001':1},'cards':{'chapter_001':2}}]);self.stage(expected=1,card=2,value='会游泳')
  with self.assertRaises(Conflict):self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':2})
  self.assertEqual(self.s.canon.snapshot('p')['facts'][0]['value'],'不会游泳')
 def test_atomic_rollback_on_commit_failure(self):
  self.stage();before=self.s.memory.progress('p')
  with self.s.connection() as db:db.execute("CREATE TRIGGER reject_accept BEFORE INSERT ON chapter_acceptances BEGIN SELECT RAISE(ABORT,'injected'); END")
  with self.assertRaises(Exception):self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':1})
  self.assertEqual(self.s.canon.snapshot('p')['revision'],0);self.assertEqual(self.s.memory.progress('p'),before)
 def test_document_change_rejects_stale_candidate(self):
  self.stage();self.s.update('r',reads={'chapter_001':1});self.s.write('r','w2','chapter_001','新正文',1)
  with self.assertRaises(Conflict):self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':1})
 def test_legacy_attribute_and_same_chapter_correction(self):
  self.stage()
  self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':1})
  self.card(1)
  self.s.update('r',reviews=[{'passed':True,'versions':{'chapter_001':1},'cards':{'chapter_001':2}}])
  self.stage(expected=1,card=2,value='不具备游泳能力')
  self.s.canon.accept('p',{'name':'chapter_001','candidate_revision':2})
  rows=self.call('query_graph',dict(entity='linyu',chapter=1,mode='history',offset=0))['items']
  self.assertEqual([r['value'] for r in rows],['不具备游泳能力'])
  self.assertNotIn('target',rows[0])
 def test_chapter_zero_is_valid_empty_prologue(self):
  result=self.s.canon.snapshot('p',0)
  self.assertEqual(result['facts'],[])
  self.assertEqual(result['cards'],[])
