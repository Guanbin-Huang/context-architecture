"""iPhone samples, keyed by capture time. Location never goes into transcripts, prompts or application logs."""
import bisect
import datetime as dt
import json
import math
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from alldayrec import db,quick_ask

DEVICE=quick_ask.DEVICE
PREFIX="jarvis-location:"+DEVICE+":"
ZONE=ZoneInfo("Asia/Shanghai")
INTERVAL=1800
WINDOW=INTERVAL*1000
router=APIRouter(prefix="/api/recording-place",dependencies=[Depends(quick_ask.guard)])

def millis(stamp):
    t=dt.datetime.fromisoformat(stamp)
    return int((t if t.tzinfo else t.replace(tzinfo=ZONE)).timestamp()*1000)
def stamp(ms):
    return dt.datetime.fromtimestamp(ms/1000,ZONE).replace(tzinfo=None).isoformat(timespec="milliseconds")
def key(ms):
    return PREFIX+f"{ms:013d}"

class Point(BaseModel,allow_inf_nan=False,extra="forbid"):
    device:str
    at_ms:int
    lat:float=Field(ge=-90,le=90)
    lon:float=Field(ge=-180,le=180)
    accuracy_m:float=Field(ge=0,le=100000)
    session:str=Field(default="",max_length=80)
    place:str|None=Field(default=None,max_length=100)

@router.post("/point")
async def point(p:Point):
    now=int(time.time()*1000)
    if p.device!=DEVICE or not now-14*86400000<=p.at_ms<=now+60000:
        raise HTTPException(400,"无效的设备或采样时间")
    with db.tx() as c:
        old=db.kv(key(p.at_ms))
        if not old:
            db.put_kv(key(p.at_ms),p.model_dump(exclude_none=True),c)
    return {"ok":True,"at_ms":p.at_ms}

@router.get("/status")
async def status():
    hw=db.device_status(DEVICE) or {}
    t=millis(hw['at']) if hw.get('at') else 0
    now=int(time.time()*1000)
    c=db.conn()
    events=c.execute("""SELECT at,json_extract(data,'$.kind'),json_extract(data,'$.file') FROM device_log
        WHERE device=? AND at>=? AND json_extract(data,'$.kind') IN
        ('bean_file','bean_record','bean_stop','bean_pause','connect','disconnect')
        ORDER BY at DESC""",(DEVICE,stamp(now-48*3600000)))
    session=""
    reconnected=resumed=False
    for at,kind,file in events:
        if kind=='bean_stop' or (kind=='disconnect' and not reconnected) or (kind=='bean_pause' and not resumed):break
        if kind=='connect':reconnected=True
        if kind=='bean_record':resumed=True
        if kind=='bean_file' and isinstance(file,int) and file>0:
            session=str(file)
            break
    # Reports from the original app can retain the recording flag during pause and catch-up.
    # Require a fresh upload of recent live audio and a known recording file as well.
    newest=c.execute("SELECT start_ms,received_ms,seconds FROM pieces WHERE device=? AND start_ms>=? ORDER BY start_ms DESC LIMIT 1",
                     (DEVICE,now-600000)).fetchone()
    live_window=min(600000, max(90000,((hw.get("live_behind_s") or 0)+80)*1000))
    active=bool(session and newest and newest[1] and 0<=now-newest[1]<85000 and
                -10000<=now-newest[0]<=live_window and newest[0]>=int(session)*1000-5000 and
                0<=now-t<90000 and hw.get("recording") is True and not hw.get("paused")
                and hw.get("connected") is not False and hw.get("xfer_live") is not False and hw.get("rssi") is not None)
    row=db.conn().execute("SELECT max(key) FROM kv WHERE key>=? AND key<?",(PREFIX,PREFIX+"~")).fetchone()
    return {"device":DEVICE,"recording":active,"session":session if active else "","observed_at_ms":t,"interval_s":INTERVAL,
            "last_point_ms":int(row[0][len(PREFIX):]) if row[0] else None}

# Keep names independent of original fixes. Never promote a nearby match to an anchor.
APPLE="jarvis-apple-name:"+DEVICE+":"
LOCAL="jarvis-local-name:"+DEVICE+":"
STREET="jarvis-apple-street:"+DEVICE+":"
EXTRA="jarvis-apple-nearby:"+DEVICE+":"
RADIUS=18
STREET_RADIUS=18

def administrative(label):
    return label.endswith(("省","市","区","县","街道","乡","镇")) and not label.endswith(("园区","小区","社区"))

def anchors(street=False,precise=False):
    rows=db.conn().execute("""SELECT n.key,n.value,p.value FROM kv n
        JOIN kv p ON p.key=?||substr(n.key,-13)
        WHERE n.key BETWEEN ? AND ? OR n.key BETWEEN ? AND ? OR n.key BETWEEN ? AND ? ORDER BY n.key DESC""",
        (PREFIX,LOCAL,LOCAL+"~",APPLE,APPLE+"~",STREET,STREET+"~"))
    result=[]
    for k,name,raw in rows:
        label=json.loads(name)
        if street and k.startswith(APPLE):continue
        if precise and k.startswith(STREET) and administrative(label) and not db.kv(EXTRA+k[-13:]):continue
        result.append((k.startswith(LOCAL),k.startswith(STREET),label,json.loads(raw)))
    return result

def distance(a,b):
    dy=math.radians(a["lat"]-b["lat"])
    dx=math.radians(a["lon"]-b["lon"])
    h=math.sin(dy/2)**2+math.cos(math.radians(a["lat"]))*math.cos(math.radians(b["lat"]))*math.sin(dx/2)**2
    return 12742000*math.asin(math.sqrt(min(1,h)))

def match(p,names):
    best=None
    closest=None
    for local,detailed,label,anchor in names:
        exact=anchor["at_ms"]==p["at_ms"]
        if not exact and (not local and p.get("place") or max(anchor["accuracy_m"],p["accuracy_m"])>100):continue
        if abs(p["lat"]-anchor["lat"])>0.00046:continue
        d=distance(p,anchor)
        if d>(STREET_RADIUS if detailed else RADIUS):continue
        if detailed and (closest is None or d<closest[0]):
            closest=(d,anchor["at_ms"])
        rank=(not local,not detailed,administrative(label),not exact,d)
        if best is None or rank<best[0]:best=(rank,local,label,anchor["at_ms"])
    if best:
        _,local,label,at=best
        p.update(place=label,named_by="local" if local else "apple",name_at=at)
    if closest:p['detail_ms']=closest[1]
    return p

@router.get("/unnamed")
async def unnamed(before:int|None=None,street:bool=False,precise:bool=False):
    if before is not None and not 0<before<10000000000000:raise HTTPException(400,"采样时间无效")
    names=anchors(street,precise)
    # Rotate past a failed lookup so one unresolved sample cannot block the queue.
    boundary=key(before) if before else PREFIX+"~"
    for lo,hi in [(PREFIX,boundary),(boundary,PREFIX+"~")]:
        for row in db.conn().execute("SELECT value FROM kv WHERE key>=? AND key<? ORDER BY key DESC",(lo,hi)):
            p=json.loads(row[0])
            if not match(p,names).get('place'):
                return {"point":{k:p[k] for k in ("lat","lon","at_ms")}}
    return {"point":None}

class Name(BaseModel,extra="forbid"):
    at_ms:int=Field(gt=0,lt=10000000000000)
    place:str=Field(max_length=100)

class Candidate(BaseModel,extra="forbid"):
    title:str=Field(min_length=1,max_length=60)
    road:str=Field(max_length=60)
    meters:int=Field(ge=0,le=100)

class AppleName(Name):
    area:str=Field(default="",max_length=80)
    nearby:list[Candidate]=Field(default_factory=list,max_length=8)

def save_name(req,local,street=False,precise=False):
    label=" ".join(req.place.split())
    if not label or (local and len(label)>60):raise HTTPException(400,"请填写有效地点")
    with db.tx() as c:
        p=db.kv(key(req.at_ms))
        if not p or p["device"]!=DEVICE:raise HTTPException(404,"找不到对应的实测点")
        match(p,anchors(street,precise))
        if local:
            at=p["name_at"] if p.get("named_by")=="local" else req.at_ms
            db.put_kv(LOCAL+str(at),label,c)
        elif not p.get("place"):
            target=(STREET if street else APPLE)+str(req.at_ms)
            old=db.kv(target)
            if old and old!=label:db.put_kv("jarvis-area:"+DEVICE+":"+str(req.at_ms),old,c)
            db.put_kv(target,label,c)
            if precise and isinstance(req,AppleName):
                db.put_kv(EXTRA+str(req.at_ms),{"area":req.area,"nearby":[x.model_dump() for x in req.nearby]},c)
    return {"ok":True}

@router.post("/apple")
async def apple(req:AppleName,street:bool=False,precise:bool=False):return save_name(req,False,street,precise)

@router.post("/name")
async def name(req:Name):return save_name(req,True)


def estimate(t,times,points):
    """Interpolate between fresh neighbours of one recording, otherwise carry the nearest up to 30 minutes."""
    i=bisect.bisect_left(times,t)
    near=points[max(0,i-1):i+1]
    if not near:
        return {"kind":"pending"}
    p=min(near,key=lambda x:abs(x['at_ms']-t))
    gap=abs(p['at_ms']-t)
    if gap>WINDOW:
        return {"kind":"pending"}
    result=dict(anchor_ms=p['at_ms'],named_by=p.get('named_by'),kind='measured' if gap<=1000 else 'nearest',at=stamp(p['at_ms']),
                lat=p['lat'],lon=p['lon'],accuracy_m=p['accuracy_m'])
    if p.get('place'):
        result['place']=p['place']
    if gap>1000 and len(near)==2:
        a,b=near
        span=b['at_ms']-a['at_ms']
        if span<=WINDOW+300000 and a.get('session') and a.get('session')==b.get('session'):
            ratio=(t-a['at_ms'])/span
            dx=(b['lon']-a['lon']+180)%360-180
            result.update(kind='interpolated',lat=a['lat']+ratio*(b['lat']-a['lat']),
                          lon=(a['lon']+ratio*dx+180)%360-180,
                          accuracy_m=max(a['accuracy_m'],b['accuracy_m']),
                          interval=[stamp(a['at_ms']),stamp(b['at_ms'])])
            if a.get('place')!=b.get('place'):
                result.pop('place',None)
                result.pop('named_by',None)
            if not result.get('place') or distance(a,b)>RADIUS:
                result.pop('anchor_ms',None)
    return result

def locations(starts):
    data={}
    times={}
    for start in set(starts):
        if not start:continue
        if start.startswith("c"):
            row=db.conn().execute("SELECT start FROM conversations WHERE id=? AND device=?",(start,DEVICE)).fetchone()
            if not row:continue
            times[start]=millis(row[0])
        else:
            try:times[start]=millis(start)
            except (ValueError,OverflowError,TypeError):continue
    if not times:return data
    points=[json.loads(x[0]) for x in db.conn().execute(
        "SELECT value FROM kv WHERE key BETWEEN ? AND ? ORDER BY key",
        (key(min(times.values())-WINDOW-300000),key(max(times.values())+WINDOW+300000)))]
    names=anchors()
    for p in points:match(p,names)
    at=[p['at_ms'] for p in points]
    first=db.conn().execute("SELECT min(key) FROM kv WHERE key BETWEEN ? AND ?",(PREFIX,PREFIX+"~")).fetchone()[0]
    # An explicit owner confirmation is bounded. It is never a GPS fix or an interpolation anchor.
    confirmed=db.kv("jarvis-confirmed-place:"+DEVICE)
    ref=None
    if confirmed and max(times.values())>=confirmed["from"] and min(times.values())<=confirmed["until"]:
        ref=db.kv(key(confirmed["anchor"]))
    details={}
    def enrich(loc,point):
        at=point.get('detail_ms')
        if not at:return
        if at not in details:details[at]=db.kv(EXTRA+str(at)) or {}
        loc.update(details[at])
    samples={p['at_ms']:p for p in points}
    for k,t in times.items():
        loc=estimate(t,at,points)
        if (ref and confirmed["from"]<=t<=confirmed["until"] and
            loc["kind"] in ("pending","nearest") and ref["device"]==DEVICE):
            loc=dict(kind="confirmed",at=stamp(ref["at_ms"]),lat=ref["lat"],lon=ref["lon"])
            match(ref,names)
            loc.update(anchor_ms=ref["at_ms"],named_by=ref.get("named_by"))
            if ref.get("place"):loc['place']=ref['place']
        if first and t<int(first[len(PREFIX):])-1000 and loc['kind']!='confirmed':
            loc={"kind":"before"}
        if loc.get("anchor_ms"):
            enrich(loc,ref if loc["kind"]=="confirmed" else samples[loc["anchor_ms"]])
        data[k]=dict(loc,start=stamp(t))
    return data

def attach(rows,source='source'):
    if not quick_ask.owner():return rows
    wanted=[r for r in rows if r.get(source)==DEVICE and r.get("start")]
    values=locations([r["start"] for r in wanted])
    for r in wanted:
        r["location"]=values.get(r["start"],{"kind":"pending"})
    return rows

class Lookup(BaseModel):
    starts:list[str]=Field(max_length=150)

@router.post("/lookup")
async def lookup(req: Lookup):
    starts=[k for k in req.starts if len(k)<=64]
    if not starts:return {"locations":{}}
    keys=','.join(['?']*len(starts))
    rows=db.conn().execute(f"""SELECT start FROM (
        SELECT start,source FROM sentences WHERE start IN ({keys})
        UNION ALL SELECT start,source FROM drafts WHERE start IN ({keys}))
        GROUP BY start HAVING count(source)=count(*) AND min(source)=? AND max(source)=?""",
          [*starts,*starts,DEVICE,DEVICE])
    allowed=[r[0] for r in rows]+[k for k in starts if k.startswith('c')]
    return {"locations":locations(allowed)}
