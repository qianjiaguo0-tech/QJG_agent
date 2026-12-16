"""Transactional chapter acceptance and versioned story facts, owned by host."""
import json
from .memory.schema import identifier
from .graph import validate_edge, check_transition
from ...errors import Conflict, StoryConflict


def number(value, minimum=0):
    if type(value) is not int or value < minimum: raise ValueError('Invalid version or chapter')

def text(value, limit):
    if not isinstance(value,str) or not value.strip() or len(value)>limit: raise ValueError('Invalid text')

class CanonStore:
    def __init__(self, works):
        self.works=works
        with works.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS canon_head(project TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS canon_events(project TEXT,revision INTEGER,payload TEXT,PRIMARY KEY(project,revision));
            CREATE TABLE IF NOT EXISTS chapter_cards(project TEXT,name TEXT,revision INTEGER,payload TEXT,PRIMARY KEY(project,name,revision));
            CREATE TABLE IF NOT EXISTS chapter_candidates(project TEXT,name TEXT,revision INTEGER,payload TEXT,PRIMARY KEY(project,name,revision));
            CREATE TABLE IF NOT EXISTS chapter_acceptances(project TEXT,name TEXT,revision INTEGER,payload TEXT,PRIMARY KEY(project,name,revision));
            ''')
    def head(self,db,project):
        row=db.execute('SELECT revision FROM canon_head WHERE project=?',(project,)).fetchone()
        return row[0] if row else 0
    def latest(self,db,table,project,name):
        # Only internal constant table names are used.
        row=db.execute('SELECT payload FROM '+table+' WHERE project=? AND name=? ORDER BY revision DESC LIMIT 1',(project,name)).fetchone()
        return json.loads(row[0]) if row else None
    def snapshot(self,project,chapter=1000000):
        number(chapter,0)
        with self.works.connection() as db:
            events=[json.loads(r[0]) for r in db.execute('SELECT payload FROM canon_events WHERE project=? ORDER BY revision',(project,))]
            facts={}
            for event in events:
                for fact in event.get('facts',[]):
                    if fact['valid_from']<=chapter: facts[fact['id']]=fact
            cards=[json.loads(r[0]) for r in db.execute('SELECT c.payload FROM chapter_cards c WHERE project=? AND revision=(SELECT MAX(revision) FROM chapter_cards WHERE project=c.project AND name=c.name)',(project,))]
            candidates=[json.loads(r[0]) for r in db.execute('SELECT c.payload FROM chapter_candidates c WHERE project=? AND revision=(SELECT MAX(revision) FROM chapter_candidates WHERE project=c.project AND name=c.name)',(project,))]
            accepted=[json.loads(r[0]) for r in db.execute('SELECT payload FROM chapter_acceptances WHERE project=?',(project,))]
            visible={c['name'] for c in cards if c['chapter']<=chapter}
            cards=[c for c in cards if c['name'] in visible]
            candidates=[c for c in candidates if c['name'] in visible]
            accepted=[c for c in accepted if c['name'] in visible]
            versions=dict(db.execute('SELECT name,max(revision) FROM documents WHERE project=? GROUP BY name',(project,)))
            for item in accepted:
                item['stale_source']=versions.get(item['name'])!=item['document_revision']
            for fact in facts.values():
                fact['stale_source']=versions.get(fact['source'])!=fact['source_revision']
            sequence={c['name']:c['chapter'] for c in cards}
            cards.sort(key=lambda c:(c['chapter'],c['name']))
            candidates.sort(key=lambda c:(sequence[c['name']],c['name']))
            accepted.sort(key=lambda c:c['canon_revision'])
            return {'version_help':'revision/canon_revision是正式库版本；stage_chapter.expected_revision取同名candidates.revision，无候选为0；card_revision取同名cards.revision。', 'canon_revision':self.head(db,project),'revision':self.head(db,project),'facts':list(facts.values()),'cards':cards,'candidates':candidates,'accepted':accepted}
    def execute(self,db,project,run_id,tool,args):
        if tool=='save_chapter_card':
            if set(args)!={'name','expected_revision','chapter','goal','constraints'}: raise ValueError('Invalid card fields')
            identifier(args['name']);number(args['expected_revision']);number(args['chapter'],1);text(args['goal'],2000);text(args['constraints'],4000)
            old=self.latest(db,'chapter_cards',project,args['name'])
            if (old['revision'] if old else 0)!=args['expected_revision']:raise Conflict('任务卡版本已改变')
            card=dict(args,revision=args['expected_revision']+1,canon_revision=self.head(db,project))
            db.execute('INSERT INTO chapter_cards VALUES(?,?,?,?)',(project,args['name'],card['revision'],json.dumps(card,ensure_ascii=False)))
            return card
        if tool=='stage_chapter':
            if set(args)!={'name','document_revision','card_revision','facts_json','expected_revision'}:raise ValueError('Invalid candidate fields')
            identifier(args['name'])
            for key in ('document_revision','card_revision'):number(args[key],1)
            number(args['expected_revision'])
            text(args['facts_json'],16000);facts=json.loads(args['facts_json'])
            if not isinstance(facts,list) or len(facts)>30:raise ValueError('At most 30 facts')
            card=self.latest(db,'chapter_cards',project,args['name'])
            if not card or card['revision']!=args['card_revision'] or card['canon_revision']!=self.head(db,project):raise StoryConflict('card_version')
            row=db.execute('SELECT revision,content FROM documents WHERE project=? AND name=? ORDER BY revision DESC LIMIT 1',(project,args['name'])).fetchone()
            if not row or row[0]!=args['document_revision']:raise StoryConflict('document_version')
            seen=set()
            for fact in facts:
                if not isinstance(fact,dict) or set(fact)-{'target'}!={'id','entity','attribute','value','valid_from','quote'}:raise ValueError('Invalid fact fields')
                for key in ('id','entity','attribute'):identifier(fact[key])
                validate_edge(fact)
                text(fact['value'],1000);text(fact['quote'],1000);number(fact['valid_from'],1)
                if fact['valid_from']!=card['chapter'] or fact['quote'] not in row[1]:raise StoryConflict('evidence')
                identity=(fact['entity'],fact['attribute'])
                if fact['id'] in seen or identity in seen:raise ValueError('Duplicate fact')
                seen.add(fact['id']);seen.add(identity)
            old=self.latest(db,'chapter_candidates',project,args['name'])
            if (old['revision'] if old else 0)!=args['expected_revision']:raise StoryConflict('candidate_version')
            candidate={'name':args['name'],'revision':args['expected_revision']+1,'card_revision':card['revision'],'canon_revision':card['canon_revision'],'document_revision':row[0],'facts':facts,'run_id':run_id}
            db.execute('INSERT INTO chapter_candidates VALUES(?,?,?,?)',(project,args['name'],candidate['revision'],json.dumps(candidate,ensure_ascii=False)))
            return candidate
        raise ValueError('Unknown canon tool')
    def accept(self,project,args):
        if set(args)!={'name','candidate_revision'}:raise ValueError('Invalid acceptance')
        identifier(args['name']);number(args['candidate_revision'],1)
        with self.works.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT payload FROM chapter_acceptances WHERE project=? AND name=? AND revision=?',(project,args['name'],args['candidate_revision'])).fetchone()
            if existing:return json.loads(existing[0])
            candidate=self.latest(db,'chapter_candidates',project,args['name'])
            if not candidate or candidate['revision']!=args['candidate_revision']:raise StoryConflict('candidate_version')
            head=self.head(db,project);card=self.latest(db,'chapter_cards',project,args['name'])
            if candidate['canon_revision']!=head or card['revision']!=candidate['card_revision']:raise Conflict('任务依赖版本已改变，需重新提取与验收')
            latest=db.execute('SELECT MAX(revision) FROM documents WHERE project=? AND name=?',(project,args['name'])).fetchone()[0]
            if latest!=candidate['document_revision']:raise Conflict('正文已改变，需重新验收')
            state=json.loads(db.execute('SELECT payload FROM writing_runs WHERE id=? AND project=?',(candidate['run_id'],project)).fetchone()[0])
            if not state['reviews'] or not state['reviews'][-1]['passed'] or state['reviews'][-1]['versions'].get(args['name'])!=latest:raise Conflict('当前正文缺少通过的审稿')
            if state['reviews'][-1].get('cards',{}).get(args['name'])!=candidate['card_revision']:raise Conflict('当前任务卡尚未经过审稿')
            memories=self.works.memory.items(project,db)
            if not any(x['kind']=='summary' and x['source']==args['name'] and x['source_revision']==latest and not x['proposal'] for x in memories):raise Conflict('缺少当前版本摘要')
            # Conservatively require explicit user handling of all locked memory proposals.
            if any(x['locked'] and x['proposal'] for x in memories):raise Conflict('存在未处理的锁定设定变更建议')
            previous={}
            for row in db.execute('SELECT payload FROM canon_events WHERE project=? ORDER BY revision',(project,)):
                for fact in json.loads(row[0]).get('facts',[]):previous[fact['id']]=fact
            for fact in candidate['facts']:
                for existing_fact in previous.values():
                    if existing_fact['id']!=fact['id'] and (existing_fact['entity'],existing_fact['attribute'])==(fact['entity'],fact['attribute']):raise Conflict('同一实体属性必须复用既有事实ID')
                old=previous.get(fact['id'])
                if old and (old['entity']!=fact['entity'] or old['attribute']!=fact['attribute']):raise Conflict('事实ID不能更换实体或属性')
                check_transition(old, fact)
                if old and fact['valid_from']<old['valid_from']:raise Conflict('不能倒写正式时间线')
                fact.update(source=args['name'],source_revision=latest,locked=old.get('locked',False) if old else False)
            progress=self.works.memory.progress(project,db)
            chapter=next((x for x in progress['chapters'] if x['name']==args['name']),None)
            if chapter is None:raise Conflict('章节不在计划中')
            chapter.update(status='completed',document_revision=latest,accepted_candidate=candidate['revision'])
            db.execute('UPDATE novel_progress SET revision=revision+1,payload=? WHERE project=?',(json.dumps(progress['chapters']),project))
            event={'name':args['name'],'candidate_revision':candidate['revision'],'canon_revision':head+1,'document_revision':latest,'facts':candidate['facts']}
            db.execute('INSERT INTO canon_events VALUES(?,?,?)',(project,head+1,json.dumps(event,ensure_ascii=False)))
            db.execute('INSERT OR REPLACE INTO canon_head VALUES(?,?)',(project,head+1))
            db.execute('INSERT INTO chapter_acceptances VALUES(?,?,?,?)',(project,args['name'],candidate['revision'],json.dumps(event,ensure_ascii=False)))
            return event
    def lock(self,project,args):
        if set(args)!={'id','expected_revision','locked'} or type(args['locked']) is not bool:raise ValueError('Invalid lock')
        identifier(args['id']);number(args['expected_revision'])
        with self.works.connection() as db:
            db.execute('BEGIN IMMEDIATE');head=self.head(db,project)
            if head!=args['expected_revision']:raise Conflict('正式事实版本已改变')
            found=None
            for row in db.execute('SELECT payload FROM canon_events WHERE project=? ORDER BY revision',(project,)):
                for fact in json.loads(row[0]).get('facts',[]):
                    if fact['id']==args['id']:found=fact
            if found is None:raise KeyError(args['id'])
            found['locked']=args['locked']
            db.execute('INSERT INTO canon_events VALUES(?,?,?)',(project,head+1,json.dumps({'type':'user_lock','facts':[found]},ensure_ascii=False)))
            db.execute('UPDATE canon_head SET revision=? WHERE project=?',(head+1,project))
            return {'revision':head+1}
