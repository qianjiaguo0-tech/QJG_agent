import re

KINDS = {'character','world','timeline','foreshadow','summary'}
def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',value):
        raise ValueError('Invalid identifier')
def entry(args):
    if set(args)!={'name','kind','content','source','source_revision','expected_revision'}: raise ValueError('Invalid memory fields')
    identifier(args['name']); identifier(args['source'])
    if args['kind'] not in KINDS: raise ValueError('Invalid memory kind')
    if not isinstance(args['content'],str) or not args['content'].strip() or len(args['content'])>4000: raise ValueError('Invalid memory content')
    for key in ('source_revision','expected_revision'):
        if type(args[key]) is not int or args[key]<0: raise ValueError('Invalid revision')
    if args['source_revision']<1: raise ValueError('Source revision required')
