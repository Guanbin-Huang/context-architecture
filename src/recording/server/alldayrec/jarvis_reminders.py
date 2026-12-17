"""Run on the Mini. Only explicit owner commands or confirmed cards reach Apple."""
import datetime as dt
import re, hashlib, time, json, math, asyncio, subprocess
from pathlib import Path
import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel,Field
from alldayrec import db, quick_ask as qa
from alldayrec.tenant import T

router=APIRouter(prefix='/api/jarvis-reminders',dependencies=[Depends(qa.guard)])
KEY='jarvis:reminders:v1'
STATUS='jarvis:reminder-status'
TICK=0
DIGITS={'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
N=r'[0-9零〇一二两三四五六七八九十]{1,3}'
REL=re.compile(fr'({N}|半)(分钟|小时|个小时|分)(?:以|之)?后')
AT=re.compile(fr'(?:(今天|明天|后天|今晚|明早|明晚))?(凌晨|早上|上午|中午|下午|晚上|傍晚)?({N})(?:(?:点|时)(半|一刻|三刻|{N}分?)?|[:：](\d\d))')
def num(s):
    if s.isdigit():return int(s)
    if '十' in s:
        a,b=s.split('十')
        return (DIGITS[a] if a else 1)*10+(DIGITS[b] if b else 0)
    return int(''.join(str(DIGITS[d]) for d in s))

def interpret(q,when):
    if re.search('取消|不用|不要|别提醒|不对|改为|改到|等一下|举例|比如|如果|测试用例|不需要|算了|每[天周月年]|改成|或者|还是|不是',q):return
    q=re.sub(r'^[啊嗯呃请]+','',q)
    if q.count('提醒我')!=1:return
    prefix,after=q.split('提醒我')
    prefix=prefix.removeprefix('请').removesuffix('请')
    source=prefix or after
    match=REL.match(source) or AT.match(source)
    if not match or (prefix and match.end()!=len(prefix)):return
    title=(after if prefix else after[match.end():]).strip('，,。！？ ')
    if (not title or len(title)>80 or re.match('点|到|分|小时|后|整|左右|钟|半|之前|以后|[0-9]',title)
        or AT.search(title) or REL.search(title)):return
    try:
        if match.re==REL:
            length,unit=match.groups()
            if length=='半' and '小时' not in unit:return
            minutes=(.5 if length=='半' else num(length))*(60 if '小时' in unit else 1)
            if not 1<=minutes<=1440:return
            return title,when+dt.timedelta(minutes=minutes)
        day,period,h,m,colon=match.groups()
        h=num(h)
        if not period and day in ('明晚','今晚'):period='晚上'
        if not period and day=='明早':period='早上'
        if period and (h>12 or h==12 and period in ('晚上','下午','傍晚','早上')):return
        if period in ('下午','晚上','傍晚') and h<12:h+=12
        if period=='中午' and h<6:h+=12
        if period=='凌晨' and h==12:h=0
        if not period and not colon and 1<=h<=11:return
        specials={'半':30,'一刻':15,'三刻':45}
        minute=int(colon) if colon else specials[m] if m in specials else num(m.removesuffix('分')) if m else 0
        due=when.replace(hour=h,minute=minute,second=0,microsecond=0)+dt.timedelta(days={'明天':1,'明早':1,'明晚':1,'后天':2}.get(day,0))
        if due>when:return title,due
    except (ValueError,KeyError):return

def short(s):
    return hashlib.sha256(s.encode()).hexdigest()[:24]

def commands(rows,now):
    for i,r in enumerate(rows):
        def trusted(w):return w.get('speaker')=='我' and (w.get('speaker_confidence') or 0)>=.70
        if not trusted(r):continue
        clean=lambda x:re.sub(r'[\s，、。！？,!?;；]+','',x.get('text') or '')
        s=clean(r)
        wake=qa.WAKE.match(s)
        if not wake:continue
        last=r
        body=s[wake.end():]
        for other in rows[i+1:i+4]:
            if not trusted(other) or qa.WAKE.match(clean(other)):break
            if (dt.datetime.fromisoformat(other['start'])-dt.datetime.fromisoformat(last['end'])).total_seconds()>3:break
            more=clean(other)
            if interpret(body,dt.datetime.fromisoformat(r['start'])) and not re.search('算了|取消|不对|不要|不用|别提醒|改为|改到|改成|等一下',more):break
            body+=more
            last=other
        if (now-dt.datetime.fromisoformat(last['end'])).total_seconds()<4:continue
        result=interpret(body,dt.datetime.fromisoformat(r['start']))
        if result:yield r['start'],*result

def state():
    return db.kv(KEY) or {}
def insert(items,title,due,origin,todo=None):
    if not title.strip() or len(title)>180:raise HTTPException(400,'请缩短提醒标题')
    key=short(origin)
    if key in items:return key
    for k,v in items.items():
        if (v['title']==title and abs(v['time']-due)<45 and not v['done'] and
            (not todo or not v.get('todo') or todo==v['todo'])):
            if todo:v['todo']=todo
            return k
    items[key]=dict(id=key,title=title,time=due,done=False,todo=todo,created=int(time.time()))
    return key

def tick():
    global TICK
    now=dt.datetime.now()
    since=db.kv(KEY+':since')
    if not since:
        since=now.isoformat(timespec='milliseconds')
        db.put_kv(KEY+':since',since)
    tasks=state()
    before=json.dumps(tasks)
    if qa.listening(qa.DEVICE):
        lo=max(since,db.kv(KEY+':wake') or '',(now-dt.timedelta(minutes=5)).isoformat(timespec='milliseconds'))
        for start,title,due in commands(db.drafts(lo,source=qa.DEVICE),now):
            if due>now:insert(tasks,title,int(due.timestamp()),'voice:'+start)
    marks=db.closed_todos()
    for t in tasks.values():
        if t.get('todo') and marks.get(db.resolve_todo(t['todo'])) in ('done','wrong'):t['done']=True
    if before!=json.dumps(tasks):db.put_kv(KEY,tasks)
    TICK=time.time()

async def loop():
    if not qa.owner():await anyio.sleep_forever()
    while True:
        tick()
        await anyio.sleep(4)

@router.get('/status')
async def status():
    s=db.kv(STATUS) or {}
    return dict(engine='mini',enabled=bool(TICK),tick=TICK,ready=bool(s.get('ready')),last_sync=s.get('last_sync',0),
                list='贾维斯',cloud=s.get('cloud',False),delivery=s.get('delivery',''),count=len(state()))

class Results(BaseModel):
    completed:list[str]=Field(default_factory=list,max_length=500)
    delivered:list[str]=Field(default_factory=list,max_length=500)
    ready:bool
    cloud:bool
    delivery:str=Field(pattern='^(iphone|mini)$')

@router.post('/sync')
async def sync(r:Results):
    if not r.ready or not r.cloud:return {'items':[]}
    now=int(time.time())
    with db.tx() as c:
        items=state()
        changed=False
        for k in set(r.delivered+r.completed):
            t=items.get(k)
            if not t:continue
            if not t.get('sent'):
                t['sent']=now
                changed=True
            if k in r.completed and not t['done']:
                if t.get('todo') and db.todo(t['todo']) and db.resolve_todo(t['todo']) not in db.closed_todos():
                    db.mark_todos([t['todo']],'done')
                t['done']=True
                changed=True
        if changed:db.put_kv(KEY,items,c)
        db.put_kv(STATUS,dict(ready=True,cloud=True,last_sync=now,delivery=r.delivery),c)
    return {'items':[{k:v[k] for k in ('id','title','time','done')} for v in items.values()
                     if not v['done'] and not v.get('sent') and v['time']>now or v['done'] and v.get('sent') and v['id'] in r.delivered and v['id'] not in r.completed][:60]}

@router.get('/panel')
async def panel():
    closed=db.closed_todos()
    tasks=state()
    bound={db.resolve_todo(t['todo']) for t in tasks.values() if t.get('todo')}
    pending=[]
    for row in db.conn().execute("""SELECT c.id,s.body FROM conversations c JOIN summaries s ON c.id=s.conversation
            WHERE c.device=? AND s.status='done' ORDER BY c.start DESC LIMIT 100""",(qa.DEVICE,)):
        todos=json.loads(row[1]).get('todos') or []
        for key,t in zip(db.todo_ids(row[0],todos),todos):
            if t.get('owner')=='我' and t.get('text') and key not in closed and key not in bound:
                pending.append(dict(id=key,title=t['text'],due=t.get('due_date'),when=t.get('due')))
    return dict(pending=pending[:40],tasks=list(tasks.values())[::-1][:40],status=await status(),
                captures=(db.kv(KEY+':shots') or [])[:15])

class Schedule(BaseModel):
    title:str=Field(default='',max_length=180)
    at:int
    todo:str|None=Field(default=None,max_length=250)
@router.post('/schedule')
async def schedule(s:Schedule):
    if not time.time()+30<s.at<time.time()+366*86400:raise HTTPException(400,'请选 30 秒后至一年内的时间')
    title=s.title.strip()
    if s.todo:
        t=db.todo(s.todo)
        if not t or t.get('owner')!='我' or db.resolve_todo(s.todo) in db.closed_todos():raise HTTPException(409,'待办已变更')
        title=t['text']
    items=state()
    key=insert(items,title,s.at,'todo:'+s.todo if s.todo else f'manual:{s.at}:{title}',s.todo)
    db.put_kv(KEY,items)
    return {'id':key}

@router.post('/screenshot')
async def screenshot(request:Request):
    if request.headers.get('content-type','').split(';')[0]!='image/jpeg':raise HTTPException(415)
    data=bytearray()
    async for block in request.stream():
        data+=block
        if len(data)>8*1024*1024:raise HTTPException(413)
    if not data.startswith(b'\xff\xd8'):raise HTTPException(415)
    key=hashlib.sha256(data).hexdigest()[:28]
    old=next((v for v in (db.kv(KEY+':shots') or []) if v['id']==key),None)
    if old:return {'ok':True,'text':old['text']}
    prog=Path.home()/'.local/share/alldayrec/jarvis-tools/recognize'
    try:
        res=await anyio.to_thread.run_sync(lambda:subprocess.run([str(prog)],input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=17))
    except subprocess.TimeoutExpired:raise HTTPException(504,'识别超时')
    if res.returncode:raise HTTPException(422,'图片读取失败')
    text=res.stdout.decode().strip()[:9000]
    folder=T().data/'jarvis-screenshots'
    folder.mkdir(mode=0o700,exist_ok=True)
    path=folder/(key+'.jpg')
    if not path.exists():
        with path.open('wb') as stream:stream.write(data)
        path.chmod(0o600)
    with db.tx() as c:
        shots=db.kv(KEY+':shots') or []
        if not any(v['id']==key for v in shots):
            shots.insert(0,dict(id=key,at=int(time.time()),text=text))
            db.put_kv(KEY+':shots',shots[:100],c)
    return {'ok':True,'text':text}
