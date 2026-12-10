import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import json, re, sys, os

PRIMARY = ['claim','fact','issue','item','title','option','name','area','purpose','problem','risk','step','lens','gap']
CODE_KEYS = {'code','snippet','command','commands'}

def esc(s):
    return s.replace('\r','')

def is_scalar(v):
    return v is None or isinstance(v,(str,int,float,bool))

def scalar(v):
    if v is None: return '—'
    if isinstance(v,bool): return 'да' if v else 'нет'
    return esc(str(v))

def render_obj_bullet(o, indent=''):
    keys = list(o.keys())
    head = next((k for k in PRIMARY if k in o and is_scalar(o[k])), None)
    lines = []
    if head:
        lines.append(f"{indent}- {scalar(o[head])}")
        rest = [k for k in keys if k != head]
    else:
        lines.append(f"{indent}-")
        rest = keys
    for k in rest:
        v = o[k]
        if k in CODE_KEYS and isinstance(v,str):
            lines.append(f"{indent}  - **{k}**:")
            lines.append(f"{indent}    ```")
            for l in v.split('\n'): lines.append(f"{indent}    {l}")
            lines.append(f"{indent}    ```")
        elif is_scalar(v):
            lines.append(f"{indent}  - **{k}**: {scalar(v)}")
        elif isinstance(v,list) and all(is_scalar(x) for x in v):
            lines.append(f"{indent}  - **{k}**:")
            for x in v: lines.append(f"{indent}    - {scalar(x)}")
        else:
            lines.append(f"{indent}  - **{k}**:")
            lines.append(render(v, indent + '    ', depth=9))
    return '\n'.join(lines)

def render(v, indent='', depth=3):
    if is_scalar(v):
        return f"{indent}{scalar(v)}"
    if isinstance(v, list):
        out = []
        for x in v:
            if is_scalar(x):
                out.append(f"{indent}- {scalar(x)}")
            elif isinstance(x, dict):
                # big objects (engines) get their own heading
                if depth <= 4 and len(json.dumps(x)) > 3000:
                    title = next((x[k] for k in PRIMARY if k in x and isinstance(x[k],str)), 'item')
                    out.append(f"\n{'#'*depth} {title}\n")
                    out.append(render(x, indent, depth+1))
                else:
                    out.append(render_obj_bullet(x, indent))
            else:
                out.append(render(x, indent+'  ', depth+1))
        return '\n'.join(out)
    if isinstance(v, dict):
        out = []
        for k, x in v.items():
            if k in CODE_KEYS and isinstance(x,str):
                out.append(f"{indent}**{k}**:\n\n```\n{x}\n```\n")
            elif is_scalar(x):
                out.append(f"{indent}**{k}**: {scalar(x)}\n")
            else:
                if depth <= 5 and not indent:
                    out.append(f"\n{'#'*depth} {k}\n")
                    out.append(render(x, indent, depth+1))
                else:
                    out.append(f"{indent}- **{k}**:")
                    out.append(render(x, indent+'  ', depth+1))
        return '\n'.join(out)
    return str(v)

