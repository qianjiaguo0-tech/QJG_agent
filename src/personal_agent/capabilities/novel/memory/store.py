import json
from .schema import entry, identifier
from .retrieval import retrieve, page, passages
from ..planning import chapter_names
from ....errors import Conflict

class MemoryStore:
    def __init__(self, works):
        self.works=works
        with works.connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS novel_memory(project TEXT,name TEXT,revision INTEGER,payload TEXT,PRIMARY KEY(project,name,revision));
            CREATE TABLE IF NOT EXISTS novel_progress(project TEXT PRIMARY KEY,revision INTEGER,payload TEXT);
            CREATE TABLE IF NOT EXISTS novel_memory_ops(run_id TEXT,operation TEXT,payload TEXT,result TEXT,PRIMARY KEY(run_id,operation));
            ''')
    def items(self,project,db=None):
        if db is None:
            with self.works.connection() as connection: return self.items(project,connection)
        rows=db.execute('SELECT m.payload FROM novel_memory m WHERE project=? AND revision=(SELECT MAX(revision) FROM novel_memory WHERE project=m.project AND name=m.name)',(project,)).fetchall()
        items=[json.loads(row[0]) for row in rows]
        latest = dict(db.execute("SELECT name,max(revision) FROM documents WHERE project=? GROUP BY name",(project,)))
        for item in items:
            item['stale_source']=latest.get(item['source'])!=item['source_revision']
        return items
    def progress(self,project,db=None):
        if db is None:
            with self.works.connection() as connection: return self.progress(project,connection)
        row=db.execute('SELECT revision,payload FROM novel_progress WHERE project=?',(project,)).fetchone()
        result={'revision':row[0],'chapters':json.loads(row[1])} if row else {'revision':0,'chapters':[]}
        versions=dict(db.execute('SELECT name,max(revision) FROM documents WHERE project=? GROUP BY name',(project,)))
        for chapter in result['chapters']:
            latest=versions.get(chapter['name'])
            if chapter['status']=='completed' and latest!=chapter.get('document_revision'):
                chapter['status']='needs_review'
        return result
    def _save(self,db,project,value):
        value=dict(value);value.pop('stale_source',None)
        db.execute('INSERT INTO novel_memory VALUES(?,?,?,?)',(project,value['name'],value['revision'],json.dumps(value,ensure_ascii=False)))
        return value
    def manual(self,project,args):
        if set(args)!={'name','expected_revision','content','locked'} or type(args['locked']) is not bool: raise ValueError('Invalid edit')
        if type(args['expected_revision']) is not int or args['expected_revision']<1: raise ValueError('Invalid revision')
        if not isinstance(args['content'],str) or not args['content'].strip() or len(args['content'])>4000: raise ValueError('Invalid content')
        with self.works.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old=next((x for x in self.items(project,db) if x['name']==args['name']),None)
            if not old or old['revision']!=args['expected_revision']: raise Conflict('记忆版本已改变')
            value=dict(old,revision=old['revision']+1,content=args['content'],locked=args['locked'],proposal=None,edited_by='user')
            return self._save(db,project,value)
    def execute(self,run_id,operation,tool,args):
        state=self.works.state(run_id);project=state['project']
        if tool=='query_graph':
            from ..graph import query
            return query(self.works, project, **args)
        if tool=='search_passages':
            with self.works.connection() as db:
                return passages(db,project,args['query'],args['offset'])
        if tool=='browse_book':
            section=args['section']
            if section=='documents':
                rows=self.works.list(project)
            elif section=='progress':
                rows=self.progress(project)['chapters']
            elif section in ('facts','cards','candidates','accepted'):
                rows=self.works.canon.snapshot(project,args['chapter'])[section]
                if section=='facts': rows.sort(key=lambda x:(not x['locked'],-x['valid_from']))
                else: rows.reverse()
            else:
                raise ValueError('Invalid section')
            return page(rows,args['offset'],40,26000)
        if tool=='read_story_state':
            snapshot=self.works.canon.snapshot(project,args['chapter'])
            offsets={}
            for key in ('facts','cards','candidates','accepted'):
                rows=snapshot[key]
                if key=='facts':
                    rows.sort(key=lambda x:(not x['locked'],-x['valid_from']))
                else:
                    rows.reverse()
                # Use stable ordering for follow-up pages as well.
                chunk=page(rows,0,12,5500) if all(len(json.dumps(x,ensure_ascii=False))<5400 for x in rows[:12]) else {'items':[],'next_offset':0}
                snapshot[key]=chunk['items']
                offsets[key]=chunk['next_offset']
            snapshot['next_offsets']=offsets
            return snapshot
        if tool in ('search_memory','memory_page'):
            query=args['query']
            if not isinstance(query,str) or len(query)>1000: raise ValueError('Invalid query')
            items=self.items(project)
            result=retrieve(items,query,offset=args.get('offset',0))
            progress=self.progress(project)
            chapters=progress['chapters']
            first=next((i for i,c in enumerate(chapters) if c['status']!='completed'),len(chapters))
            start=max(0,first-3)
            progress.update(chapters=chapters[start:start+20],offset=start,total=len(chapters))
            return dict(result,progress=progress)
        fingerprint=json.dumps([tool,args],sort_keys=True,ensure_ascii=False)
        with self.works.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            cached=db.execute('SELECT payload,result FROM novel_memory_ops WHERE run_id=? AND operation=?',(run_id,operation)).fetchone()
            if cached:
                if cached[0]!=fingerprint: raise Conflict('Operation changed')
                return json.loads(cached[1])
            if tool in {'save_chapter_card','stage_chapter'}:
                result=self.works.canon.execute(db,project,run_id,tool,args)
            elif tool=='save_memory':
                entry(args)
                row=db.execute('SELECT 1 FROM documents WHERE project=? AND name=? AND revision=?',(project,args['source'],args['source_revision'])).fetchone()
                if not row: raise Conflict('来源文档版本不存在')
                row=db.execute("SELECT payload FROM novel_memory WHERE project=? AND name=? ORDER BY revision DESC LIMIT 1",(project,args['name'])).fetchone()
                old=json.loads(row[0]) if row else None
                if (old['revision'] if old else 0)!=args['expected_revision']: raise Conflict('记忆版本已改变')
                value=dict(args,revision=args['expected_revision']+1,locked=False,proposal=None,edited_by='agent')
                value.pop('expected_revision')
                if old and old['locked']:
                    value=dict(old,revision=old['revision']+1,proposal=dict(args))
                result=self._save(db,project,value)
            elif tool in ('plan_chapters','append_chapters'):
                if set(args)!={'chapters','expected_revision'}: raise ValueError('Invalid plan')
                if type(args['expected_revision']) is not int or args['expected_revision']<0 or not isinstance(args['chapters'],str): raise ValueError('Invalid plan')
                names=chapter_names(args['chapters']);previous=self.progress(project,db)
                if previous['revision']!=args['expected_revision']: raise Conflict('章节计划已改变')
                prior={x['name']:x for x in previous['chapters']}
                if tool=='append_chapters':
                    names=list(prior)+[name for name in names if name not in prior]
                if len(names)>5000: raise Conflict('章节计划上限为5000')
                if len(prior)>30 and not set(prior)<=set(names): raise Conflict('长篇计划请使用append_chapters追加')
                if any(x['status']!='completed' and x['name'] not in names for x in previous['chapters']): raise Conflict('不能静默删除未完成章节')
                chapters=[prior.get(name,{'name':name,'status':'pending'}) for name in names]
                revision=previous['revision']+1
                db.execute('INSERT OR REPLACE INTO novel_progress VALUES(?,?,?)',(project,revision,json.dumps(chapters)))
                result={'revision':revision,'chapters':chapters[:30],'total':len(chapters)}
            elif tool=='complete_chapter':
                if set(args)!={'name'}: raise ValueError('Invalid chapter')
                identifier(args['name']);progress=self.progress(project,db)
                chapter=next((x for x in progress['chapters'] if x['name']==args['name']),None)
                if not chapter: raise Conflict('章节不在计划中')
                latest=db.execute('SELECT MAX(revision) FROM documents WHERE project=? AND name=?',(project,args['name'])).fetchone()[0]
                if not latest: raise Conflict('章节正文尚未保存')
                reviews=state['reviews']
                if not reviews or not reviews[-1]['passed'] or reviews[-1]['versions'].get(args['name'])!=latest: raise Conflict('章节当前版本尚未通过检查')
                if not any(x['kind']=='summary' and x['source']==args['name'] and x['source_revision']==latest and not x['proposal'] for x in self.items(project,db)): raise Conflict('请先保存当前章节摘要')
                chapter.update(status='completed',document_revision=latest)
                db.execute('UPDATE novel_progress SET revision=revision+1,payload=? WHERE project=?',(json.dumps(progress['chapters']),project))
                result={'completed':args['name'],'document_revision':latest}
            else: raise ValueError('Unknown memory tool')
            db.execute('INSERT INTO novel_memory_ops VALUES(?,?,?,?)',(run_id,operation,fingerprint,json.dumps(result,ensure_ascii=False)))
            return result
