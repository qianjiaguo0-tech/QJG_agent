"""Local exact phrase and sparse character-bigram cosine retrieval."""
import json
import math
import re
from collections import Counter


def vector(text):
    result = Counter()
    for token in re.findall(r'\w+', text.casefold()):
        if len(token) == 1:
            result[token] += 1
        result.update(token[i:i+2] for i in range(len(token)-1))
    return result


def ranker(query):
    terms = re.findall(r'\w+', query.casefold())
    weights = vector(query)
    norm = math.sqrt(sum(n*n for n in weights.values())) or 1

    def score(text):
        text = text.casefold()
        exact = sum(term in text for term in terms)
        counts = vector(text)
        dot = sum(counts[k]*v for k,v in weights.items())
        length = math.sqrt(sum(n*n for n in counts.values())) or 1
        return exact + dot / (norm * length)
    return score


def page(rows, offset=0, limit=20, budget=14000):
    if type(offset) is not int or offset < 0:
        raise ValueError('Invalid offset')
    selected = []
    for row in rows[offset:offset+limit]:
        cost = len(json.dumps(row, ensure_ascii=False)) + 2
        if cost > budget:
            if not selected:
                raise ValueError('Single record exceeds context budget')
            break
        selected.append(row)
        budget -= cost
    end = offset + len(selected)
    return {'items': selected, 'total': len(rows), 'omitted': len(rows)-len(selected),
            'next_offset': end if end < len(rows) else None}


def retrieve(items, query, limit=20, offset=0):
    score = ranker(query)
    def key(item):
        text = ' '.join((item['name'], item['source'], item['content']))
        return (-score(text), -int(item['locked']), item['name'])
    return page(sorted(items, key=key), offset, limit)


def passages(db, project, query, offset):
    if not isinstance(query,str) or not query.strip() or len(query)>200:
        raise ValueError('Invalid query')
    score = ranker(query)
    hits = []
    rows = db.execute("""SELECT name,revision,content FROM documents d WHERE project=?
        AND revision=(SELECT max(revision) FROM documents WHERE project=d.project AND name=d.name)
        ORDER BY name""", (project,))
    for name,revision,content in rows:
        for start in range(0,len(content),400):
            quote = content[start:start+600]
            value = score(quote)
            if value:
                hits.append({'name':name,'revision':revision,'start':start,
                             'quote':quote,'score':round(value,5)})
    return page(sorted(hits,key=lambda h:-h['score']),offset,8)
