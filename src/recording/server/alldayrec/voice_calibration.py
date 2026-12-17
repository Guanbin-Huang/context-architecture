"""Build extra per-person reference vectors from human confirmations, locally on the Mini."""
import datetime as dt
import json
from collections import defaultdict
from zoneinfo import ZoneInfo

import anyio
import numpy as np

from alldayrec import bank, db
from alldayrec.routes_speakers import owner_bank
from alldayrec.tenant import T

ZONE=ZoneInfo("Asia/Shanghai")
HOURS=(4,10,16,22)

def next_run(now):
    day=now.replace(minute=0,second=0,microsecond=0)
    for hour in HOURS:
        at=day.replace(hour=hour)
        if at>now:
            return at
    return day.replace(hour=HOURS[0])+dt.timedelta(days=1)

def fit(examples):
    """Keep a compact consensus only with three distinct agreeing clips; reject ambiguous matches."""
    grouped=defaultdict(list)
    for name,vec in examples:
        if not name or name=='S?' or vec is None:
            continue
        v=np.asarray(vec,dtype=np.float32)
        if v.ndim!=1 or not v.size or not np.isfinite(v).all() or np.linalg.norm(v)<.01:
            continue
        group=grouped[(name,len(v))]
        if len(group)>=48:
            continue
        v=bank.unit(v)
        if all(float(v@u)<.9999 for u in group):
            group.append(v)
    centers=[]
    for (name,n),vectors in grouped.items():
        if len(vectors)<3:
            continue
        mat=np.stack(vectors)
        center=bank.unit(np.median(mat,axis=0))
        keep=mat@center >= bank.BANK_MIN
        if keep.sum()<max(3,len(mat)*.6):
            continue
        center=bank.unit(mat[keep].mean(axis=0))
        if any(center@v >= .78-.055 for (other,size),xs in grouped.items() if other!=name and size==n for v in xs):
            continue
        centers.append((name,center.astype(np.float32)))
    return centers,sum(map(len,grouped.values()))

def prototype_bank(entries):
    # One vote per distinct, manually confirmed example. Keep recent examples by device.
    groups=defaultdict(list)
    for device,name,raw in entries:
        if not name or name=="S?" or raw is None:continue
        x=np.asarray(raw,dtype=np.float32)
        if x.shape!=(192,) or not np.isfinite(x).all() or np.linalg.norm(x)<.01:continue
        x=bank.unit(x)
        group=groups[(device,name)]
        if len(group)<48 and all(float(x@y)<.9999 for y in group):
            group.append(x)
    by_source={}
    others=[]
    for (device,name),vectors in groups.items():
        if name=="我":
            by_source[device]=np.stack(vectors)
        else:
            others.extend(vectors)
    negatives=np.stack(others) if others else np.empty((0,192))
    models={}
    for device,mat in by_source.items():
        # Recomputed from the latest labels on every correction and scheduled refresh.
        # A similar known speaker raises the floor; it can never reduce it.
        nearest=(mat@negatives.T).max(axis=1) if len(negatives) else np.zeros(len(mat))
        models[device]=(mat,np.maximum(.56,nearest+.14))
    return models,negatives

def supported_owner(dia,v,seconds):
    """Supplemental captions only. Never authorize actions with these scores."""
    if seconds<1.5 or len(v)!=192:return None
    models,negative=getattr(dia,'jarvis_owner',({},None))
    if not models:return None
    source=getattr(dia,'jarvis_device',None)
    other=max([0.,*(float(x@v) for n,x in dia.people.items() if n!="我")])
    if negative is not None and len(negative):other=max(other,float(np.max(negative@v)))
    for device,(mat,floor) in models.items():
        if len(mat)<2:continue
        sims=mat@v
        i=int(np.argmax(sims))
        first=float(sims[i])
        local=device==source
        if first<max(floor[i],.56 if local else .65) or first-other<(.17 if local else .22):
            continue
        # Two distinct exemplars must agree. A single accidental click cannot lower the bar.
        second=float(np.partition(sims,-2)[-2])
        if second>=(.42 if local else .53) and first+second>=(1.0 if local else 1.20):
            return "我",min(.69,round(first,3))
    return None

def refresh(refs,device):
    from alldayrec.voice_verify import ANKER
    devices=(ANKER,)
    refs=[r for r in refs if r.get("source", ANKER)==ANKER]
    direct=[(r["name"],np.asarray(r["vec"],np.float32)) for r in refs if r.get("vec") and r["name"]!="S?"]
    entries=[(r.get("source",devices[0]),r["name"],r["vec"]) for r in refs if r.get("vec") and r["name"]!="S?"]
    for source in devices:
        for name,blob in db.conn().execute("""
            SELECT name,e FROM (
              SELECT e.name,e.e,row_number() OVER (PARTITION BY e.name ORDER BY s.start DESC) AS rn
              FROM enrolled e JOIN sentences s ON s.rowid=e.row AND e.name=s.speaker
              WHERE s.source=? AND coalesce(s.music,0)=0 AND e.e IS NOT NULL
            ) WHERE rn<=48""",(source,)):
            entries.append((source,name,db.vec(blob)))
    confirmed=db.kv('me_centroids') or {}
    original=owner_bank() if confirmed else {}
    if confirmed:
        ids={x.split('|')[0] for xs in confirmed.values() for x in xs}
        origin=dict(db.conn().execute("SELECT id,device FROM conversations WHERE id IN (SELECT value FROM json_each(?))",
                                      (json.dumps(sorted(ids)),)))
        for key,members in confirmed.items():
            sources={origin.get(x.split('|')[0]) for x in members}
            if key in original and len(sources)==1 and next(iter(sources)) in devices:
                entries.append((next(iter(sources)),"我",original[key]))
    # Local confidence is derived only from the pre-existing device's own evidence.
    local={}
    rivals={}
    for d in devices:
        device_centers,_=fit([(name,x) for src,name,x in entries if src==d])
        other_vectors=[bank.unit(x) for src,name,x in entries if src==d and name not in ("我","S?")
                       and np.asarray(x).shape==(192,)]
        rivals[d]=np.stack(other_vectors) if other_vectors else None
        enrolled_here=[np.asarray(r["vec"],np.float32) for r in refs if r.get("vec")
                       and r["name"]=="我" and r.get("source",devices[0])==d]
        local[d]=tuple(enrolled_here+[v for n,v in device_centers if n=="我"])
    centers,n=fit([(name,x) for _,name,x in entries])
    # The user may have corrected an entire short group from the People screen.
    # Stop using its vector as soon as even one of the selected rows changes.
    for value, in db.conn().execute("SELECT value FROM kv WHERE key GLOB 'jarvis-confirmed-group:*' ORDER BY rowid DESC LIMIT 192"):
        proof=json.loads(value)
        if proof["source"] not in devices:continue
        starts=proof["starts"]
        count=db.conn().execute("SELECT count(*) FROM sentences WHERE source=? AND start IN (SELECT value FROM json_each(?)) AND speaker='我' AND coalesce(music,0)=0",
                                (proof["source"],json.dumps(starts))).fetchone()[0]
        if count==len(starts) and count:
            entries.append((proof["source"],"我",proof["vec"]))
    models,negative=prototype_bank(entries)
    active=tuple(direct+centers)
    tenant=T()
    for dia in tenant.dias:
        dia.local_owner_evidence=local.get(getattr(dia,"jarvis_device",devices[0]),())
        dia.local_rivals=rivals.get(getattr(dia,"jarvis_device",None))
        if getattr(dia,"jarvis_device",None)!=ANKER:
            dia.jarvis_owner=({},None)
            dia.jarvis_samples=()
            continue
        dia.jarvis_owner=(models,negative)
        dia.jarvis_samples=active
    now=dt.datetime.now(ZONE)
    from alldayrec import voice_verify
    voice_verify.refresh(tenant,refs)
    from alldayrec import voice_learning
    voice_learning.refresh(tenant,refs)
    tenant.jarvis_calibration=dict(strategy=voice_verify.VERSION,devices=list(devices),
        owner_templates=sum(len(x[0]) for x in models.values()),
        owner_by_device={k:len(models[k][0]) if k in models else 0 for k in devices},
        daily="04:00",interval_hours=6,samples=n,profiles=len(centers),
        last_run=now.isoformat(timespec="seconds"),next_run=next_run(now).isoformat(timespec="seconds"),
        readers=len(tenant.dias))

async def loop():
    from alldayrec import speaker_pick
    while True:
        speaker_pick.sync()
        try:
            await anyio.to_thread.run_sync(speaker_pick.review_daily,dt.datetime.now(ZONE))
        except Exception:
            import logging
            logging.getLogger("live").exception("review feedback update deferred")
        due=next_run(dt.datetime.now(ZONE))
        # Check the wall clock after sleep or a clock adjustment. Missed runs coalesce.
        while (left:=(due-dt.datetime.now(ZONE)).total_seconds())>0:
            await anyio.sleep(min(left,300))
