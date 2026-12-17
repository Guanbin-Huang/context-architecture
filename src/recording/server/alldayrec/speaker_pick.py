"""Corrections anchored in the recording, independent of mutable draft IDs."""
import datetime as dt
import hashlib
import json
import logging
import secrets
import time

import anyio
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from alldayrec import bank, db, quick_ask, threads
from alldayrec.conversations import IGNORE, GAP_S, MAX_S
from alldayrec.speakers import ANON
from alldayrec.core import conversation_rows, queue_summary, state
from alldayrec.routes_speakers import check_name
from alldayrec.tenant import T

router = APIRouter(prefix="/api/speaker-pick", dependencies=[Depends(quick_ask.guard)])
DEVICE = quick_ask.DEVICE
DEVICES=(DEVICE,)
def prefix(device):
    if device not in DEVICES:raise HTTPException(400,"未知录音来源")
    return "jarvis-speaker:" + device + ":"
PREFIX = prefix(DEVICE)
undo = {}
# A single user confirmation must not wait behind several minutes of
# background diarization. Never allow a burst of manual requests to fan out.
MANUAL_EMBED = anyio.CapacityLimiter(1)
parse = dt.datetime.fromisoformat

def records(device=DEVICE):
    key=prefix(device)
    return [json.loads(r[0]) for r in db.conn().execute(
        "SELECT value FROM kv WHERE key >= ? AND key < ? ORDER BY key DESC", (key,key+"~"))]

def all_records():
    return [dict(r,source=d) for d in DEVICES for r in records(d)]

def sync():
    from alldayrec import voice_calibration
    voice_calibration.refresh(all_records(),DEVICES)

def follow_rename(c,before,rows,target):
    """Carry verified samples when the same person is renamed from the People tab."""
    if before["from"] in ("S?",None):
        return
    for ref in all_records():
        if ref["name"]!=before["from"] or not any(covers(r,ref) for r in rows if r.get("source")==ref["source"]):
            continue
        key=prefix(ref["source"])+ref["start"]
        revision=secrets.token_hex(12)
        before.setdefault("jarvis",[]).append((key,ref,revision))
        db.put_kv(key,dict(ref,name=target if not ANON.fullmatch(target) else "S?",revision=revision),c)

def restore_rename(c,before):
    for key,prior,revision in before.get("jarvis",[]):
        if (db.kv(key) or {}).get("revision")!=revision:
            raise HTTPException(409,"说话人已重新确认，请刷新")
        db.put_kv(key,prior,c)

@router.get("/learning")
async def learning(offset:int=0):
    from alldayrec.voice_learning import summary
    return summary(T(),offset)


@router.get("/calibration")
async def calibration():
    embed = state.get("embed")
    verifier=getattr(T(),"voice_verifier",None)
    extra=verifier.info() if verifier else {"enhanced_ready":False}
    return dict(getattr(T(),"jarvis_calibration",{}),**extra,ios_voice3_seen=getattr(T(),"ios_voice3_seen",None),
                model=getattr(embed,"model",None),calls=getattr(embed,"calls",0))

def match(dia,e,seconds):
    """Require a clear match, never turn an ambiguous nearest neighbour into an identity."""
    if seconds<1 or e is None:
        return None
    v=bank.unit(e)
    scores={}
    for name,sample in getattr(dia,"jarvis_samples",()):
        if len(sample)==len(v):
            scores[name]=max(scores.get(name,0), float(v @ sample))
    if not scores:
        from alldayrec.voice_calibration import supported_owner
        return supported_owner(dia,v,seconds)
    name=max(scores,key=scores.get)
    best=scores.pop(name)
    # CAM++: accept a lower single score only with independent support from
    # an owner template and a large separation from every other person.
    supported = name=="我" and best>=.68 and any(float(v @ p)>=.58 for p in dia.bank)
    if best<.78 and not supported:
        from alldayrec.voice_calibration import supported_owner
        return supported_owner(dia,v,seconds)
    others=[float(v @ p) for k,p in dia.people.items() if k!=name]
    if name!="我":
        others.extend(float(v @ p) for p in dia.bank)
    if best-max([0,*others,*scores.values()])<(.12 if best<.78 else .055):
        return None
    # Do not let a new cross-device match grant voice-command privileges.
    if name=="我" and hasattr(dia,"local_owner_evidence"):
        local=max((float(v@x) for x in dia.local_owner_evidence),default=0.)
        if local<.78 and not (local>=.68 and any(float(v@p)>=.58 for p in dia.bank)):
            return name,min(.69,round(best,3))
        best=min(best,local)
    return name,round(best,3)

def same(a,b):
    l,r=parse(a["start"]),parse(a["end"])
    u,v=parse(b["start"]),parse(b["end"])
    return min(r,v)-max(l,u)>=max(r-l,v-u)*.65 and min(r-l,v-u).total_seconds()>0

def spans(ref):
    return ref.get("members") or [ref]

def covers(r,ref):
    """A new pass can split a turn, or merge several turns from the same group."""
    if not ref.get("members"):
        return same(r,ref)
    a,b=r["start"],r["end"]
    covered=0.
    cursor=a
    for x in ref["members"]:
        if x["start"]>=b:
            break
        left,right=max(cursor,x["start"]),min(b,x["end"])
        if left<right:
            covered+=(parse(right)-parse(left)).total_seconds()
            cursor=right
    return covered > (parse(b)-parse(a)).total_seconds()*.5

def manual(r,refs):
    hits=[x for x in refs if covers(r,x)]
    return hits[0]["name"] if len(hits)==1 else None

def anchor(r):
    return {k:r[k] for k in ("start","end","table")}

def scope(r,incoming=()):
    """Only visible rows. A dormant draft's number may refer to someone else in the final pass."""
    device=r["source"]
    c=db.conn()
    conv=c.execute("SELECT start,end FROM conversations WHERE device=? AND start<=? AND end>=? ORDER BY start DESC LIMIT 1",
                   (device,r["start"],r["start"])).fetchone()
    if conv:
        return [dict(x,table="sentences") for x in c.execute(
            "SELECT start,end,speaker FROM sentences WHERE source=? AND start BETWEEN ? AND ? ORDER BY start",
            (device,*conv))]
    lo,hi=c.execute("""SELECT max(CASE WHEN end<? THEN end END),min(CASE WHEN start>? THEN start END)
                       FROM conversations WHERE device=?""",(r["start"],r["start"],device)).fetchone()
    lo,hi=lo or "",hi or "~"
    done=db.kv("finalized_to:"+device) or ""
    # Reproduce the open conversation boundaries up to this row, including pending drafts.
    rows=[dict(x,table=table) for table in ("sentences","drafts") for x in c.execute(
        "SELECT start,end,speaker FROM "+table+" WHERE source=? AND start>? AND start<? AND start>=?",
        (device,lo,hi,done if table=="drafts" else ""))]
    rows.extend(x for x in incoming if lo<x["start"]<hi)
    part=[]
    for x in sorted(rows,key=lambda v:v["start"]):
        a=parse(x["start"])
        if part and ((a-end).total_seconds()>=GAP_S or (a-begin).total_seconds()>=MAX_S):
            if r["start"]<x["start"]:
                break
            part=[]
        if not part:
            begin=end=a
        if x.get("speaker") not in IGNORE:
            end=max(end,parse(x["end"]))
        part.append(x)
    return part

def selection(r,old):
    if old:
        return old.get("group"),spans(old)
    label=r.get("speaker") or ""
    if label=="S?" or not ANON.fullmatch(label):
        return None,[r]
    members=[x for x in scope(r) if x["table"]==r["table"] and x.get("speaker")==label]
    if not any(x["start"]==r["start"] for x in members):
        raise HTTPException(409,"这句已定稿，请重新点头像")
    return label,members

def resume_ids(grouper,dia,ddia,device=DEVICE):
    """A reload loses centroids. Do not recycle still visible IDs for unrelated voices."""
    opened=grouper.open
    if not opened:
        return
    for table,d in (("drafts",ddia),("sentences",dia)):
        labels=[x[0] for x in db.conn().execute("SELECT DISTINCT speaker FROM "+table+
                " WHERE source=? AND start>=?",(device,opened["start"]))]
        labels.extend(ref["group"] for ref in records(device) if ref.get("group") and
                      any(m["table"]==table and m["start"]>=opened["start"] for m in spans(ref)))
        d.nid=max((int(s[1:]) for s in labels if s and s.startswith("S") and s[1:].isascii() and s[1:].isdigit()),default=0)

def apply(rows,device,table="sentences"):
    if device not in DEVICES or not rows:
        return
    refs=records(device)
    incoming=[dict(r,table=table,source=device) for r in rows]
    for r,x in zip(rows,incoming):
        overlaps=[v for v in refs if covers(r,v)]
        if overlaps:
            if len(overlaps)==1:
                ref=overlaps[0]
                # A final row arriving while undo is available has its own original number.
                item=undo.get((T(),ref["revision"]))
                while item and item[0]>time.monotonic():
                    old=item[1]
                    item[-1].setdefault((table,r["start"]),old.get("name") or r.get("speaker"))
                    item=undo.get((T(),old.get("revision")))
                r["speaker"]=ref["name"]
            continue
        # Draft and final have independent numbering. Follow only this pass's
        # original number within this conversation, never a recycled number.
        candidates=[v for v in refs if v.get("group") and v["group"]==r.get("speaker")
                    and any(m["table"]==table for m in spans(v))]
        if not candidates:
            continue
        part=scope(x,incoming)
        if not part:
            continue
        hits=[v for v in candidates if any(m["end"]>part[0]["start"] and m["start"]<=part[-1]["end"]
                                           for m in spans(v) if m["table"]==table)]
        if len(hits)==1:
            ref=hits[0]
            ref["members"].append(anchor(x))
            ref["members"].sort(key=lambda m:m["start"])
            db.put_kv(prefix(device)+ref["start"],ref)
            r["speaker"]=ref["name"]

class Target(BaseModel):
    source: str | None = None
    start: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}$")
    text: str = Field(min_length=1,max_length=5000)

class Pick(Target):
    name: str = Field(max_length=20)
    revision: str = Field(max_length=48)

class Undo(BaseModel):
    key: str = Field(max_length=48)

def current(a):
    matches=[]
    if a.source and a.source!=DEVICE:raise HTTPException(400,"仅支持安克录音豆")
    for table in ("sentences","drafts"):
        for row in db.conn().execute("SELECT * FROM "+table+" WHERE start=?",(a.start,)):
            if row["text"].strip()!=a.text.strip():continue
            if row["source"]!=DEVICE:
                if not a.source:raise HTTPException(409,"请从安克录音豆的人物页确认这段声音")
                continue
            matches.append(dict(row,table=table))
    if not matches:
        raise HTTPException(409,"这句字幕刚更新了，请重新点头像")
    r=matches[0]
    if r["table"]=="drafts" and r["start"]<(db.kv("finalized_to:"+r["source"]) or ""):
        raise HTTPException(409,"这句已经定稿，请重新点头像")
    return r

def previous(r):
    hits=[x for x in records(r["source"]) if covers(r,x)]
    if len(hits)>1:
        raise HTTPException(409,"定稿合并了多句，请重新选择")
    if not hits and db.kv(prefix(r["source"])+r["start"]):
        raise HTTPException(409,"原句边界已改变，请选择其他片段")
    return hits[0] if hits else {}

@router.get("")
async def names():
    return {"names":list(dict.fromkeys(["我",*[r["name"] for r in all_records() if r["name"]!="S?"],*db.names()]))}

def version(r,old):
    # Reject a sheet opened on a draft that has since become a different final cluster.
    fields=[r["source"],r["table"],r["start"],r["end"],r.get("speaker"),old.get("revision")]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:32]

@router.post("/inspect")
async def inspect(a:Target):
    r=current(a)
    old=previous(r)
    group,members=selection(r,old)
    return {**await names(),"source":r["source"],"speaker":r.get("speaker"),"group":group,"count":len(members),"revision":version(r,old),"learned":bool(old.get("vec"))}

async def sample(r,minimum=1.5):
    if r.get("music") or not state.get("embed"):
        return None
    a,b=parse(r["start"]),parse(r["end"])
    b=min(b,a+dt.timedelta(seconds=10))
    if (b-a).total_seconds()<minimum:
        return None
    try:
        x=await anyio.to_thread.run_sync(quick_ask.clip,int(a.timestamp()*1000),int(b.timestamp()*1000),r["source"],limiter=threads.MEDIA)
        if np.max(np.abs(x.astype(float)))<200:
            return None
        e=await anyio.to_thread.run_sync(state["embed"],x,limiter=MANUAL_EMBED)
        if np.isfinite(e).all() and np.linalg.norm(e)>.01:
            return bank.unit(e).tolist()
    except Exception as ex:
        logging.getLogger("live").warning("Jarvis sample unavailable: %s",type(ex).__name__)
    return None

async def short_group_sample(r,members):
    # A short click corrects the whole group. Teach only from nearby, agreeing
    # final turns; drafts and future automatic additions cannot become evidence.
    if r.get("music") or not 1 <= (parse(r["end"])-parse(r["start"])).total_seconds() < 1.5:
        return None
    candidates=[]
    for x in members:
        if x["table"]!="sentences" or not 2 <= (parse(x["end"])-parse(x["start"])).total_seconds() <= 10:
            continue
        row=db.conn().execute("select end,music from sentences where source=? and start=?",(r["source"],x["start"])).fetchone()
        if row and not row["music"] and row["end"]==x["end"]:
            candidates.append(x)
    if len(candidates)<3:return None
    clicked=await sample(r,1)
    if clicked is None:return None
    vectors=[]
    for m in sorted(candidates,key=lambda x:abs((parse(x["start"])-parse(r["start"])).total_seconds()))[:5]:
        v=await sample(dict(m,source=r["source"]))
        if v is not None and np.dot(v,clicked)>=.45:vectors.append(v)
    if len(vectors)<3:return None
    X=np.asarray(vectors)
    keep=X@bank.unit(np.median(X,axis=0))>=.70
    if keep.sum()<3:return None
    center=bank.unit(X[keep].mean(0))
    return center.tolist() if center@clicked>=.55 else None

def write(ref,old,new,label,restore=None):
    device=ref.get("source",DEVICE)
    changes,prior={},{}
    convs={}
    members=spans(ref)
    lo=(parse(members[0]["start"])-dt.timedelta(seconds=60)).isoformat()
    hi=members[-1]["end"]
    with db.tx() as c:
        if old:
            c.execute("DELETE FROM kv WHERE key=?",(prefix(device)+old["start"],))
        if new:
            db.put_kv(prefix(device)+new["start"],new,c)
        for table in ("sentences","drafts"):
            rows=c.execute("SELECT rowid,start,end,speaker FROM "+table+" WHERE source=? AND start<? AND end>? AND start>=?",
                           (device,hi,members[0]["start"],lo)).fetchall()
            for x in rows:
                if not covers(x,ref):
                    continue
                key=(table,x["start"])
                prior[key]=x["speaker"]
                value=restore.get(key,label) if restore is not None else label
                c.execute("UPDATE "+table+" SET speaker=? WHERE rowid=?",(value,x["rowid"]))
                changes[x["start"]]=value or "S?"
                if table=="sentences":
                    hit=c.execute("SELECT id FROM conversations WHERE device=? AND start<=? AND end>=? LIMIT 1",
                                  (device,x["start"],x["start"])).fetchone()
                    if hit:
                        convs[hit[0]]=None
        for cid in convs:
            conv=convs[cid]=db.conversation(cid)
            conv["participants"]=sorted({x["speaker"] for x in conversation_rows(conv) if x.get("speaker") and x["speaker"] not in IGNORE})
            c.execute("UPDATE conversations SET participants=? WHERE id=?",(json.dumps(conv["participants"]),cid))
            rev="conversation_revision:"+cid
            db.put_kv(rev,(db.kv(rev) or 0)+1,c)
            if conv["start"] >= (dt.date.today()-dt.timedelta(days=3)).isoformat():
                c.execute("DELETE FROM voices WHERE conv=? AND (device='live' OR label IS NULL)",(cid,))
        opened=db.kv("open_conversation:"+device)
        if opened and any(x["start"] in changes for x in opened["sentences"]):
            for x in opened["sentences"]:
                if x["start"] in changes:
                    x["speaker"]=changes[x["start"]]
            db.put_kv("open_conversation:"+device,opened,c)
    sync()
    T().speakers["at"]=0.
    st=T().devices.get(device)
    if st:
        opened=getattr(getattr(st,"jarvis_grouper",None),"open",None)
        for row in st.drafts+(opened["sentences"] if opened else []):
            if row["start"] in changes:
                row["speaker"]=changes[row["start"]]
    for conv in convs.values():
        if T().summaries:
            queue_summary(conv,keep=True)
    return changes,prior

@router.post("/set")
async def assign(a: Pick):
    r=current(a)
    name=a.name.strip()
    if name:
        check_name(name)
        if name in ("未识别","未知","待确认") or any(ord(ch)<32 for ch in name):
            raise HTTPException(400,"请填写真实称呼")
    before=r
    vec=await sample(r) if name else None
    candidates=None
    if name and vec is None and r["table"]=="sentences" and ANON.fullmatch(r.get("speaker") or "") and r.get("speaker")!="S?":
        group,candidates=selection(r,previous(r))
        if group:vec=await short_group_sample(r,candidates)
    r=current(a)
    if any(r.get(k)!=before.get(k) for k in ("table","end","speaker","music")):
        raise HTTPException(409,"字幕已变化，请重新选择")
    old=previous(r)
    if version(r,old)!=a.revision:
        raise HTTPException(409,"这句已在别处修改，请重新打开")
    key=secrets.token_hex(12)
    new=dict(sample_start=r["start"],sample_end=r["end"],source=r["source"],start=old.get("start",r["start"]),end=old.get("end",r["end"]),name=name or "S?",vec=vec,revision=key)
    group,members=selection(r,old)
    if candidates is not None and list(map(anchor,candidates))!=list(map(anchor,members)):
        raise HTTPException(409,"这组字幕已变化，请重新确认")
    if group:
        new.update(group=group,members=[anchor(x) for x in members])
        if name and vec is None and old.get("vec") and old.get("name")==name:
            new.update(vec=old["vec"],sample_start=old.get("sample_start",old["start"]),
                       sample_end=old.get("sample_end",old["end"]))
    # Remember individual confirmations even when this edit updates an entire
    # group. Undo restores the prior record including its exact clicked spans.
    if name and vec is not None and group and old.get("name")==name:
        clicks=list(old.get("clicks",()))
        if old.get("vec"):
            clicks.append([old.get("sample_start",old["start"]),old.get("sample_end",old["end"]),old.get("clicked_chars")])
        new["clicks"]=[p for p in clicks if p[1]<=r["start"] or p[0]>=r["end"]]
    elif name and group and old.get("name")==name:
        new["clicks"]=old.get("clicks",[])
    new["clicked_chars"]=sum(ch.isalnum() for ch in r["text"]) if vec is not None else old.get("clicked_chars")
    changes,prior=write(new,old,new,new["name"])
    now=time.monotonic()
    for k in list(undo):
        if undo[k][0]<now:
            undo.pop(k)
    undo[(T(),key)]=(now+120,old,new,r.get("speaker") or "S?",prior)
    return dict(source=r["source"],name=new["name"],learned=bool(new["vec"]),undo=key,group=group,count=len(members),changes=changes)

@router.post("/undo")
async def revert(a: Undo):
    item=undo.get((T(),a.key))
    if not item or item[0]<time.monotonic():
        raise HTTPException(409,"撤销已过期，请重新选择")
    _,old,new,original,prior=item
    active=db.kv(prefix(new["source"])+new["start"])
    if not active or active["revision"]!=a.key:
        raise HTTPException(409,"这组已经再次修改")
    if old.get("group"):
        old["members"]=active["members"]
    changes,_=write(active,active,old,original,prior)
    undo.pop((T(),a.key))
    return dict(source=new["source"],name=original,group=active.get("group"),count=len(spans(active)),changes=changes)

# The preview is the longest playable utterance. Eligibility uses the group's
# unrounded speech milliseconds; unclustered rows must never share a group.
def review_rows():
    return sorted((r for d in DEVICES for r in device_reviews(d)),
                  key=lambda r:(r["start"],r["conv"]),reverse=True)

def device_reviews(device):
    rows = db.conn().execute("""
    WITH actual AS (
      SELECT c.id AS conv,s.start,s.end,s.speaker,
         CAST(round((julianday(s.end)-julianday(s.start))*86400000) AS INTEGER) AS ms,
         CASE WHEN s.speaker='S?' THEN s.start ELSE s.speaker END AS identity,
         (coalesce(s.music,0) OR length(trim(coalesce(s.text,'')))=0 OR EXISTS (SELECT 1 FROM json_each(m.body,'$.media_spans') x
            WHERE s.start BETWEEN json_extract(x.value,'$.from') AND json_extract(x.value,'$.to'))) AS media
      FROM conversations c JOIN sentences s ON s.source=c.device AND s.start BETWEEN c.start AND c.end
      LEFT JOIN summaries m ON m.conversation=c.id
      WHERE c.device=? AND c.start>'2026-12-14T10:51:40.999'
        AND (s.speaker='S?' OR (s.speaker GLOB 'S[0-9]*' AND substr(s.speaker,2) NOT GLOB '*[^0-9]*'))

    ), ranked AS (
      SELECT *, sum(ms) OVER part AS duration, count(*) OVER part AS total,
        max(media) OVER part AS blocked,
        row_number() OVER (PARTITION BY conv,identity ORDER BY ms DESC,start DESC) AS pos
      FROM actual WINDOW part AS (PARTITION BY conv,identity)
    )
    SELECT conv,start,end,speaker,ms,duration,total FROM ranked
    WHERE pos=1 AND duration>3000 AND blocked=0 ORDER BY start DESC,conv DESC
    """,(device,)).fetchall()
    # A previously reset group retains its own boundaries in the correction ledger.
    # Only offer those members from their original row editor, never as individuals.
    resets = {m['start'] for ref in records(device) if ref.get('group') and ref['name']=='S?' for m in spans(ref)}
    return [dict(r,device=device) for r in rows if r["speaker"]!='S?' or r["start"] not in resets]

def review_stamp(row):
    return hashlib.sha256(json.dumps(list(row.values()) if isinstance(row,dict) else list(row)).encode()).hexdigest()[:24]

# Feedback affects only visibility of review cards. Do not write labels or enrollment.
FEEDBACK="jarvis:review:choices:1"
POLICY="jarvis:review:daily:1"

def stable_id(row):
    # Anonymous speaker numbers are meaningful only inside their own conversation.
    unit=row["start"] if row["speaker"]=="S?" else row["speaker"]
    return row["conv"]+"|"+unit

def voice_index(rows):
    lookup={(r["conv"],r["speaker"]):stable_id(r) for r in rows if r["speaker"]!="S?"}
    vecs={}
    protected=[]
    def unit(v):
        v=np.asarray(v,dtype=np.float32)
        if v.shape==(192,) and np.isfinite(v).all() and np.linalg.norm(v)>.01:
            return bank.unit(v)
    for conv,label,blob in db.conn().execute("SELECT v.conv,v.label,v.e FROM voices v JOIN conversations c ON c.id=v.conv WHERE c.device=? AND v.e IS NOT NULL AND v.label!='S?'",(DEVICE,)):
        key=lookup.get((conv,label))
        if key:
            v=unit(db.vec(blob))
            if v is not None:vecs[key]=v
        elif label and not ANON.fullmatch(label):
            v=unit(db.vec(blob))
            if v is not None:protected.append(v)
    from alldayrec.routes_speakers import owner_bank
    for raw in [*bank.recorder_owner(owner_bank()).values(),*(x[1] for x in bank.recorder_people().values()),
                *(r["vec"] for r in all_records() if r.get('vec') and r['name']!='S?')]:
        v=unit(raw)
        if v is not None:protected.append(v)
    return vecs,protected

def score_ignored(rows,choices,trained,vecs,protected):
    # Count different conversations, never multiple samples from the same conversation.
    refs=[key for key in trained if choices.get(key)=='ignore' and key in vecs]
    if len(refs)<3:return set()
    protected=protected+[vecs[k] for k,v in choices.items() if v=='restore' and k in vecs]
    guard=np.stack(protected) if protected else None
    sources=np.stack([vecs[k] for k in refs])
    convs=[k.split('|',1)[0] for k in refs]
    output=set()
    for row in rows:
        key=stable_id(row)
        if key in choices or key not in vecs:continue
        x=vecs[key]
        if guard is not None and float(np.max(guard@x))>=.65:continue
        hits={convs[i] for i in np.flatnonzero(sources@x>=.82) if convs[i]!=row['conv']}
        if len(hits)>=3:output.add(key)
    return output

def review_daily(now):
    day=(now-dt.timedelta(hours=4)).date().isoformat()
    if (db.kv(POLICY) or {}).get("day")==day:return
    choices=db.kv(FEEDBACK) or {}
    rows=review_rows()
    manual=[r for r in rows if choices.get(stable_id(r))=='ignore']
    vecs,protected=voice_index(rows) if manual else ({},[])
    refs=[stable_id(r) for r in manual if stable_id(r) in vecs]
    # Snapshot just the manual references, never use auto decisions as evidence.
    auto=score_ignored(rows,choices,refs,vecs,protected)
    db.put_kv(POLICY,dict(day=day,trained=refs,manual=len(manual),matched=len(auto),
        sessions=len({k.split('|',1)[0] for k in refs}),at=now.isoformat(timespec='seconds')))

def decisions(rows):
    choices=db.kv(FEEDBACK) or {}
    policy=db.kv(POLICY) or {}
    refs=policy.get("trained",[])
    reasons={k:"manual" for k,v in choices.items() if v=='ignore'}
    if len(refs)>=3:
        vecs,protected=voice_index(rows)
        # A restored example immediately protects itself and closely related samples.
        for k in score_ignored(rows,choices,refs,vecs,protected):
            reasons[k]='auto'
    return reasons,policy

class ReviewChoice(BaseModel):
    key:str=Field(min_length=24,max_length=24)
    action:str

@router.post("/review-choice")
async def review_choice(payload:ReviewChoice):
    if payload.action not in ('ignore','restore'):
        raise HTTPException(400,"无效选择")
    rows=review_rows()
    row=next((r for r in rows if review_stamp(r)==payload.key),None)
    if row is None:raise HTTPException(409,"声音已更新，请刷新列表")
    key=stable_id(row)
    choices=db.kv(FEEDBACK) or {}
    if choices.get(key)!=payload.action:
        if payload.action=='restore' and key not in decisions(rows)[0]:
            raise HTTPException(409,'声音已在待确认列表')
        choices[key]=payload.action
        db.put_kv(FEEDBACK,choices)
    return dict(action=payload.action)

def review_page(offset,ignored=False,device=None):
    rows=review_rows()
    reasons,policy=decisions(rows)
    hidden=sum(stable_id(r) in reasons for r in rows)
    pending=len(rows)-hidden
    rows=[r for r in rows if (stable_id(r) in reasons)==ignored]
    counts={d:sum(r["device"]==d for r in rows) for d in DEVICES}
    if device is not None:
        if device not in DEVICES:raise HTTPException(400,"未知录音来源")
        rows=[r for r in rows if r["device"]==device]
        # Useful, single-speaker examples first. Manual order/ignore state never depends on a prediction.
        rows.sort(key=lambda x:not (2500<=x["ms"]<=10000))
    offset=max(0,min(offset,max(0,(len(rows)-1)//20)*20))
    items=[]
    for row in rows[offset:offset+20]:
        start=row["start"]
        end=min(parse(row["end"]),parse(start)+dt.timedelta(seconds=10))
        items.append(dict(key=review_stamp(row),clip_start=start,clip_end=end.isoformat(timespec="milliseconds"),
            label=row["speaker"],device=row["device"],seconds=row["duration"]/1000,count=row["total"],
            reason=reasons.get(stable_id(row))))
    return dict(items=items,total=len(rows),counts=counts,offset=offset,ignored=hidden,pending=pending,review_day=policy.get('day'),
                reviewed_sessions=policy.get('sessions',0))

@router.get("/review")
async def review(offset:int=0,ignored:bool=False,device:str|None=None,ui:str="",request:Request=None):
    result=await anyio.to_thread.run_sync(review_page,offset,ignored,device,limiter=threads.DB)
    verifier=getattr(T(),"voice_verifier",None)
    if verifier:
        info=verifier.info()
        result.update(enhanced_by_device=info["enhanced_by_device"],enhanced_pending=info["enhanced_pending"])
    # Delivery indication for this build. Never retain the UA or any device ID.
    if request and ui=="voice3":
        ua=request.headers.get("user-agent","")
        if "AllDayRecApp/" in ua and "(ios)" in ua:
            T().ios_voice3_seen=dt.datetime.now().isoformat(timespec="seconds")
    return result


class ReviewPick(BaseModel):
    key: str = Field(max_length=24)
    name: str = Field(min_length=1,max_length=20)

@router.post("/review")
async def confirm_review(a:ReviewPick):
    rows=review_rows()
    row=next((r for r in rows if review_stamp(r)==a.key),None)
    if not row or not a.name.strip() or stable_id(row) in decisions(rows)[0]:
        raise HTTPException(409,"这段声音已更新，请重新试听")
    sentence=db.conn().execute("SELECT * FROM sentences WHERE source=? AND start=?",(row["device"],row['start'])).fetchone()
    r=dict(sentence,table="sentences")
    old=previous(r)
    group,members=selection(r,old)
    if len(members)!=row['total'] or (r['speaker']=='S?' and group):
        raise HTTPException(409,"这组发言已变化，请在完整记录里逐句核对")
    return await assign(Pick(source=r["source"],start=r['start'],text=r['text'],name=a.name,revision=version(r,old)))
