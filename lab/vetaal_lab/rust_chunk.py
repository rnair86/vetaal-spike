"""Rust chunker from the owner's prototype (vetaal-lexical-prototype.py), unchanged."""
import re
import tree_sitter_rust as R
from tree_sitter import Language, Parser

P = Parser(Language(R.language()))
CONT = {'struct_item', 'enum_item', 'trait_item', 'impl_item', 'union_item'}
LEAF = {'const_item', 'static_item', 'type_item', 'macro_definition'}


def chunks(b):
    L=b.split(b'\n');out=[]
    def up(r):
        while r>0 and re.match(rb'\s*(//|#\[|#!\[)',L[r-1]) and not re.match(rb'\s*//!',L[r-1]): r-=1
        return r
    def add(sym,a,z,text,el=False):
        ls=text.split(b'\n')
        if (z-a+1>200 or len(text)>7000) and not el:
            i=0
            while True:
                j=i;n=0
                while j<len(ls) and j-i<80 and (n+len(ls[j])+1<=7000 or j==i): n+=len(ls[j])+1;j+=1
                out.append((sym,a+i+1,a+j,b'\n'.join(ls[i:j]),el))
                if j>=len(ls):break
                k=j;n=0
                while k>i+1 and j-k<15 and n+len(ls[k-1])+1<=1000: k-=1;n+=len(ls[k])+1
                i=k
        else: out.append((sym,a+1,z+1,text,el))
    def walk(n,src,ctx,tr):
        for c in n.children:
            t=c.type
            nm=c.child_by_field_name('name');nm=src[nm.start_byte:nm.end_byte].decode() if nm else None
            a=up(c.start_point[0]);z=c.end_point[0]
            if t=='function_item': add((ctx+'::' if ctx else '')+nm+(' '+tr if tr else ''),a,z,b'\n'.join(L[a:z+1]))
            elif t in CONT:
                trn=''
                if t=='impl_item':
                    ty=c.child_by_field_name('type');nm=re.split(r'[<\s]',src[ty.start_byte:ty.end_byte].decode())[0].split('::')[-1]
                    x=c.child_by_field_name('trait');trn=src[x.start_byte:x.end_byte].decode() if x else ''
                body=c.child_by_field_name('body');txt=b'\n'.join(L[a:c.start_point[0]])+b'\n' if a<c.start_point[0] else b''
                pos=c.start_byte;el=False
                if body and t in('impl_item','trait_item'):
                    for f in body.children:
                        if f.type=='function_item':
                            fb=f.child_by_field_name('body')
                            if fb: txt+=src[pos:fb.start_byte]+b'{ ... }';pos=fb.end_byte;el=True
                    walk(body,src,nm,trn)
                txt+=src[pos:c.end_byte];add(nm+(' '+trn if trn else ''),a,z,txt,el)
            elif t in LEAF: add(nm,a,z,b'\n'.join(L[a:z+1]))
            elif t=='mod_item':
                bd=c.child_by_field_name('body')
                if bd: walk(bd,src,ctx,tr)
            elif t in('macro_invocation','expression_statement'):
                m=c if t=='macro_invocation' else next((x for x in c.children if x.type=='macro_invocation'),None)
                if not m: continue
                tt=next((x for x in m.children if x.type=='token_tree'),None)
                if tt and src[tt.start_byte:tt.start_byte+1]==b'{':
                    s2=bytes(x if x==10 else 32 for x in src[:tt.start_byte+1])+src[tt.start_byte+1:tt.end_byte-1]
                    k=len(out);walk(P.parse(s2).root_node,s2,ctx,tr)
                    if len(out)==k: add(None,a,z,b'\n'.join(L[a:z+1]))
            elif t=='ERROR': walk(c,src,ctx,tr)
    walk(P.parse(b).root_node,b,'','');return out
