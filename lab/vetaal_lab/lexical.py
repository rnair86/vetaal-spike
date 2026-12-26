"""Lexical parts of the owner's FTS5-only prototype (vetaal-lexical-prototype.py), unchanged:
identifier splitting, stop words, BM25 weights and the per-type query rule.
Kept byte-for-byte equivalent so the Job 5 comparison starts from the prototype's 65%."""
import re

W = (2.0, 10.0, 1.0)  # bm25 weights: rel_path, symbol, code
STOP = set("a an and are as at be been being but by can could did do does doing for from get gets had has have how i if in into is it its more no nobody not of on one or other out over so some someone such than that the their them then there they this to too up used was what when where which while who why will with without would you your defined implemented".split())


def split(t):
    out = []
    for w in set(re.findall(r'\w+', t)):
        p = [x for s in w.split('_') for x in re.findall(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+', s)]
        if len(p) > 1:
            out += p
    return ' '.join(x.lower() for x in out)


def match_expr(question, qtype):
    """The prototype's query rule. symbol: the first backticked name as one phrase.
    Other types: every word and its split parts, minus stop words and 1-char parts, ORed."""
    if qtype in ('sym', 'symbol'):
        m = re.search('`(.+?)`', question)
        if m:
            return '"' + m[1].replace('"', '""') + '"'
    ts = []
    for w in re.findall(r'\w+', question):
        for x in [w.lower()] + split(w).split():
            if x not in STOP and x not in ts and len(x) > 1:
                ts.append(x)
    return ' OR '.join(f'"{x}"' for x in ts)
