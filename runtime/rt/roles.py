import json
import re
import sqlite3
from contextlib import closing, contextmanager
from . import frozen
from .handles import check, identifier

PROMPTS = json.loads((frozen.ROOT/'contracts/prompts/v3_prompts.json').read_bytes())
EXT = json.loads((frozen.ROOT/'contracts/prompts/w5_writer_extensions.json').read_bytes())
frozen.require(PROMPTS['version']=='V3.3')


def pack(role):
    check(role in ('library_ref','neutral_ref'))
    base = frozen.ROOT/'characters'/role
    files = {k:(base/k).read_bytes() for k in ('manifest.json','persona.md','defaults.json','style.json')}
    manifest = json.loads(files['manifest.json'])
    persona = files['persona.md'].decode()
    defaults = json.loads(files['defaults.json'])
    style = json.loads(files['style.json'])
    check(manifest == {'name':role,'format':'1'} and persona.strip())
    check(defaults == {'language':'zh'} and set(style)=={'voice','address'} and
          all(type(v) is str and v.strip() for v in style.values()))
    digest = frozen.sha(b''.join(k.encode()+b'\0'+files[k]+b'\0' for k in sorted(files)))
    return dict(id=role,name=manifest['name'],pack_sha256=digest), dict(persona=persona,defaults=defaults,style=style)


def offset(zone):
    known = {'UTC':0,'Asia/Shanghai':480,'Asia/Tokyo':540,'Asia/Hong_Kong':480,
             'Asia/Singapore':480,'Asia/Kolkata':330,'Etc/UTC':0}
    if zone in known:
        return known[zone]
    m = re.fullmatch(r'UTC([+-])(0[0-9]|1[0-4]):([0-5][0-9])',zone)
    check(m, 'UNSUPPORTED_TIMEZONE')
    minutes = int(m[2])*60+int(m[3])
    check(minutes<=840)
    return minutes if m[1]=='+' else -minutes


@contextmanager
def readonly(path):
    with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        yield db


def location(root, store_id):
    return root/('store-'+identifier(store_id).lower())


def binding(role, branch, policy):
    check(policy in ('Q0','Q1','Q2','Q1_24'))
    return role, ('personal',role,identifier(branch)), policy, frozen.VERSION, frozen.FORMAT


def validate(home, mode, spec):
    check(mode in ('create_only','open_existing','open_or_create'))
    exists = home.exists()
    check(not (exists and mode=='create_only'), 'STORE_EXISTS',409)
    check(exists or mode!='open_existing', 'STORE_NOT_FOUND',404)
    if exists:
        frozen.safe(home)
        for p in home.iterdir():
            frozen.safe(p)
            check(p.is_file())
        try:
            with readonly(home/'runtime.db') as db:
                b = db.execute('SELECT role,owner,scope_role,branch,policy,version,fmt FROM binding').fetchall()
                role,scope,policy,version,fmt = spec
                check(len(b)==1 and tuple(b[0])==(role,*scope,policy,version,fmt),'STORE_BINDING_MISMATCH',409)
            with readonly(home/'authority.db') as db:
                row = db.execute('SELECT policy,format FROM meta').fetchone()
                bad = db.execute('SELECT 1 FROM nodes WHERE (owner,role,branch) IS NOT (?,?,?) LIMIT 1',scope).fetchone()
                check(row and tuple(row)==(policy,fmt) and not bad,'STORE_BINDING_MISMATCH',409)
        except sqlite3.Error:
            check(False,'STORE_BINDING_MISMATCH',409)
    return exists
