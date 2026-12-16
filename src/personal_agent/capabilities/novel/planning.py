from .memory.schema import identifier

def chapter_names(text):
    names=[name.strip() for name in text.split(',')]
    if not 1<=len(names)<=5000 or len(set(names))!=len(names): raise ValueError('Provide 1–5000 unique chapter IDs')
    for name in names: identifier(name)
    return names
