"""Local, per-recorder adaptive speaker profiles. Labels are the only supervision.
Only sample references, decisions and evaluation counts persist in this layer.
A missing or stale profile cannot override the standard transcription path.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import hashlib
import logging
import json
import secrets

import anyio
import numpy as np

from alldayrec import db, threads, voice_verify as vv
from alldayrec.speakers import ANON

log = logging.getLogger("live")
KEY = "jarvis-speaker-learning:v1"
CARD = "jarvis-learning-card:"
BATCH = 5
MIN_CHARS = 11
TARGET = .95
WINDOW = 64
# score, minimum second independent match, separation from a competing voice
RULES = ((.61,.51,.14), (.55,.46,.10), (.49,.41,.08))


@dataclass(frozen=True)
class Sample:
    uid: str
    person: str
    session: str
    proof: vv.Proof
    text: str = ""
    confirmed: bool = True

    @property
    def long(self):
        return self.confirmed and len(self.text)>=MIN_CHARS

    @property
    def device(self):
        return self.proof.source

    @property
    def profile(self):
        return self.device + ":" + self.person


def remember_card(c,before,conv,frm,to):
    # Store only the preview (or the unique individual sentence) of an explicit card.
    # Bind at most its one actual preview; subsequent automatic group members are never evidence.
    if not to or ANON.fullmatch(to) or conv.get("device") not in vv.DEVICES:return
    hit=c.execute("""SELECT s.source,s.start,s.end,s.id FROM voices v JOIN sentences s
        ON s.start=v.clip_start AND s.source=? AND s.speaker=v.label
        WHERE v.conv=? AND v.label=? AND s.rowid IN (SELECT value FROM json_each(?))
        AND coalesce(s.music,0)=0 AND v.e IS NOT NULL""",
        (conv["device"],before["conv"],frm,json.dumps(before["rows"]))).fetchone()
    if not hit and len(before["rows"])==1:
        hit=c.execute("""SELECT source,start,end,id FROM sentences
             WHERE rowid=? AND source=? AND speaker=? AND coalesce(music,0)=0""",
             (before["rows"][0],conv["device"],frm)).fetchone()
    if not hit:return
    key=CARD+secrets.token_hex(12)
    before["learning_card"]=key
    db.put_kv(key,dict(device=hit[0],a=hit[1],b=hit[2],sid=hit[3],conv=before["conv"],name=to),c)


def finalized(tenant,device,recs):
    # A click on an open conversation becomes eligible as soon as its final rows are committed.
    if not recs or not getattr(tenant,"tg",None) or tenant.id!="main" or device not in vv.DEVICES:return
    verifier=getattr(tenant,"voice_verifier",None)
    if verifier is None:return
    from alldayrec import speaker_pick
    refs=speaker_pick.all_records()
    if any(r.get("source")==device and any(c["start"]<r.get("sample_end",r["end"]) and r.get("sample_start",r["start"])<=c["end"] for c in recs)
           for r in confirmed_clips(refs)):
        refresh(tenant,refs)


def normalized(text):
    return "".join(ch.lower() for ch in text or "" if ch.isalnum())


def confirmed_clips(refs):
    for r in refs:
        yield r
        for a,b,size in r.get("clicks",()):
            yield dict(r,sample_start=a,sample_end=b,clicked_chars=size)


def recordings(refs):
    """One verified clip per direct edit; People entries must still own the exact row.
    Half-open time spans prevent draft/final, re-clicks and group mates counting twice.
    """
    c = db.conn()
    raw = []
    for r in confirmed_clips(refs):
        name = r.get("name")
        if not r.get("vec") or not name or ANON.fullmatch(name) or r.get("source") not in vv.DEVICES:
            continue
        start = r.get("sample_start",r["start"])
        end = r.get("sample_end",r["end"])
        # Final boundaries can move slightly from a clicked draft.
        matches = c.execute("""SELECT start,end,speaker,music,text FROM sentences
            WHERE source=? AND start<? AND end>? AND start>=?""",
            (r["source"],end,start,vv.lower_bound(start))).fetchall()
        best,words,anchor=0.,"",None
        for a,b,who,music,text in matches:
            overlap = (datetime.fromisoformat(min(end,b))-datetime.fromisoformat(max(a,start))).total_seconds()
            if music or (who!=name and overlap>.3):
                anchor=None
                break
            if who==name and overlap>=1.0 and overlap>best:
                best,words,anchor=overlap,normalized(text),a
        if r.get("clicked_chars") is not None and r["clicked_chars"]<MIN_CHARS:words=""
        if anchor is None:
            continue
        conv = c.execute("""SELECT id FROM conversations WHERE device=? AND start<? AND end>=?
            ORDER BY start DESC LIMIT 1""",(r["source"],end,start)).fetchone()
        if conv:
            raw.append((r["source"],start,end,name,conv[0],r.get("revision",""),words,anchor))
    for row in c.execute("""SELECT DISTINCT s.source,s.start,s.end,e.name,e.conv,s.text
        FROM enrolled e JOIN sentences s ON s.rowid=e.row AND s.speaker=e.name
        JOIN conversations c ON c.id=e.conv AND c.device=s.source AND s.start BETWEEN c.start AND c.end
        WHERE s.source=? AND e.e IS NOT NULL AND coalesce(s.music,0)=0""",vv.DEVICES):
        if row[3] and not ANON.fullmatch(row[3]):
            raw.append((*row[:5],"ledger",normalized(row[5]),row[1]))
    for key,value in c.execute("SELECT key,value FROM kv WHERE key GLOB 'jarvis-learning-card:*'"):
        r=json.loads(value)
        if r["device"] not in vv.DEVICES:continue
        name=r.get("name","我")
        row=c.execute("""SELECT s.text FROM sentences s JOIN conversations cv ON s.source=cv.device
                WHERE cv.id=? AND s.id=? AND s.source=? AND s.start=? AND s.end=?
                AND s.start BETWEEN cv.start AND cv.end AND s.speaker=? AND coalesce(s.music,0)=0""",
                (r['conv'],r['sid'],r['device'],r['a'],r['b'],name)).fetchone()
        if row:
            raw.append((r['device'],r['a'],r['b'],name,r['conv'],key,normalized(row[0]),r['a']))
    out=[]
    end_at={}
    anchors=set()
    # Prefer the explicitly selected row over the automatically populated ledger.
    explicit={(r[0],r[7]) for r in raw if r[5]!="ledger"}
    for dev,a,b,name,conv,revision,words,anchor in sorted(raw,key=lambda r:(r[0],r[1],r[5]=="ledger")):
        if revision=="ledger" and (dev,anchor) in explicit:continue
        unique_row=(dev,anchor) not in anchors
        if (datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()<1.5:
            continue
        if a<end_at.get(dev,""):
            continue
        anchors.add((dev,anchor))
        end_at[dev]=b
        uid=hashlib.blake2s(repr((dev,a,b,name)).encode(),digest_size=16).hexdigest()
        out.append(Sample(uid,name,conv,vv.Proof(dev,a,b,name=="我",revision),words,revision!="ledger" and unique_row))
    return tuple(out)


class Model:
    """The centroid and nearest clips must agree. Repeated frames are one vote."""
    def __init__(self,items,rule):
        self.refs=np.stack(items)
        self.center=vv.unit(self.refs.mean(axis=0))
        self.rule=rule

    def value(self,v):
        scores=np.sort(self.refs@v)[-3:]
        return .5*float(self.center@v)+.5*float(scores.mean()),float(scores[-2])

    def accepts(self,v,rival):
        a,b,c=RULES[self.rule]
        score,second=self.value(v)
        return score>=a and second>=b and score-rival>=c


def unique(samples,features):
    kept=[]
    vectors=[]
    for s in samples:
        v=features.get(s.uid)
        if v is None or not np.isfinite(v).all() or any(float(v@q)>=.997 for q in vectors):
            continue
        kept.append(s)
        vectors.append(v)
    return kept


def evaluate(positives,others,features,support,*,long_only=False):
    """Withhold a whole conversation. An impostor's own identity may not veto itself.
    Evaluate all three conservative operating points on identical data, strictest first.
    """
    held=positives[-WINDOW:]
    rivals=others[-2*WINDOW:]
    selected=set(support)
    folds={}
    hits=[0]*len(RULES)
    wrong=[0]*len(RULES)
    n=m=0
    sessions=set()
    people=set()
    for own,items in ((True,held),(False,rivals)):
        for x in items:
            if long_only and own and not x.long:continue
            if x.session not in folds:
                train_rows=[t for t in positives if t.uid in selected and t.session!=x.session]
                mat=[features[t.uid] for t in train_rows]
                language=Diction([t for t in positives if t.long and t.session!=x.session]) if long_only else None
                folds[x.session]=(Model(mat,0) if len(mat)>=2 else None,language)
            model,language=folds[x.session]
            if model is None:
                continue
            sample=features[x.uid]
            # Strong open-set check. A held-out negative is never in the comparison gallery.
            comp=max([0.,*(float(features[t.uid]@sample) for t in rivals
                           if t.session!=x.session and t.person!=x.person)])
            score,second=model.value(sample)
            bonus=language.support(x.text) if language else 0.
            if own:
                n+=1
                sessions.add(x.session)
            else:
                m+=1
                people.add(x.person)
            tally=hits if own else wrong
            for j,(a,b,c) in enumerate(RULES):
                tally[j]+=int(score+bonus>=a and second>=b and score-comp>=c)
    return [dict(n=n,hits=hits[j],neg=m,wrong=wrong[j],sessions=len(sessions),others=len(people))
            for j in range(len(RULES))]


def rank(r):
    # Missed or ineligible held-out sentences never improve this ranking.
    return (r["hits"],-r["wrong"])


def grade(row):
    if row["n"]<5 or row["sessions"]<2:return "sessions"
    if row["neg"]<5:return "controls"
    return "tested"


def ready(r):
    return r["n"]>=20 and r["sessions"]>=4 and r["neg"]>=20 and r["others"]>=2 and not r["wrong"] and r["hits"]>=TARGET*r["n"]


def train(old,pos,neg,f,expired=frozenset(),bootstrap=False):
    """Replay coalesced confirmations in batches, never counting the tail as a full round."""
    # Entries aging out of the bounded window still have valid labels. They are not withdrawals.
    if expired and old:
        old=dict(old)
        for k in ("seen","controls","pending","tested_controls"):
            if k not in old:continue
            old[k]=[uid for uid in old.get(k,[]) if uid not in expired]
    if bootstrap:
        old = {}  # Process imported confirmations in the same complete batches as live ones.
    known=set(old.get('seen',()))
    available={x.uid:x for x in pos}
    past=[available[uid] for uid in old.get("seen",()) if uid in available]
    new=[x for x in pos if x.uid not in known]
    state=old
    if not new:return advance(state,past,neg,f)
    while new:
        slots=max(1,BATCH-len(set(state.get("pending",())) & {x.uid for x in past}))
        if state.get("paused"):slots=1
        past+=new[:slots]
        new=new[slots:]
        state=advance(state,past,neg,f)
    return state


def advance(old,pos,neg,f):
    """One person on one recorder, one evaluation step.
    New speakers start in shadow mode. Only strictly better, clean candidates replace a serving profile.
    """
    ids=[s.uid for s in pos]
    ids_set=set(ids)
    other_ids={s.uid for s in neg}
    p=dict(old)
    previous=set(old.get("seen",()))
    previous_neg=set(old.get("controls",()))
    evaluated_neg=set(old.get("tested_controls",previous_neg))
    fresh=[x for x in pos if x.uid not in previous]
    new_neg=[x for x in neg if x.uid not in previous_neg]
    active=old.get("active",[])
    # When validation evidence is withdrawn, recompute the decision from remaining labels.
    # A discarded, untested clip cannot invalidate the last evaluation.
    revoked=(previous-ids_set-set(old.get("pending",())))|(evaluated_neg-other_ids)
    reset=bool((set(active)-ids_set) or (revoked and (active or p.get("last"))))
    if reset:
        # A revoked winner must never be kept as a fallback.
        p={"version":old.get("version",0),"rounds":old.get("rounds",0)}
        active=[]
    support=[f[uid] for uid in active]
    frozen=bool(p.get("paused"))
    model=Model(support,p["rule"]) if len(support)>=2 else None
    alarm=False
    if model:
        # Check new examples BEFORE adding them to a profile. Never use an example as its own veto.
        alarm=any(model.accepts(f[x.uid],0.) for x in new_neg)
        if frozen:
            recent=list(p.get('recent',[]))
            for x in fresh:
                other=max([0.,*(float(f[y.uid]@f[x.uid]) for y in neg)])
                recent.append(int(not model.accepts(f[x.uid],other)))
                if sum(recent[-5:])>=2:alarm=True
            p["recent"]=recent[-5:]
    pending=[uid for uid in p.get("pending",[]) if uid in ids_set]
    pending.extend(x.uid for x in fresh if x.uid not in pending)
    if reset:
        # Withdrawing a consumed click returns the remaining tail to the queue.
        qualified=[x.uid for x in pos if x.long]
        pending=qualified[len(qualified)//BATCH*BATCH:]
    p.update(seen=ids,controls=sorted(other_ids),pending=pending)
    if not reset and p.get("last") and "tested_controls" not in p:
        p["tested_controls"]=sorted(evaluated_neg)
    if frozen and not alarm:
        # Continue to measure every five long confirmations without replacing a good frozen model.
        if len(pending)<BATCH:
            return p
        score=evaluate(pos,neg,f,active)[p["rule"]]
        if ready(score):
            p.update(rounds=p.get("rounds",0)+1,last=score,pending=[],state="paused",tested_controls=sorted(other_ids))
            return p
        alarm=True
    if alarm:
        p.update(paused=False,streak=0,recent=[],resumes=p.get("resumes",0)+1)
    # Preserve an already evaluated profile on migration. An
    # invalidation or a false match still forces immediate protective action.
    if len(ids)<BATCH and not (p.get("last") and not reset and not alarm):
        p.pop("last",None)
        p.update(state="collecting",active=[],pending=ids,streak=0,paused=False)
        return p
    if not (alarm or reset or len(pending)>=BATCH):
        return p
    # Retry a blocked batch only when the evidence changes.
    if not alarm and not reset and ids==old.get("seen") and sorted(other_ids)==old.get("controls"):
        return p
    carry=pending[len(pending)//BATCH*BATCH:]
    # Never train a new serving model on the next incomplete batch.
    held_back=set(carry)
    training=[x for x in pos if x.uid not in held_back]
    training_ids=[x.uid for x in training][-WINDOW:]
    choices=evaluate(training,neg,f,training_ids)
    state=grade(choices[0])
    if state!="tested":
        p.pop("last",None)
        # One completed batch can wait for a later conversation or controls.
        # Count subsequent confirmations toward the next five, even while blocked.
        p.update(state=state,streak=0,paused=False,pending=pending if len(pending)>=BATCH else ids)
        if alarm or reset:p["active"]=[]
        return p
    p.update(rounds=p.get("rounds",0)+1,pending=carry,paused=False,tested_controls=sorted(other_ids))
    candidate=max(range(len(choices)),key=lambda i:(-choices[i]['wrong'],*rank(choices[i]),-i))
    best=choices[candidate]
    current=evaluate(training,neg,f,active)[p["rule"]] if model else None
    if current and (current["wrong"] or grade(current)!="tested" or current["hits"]<.7*current["n"]):
        active=[]
        current=None
    if not best["wrong"] and best["hits"]>=TARGET*best["n"] and (not current or rank(best)>rank(current)):
        active=training_ids
        p.update(active=active,rule=candidate,version=p.get("version",0)+1)
        current=best
    if active and alarm and new_neg:
        proposed=Model([f[u] for u in active],p["rule"])
        if any(proposed.accepts(f[x.uid],0.) for x in new_neg):active=[]
    if not active:
        p.update(active=[],state="review",last=best,streak=0)
        return p
    p.update(state="learning",last=current)
    p["streak"]=p.get("streak",0)+1 if ready(current) and not alarm and not reset else 0
    if p["streak"]>=2:
        p.update(paused=True,state="paused",recent=[])
    return p


class Diction:
    """Character bigrams trained only on confirmed sentences. Kept in RAM.
    Provide bounded support only for acoustic near-matches, never authorize an action."""
    def __init__(self, rows):
        self.pairs=Counter()
        for row in rows:
            self.pairs.update(set(zip(row.text,row.text[1:])))

    def support(self,text):
        # Language is never evidence on its own. At least two recurring
        # bigrams in otherwise strong speech can contribute at most .02.
        if len(text)<MIN_CHARS:return 0.
        pairs=set(zip(text,text[1:]))
        shared=sum(self.pairs[p]>=2 for p in pairs)
        return .02 if shared>=2 and shared>=.15*len(pairs) else 0.


class Gallery:
    """Immutable while a worker uses it. A new snapshot invalidates any in-flight labels."""
    def __init__(self):
        self.models={}
        self.veto={}
        self.diction={}
        self.candidates={}

    def decide(self,source,v,text=""):
        profiles=self.models.get(source,{})
        if not profiles:return None
        veto=self.veto[source]
        values={name:float((mat@v).max()) for name,mat in veto.items()}
        hits=[]
        for name,model in profiles.items():
            rival=max([0.,*(x for k,x in values.items() if k!=name)])
            score,second=model.value(v)
            a,b,c=RULES[model.rule]
            if second<b or score-rival<c:continue
            if score>=a or (score>=a-.02 and name in self.diction and
                    score+self.diction[name].support(normalized(text))>=a):
                hits.append(name)
        return hits[0] if len(hits)==1 else None


def plan(samples,features,history,expired=frozenset(),bootstrap=False):
    by=defaultdict(list)
    for x in samples:
        if x.device == vv.ANKER: by[x.profile].append(x)
    batch={key:unique(rows,features) for key,rows in by.items()}
    table={}
    items=[]
    gallery=Gallery()
    for key,pos in batch.items():
        person,device=by[key][0].person,by[key][0].device
        neg=[x for alt,group in batch.items() if key!=alt for x in group if x.device==device]
        previous=dict(history.get(key,{}))
        # Only human-confirmed long lines advance the new cadence. Previously
        # evaluated support stays usable but is never counted as a fresh click.
        long_rows=[x for x in pos if x.long]
        eligible={x.uid for x in long_rows}
        if "long_base" not in previous:
            seen=previous.get("seen",[])
            pending=set(previous.get("pending",()))
            previous["long_base"]=[u for u in seen if u not in pending and u not in eligible]
            previous["seen"]=[u for u in seen if u not in pending or u in eligible]
            # Only an unfinished group of qualified clicks carries over.
            prior_long=[u for u in seen if u in eligible]
            previous["pending"]=prior_long[len(prior_long)//BATCH*BATCH:]
        base=set(previous["long_base"])
        selected=[x for x in pos if x.long or x.uid in base]
        state=train(previous,selected,neg,features,expired,bootstrap)
        state["long_base"]=[u for u in previous["long_base"] if u in state["seen"]]
        pending=[u for u in state["pending"] if u in eligible]
        state["pending"]=pending
        # Even when no independent session is available, fit a candidate on
        # each complete group. The serving model still requires verification.
        remainder=len(pending)%BATCH
        tail=set(pending[-remainder:]) if remainder else set()
        index={x.uid:x for x in long_rows}
        complete=[index[u] for u in state["seen"] if u in index and u not in tail][-WINDOW:]
        report=None
        if len(complete)>=BATCH:
            ids={x.uid for x in complete}
            support=[x for x in selected if x.uid in ids or x.uid in base][-WINDOW:]
            # An unseen dialogue supplies neither acoustic nor text evidence.
            # Validate the actual serving voice, including a retained winner,
            # against the newly completed sentences. No tuning on this report.
            rule=state.get("rule",2)
            candidate=Model([features[x.uid] for x in support],rule)
            language=Diction(complete)
            gallery.candidates[person]=(candidate,language)
            serving=state.get("active") or [x.uid for x in support]
            validation=[x for x in selected if x.uid in ids or x.uid in serving]
            report=evaluate(validation,neg,features,serving,long_only=True)[rule]
            if (state.get("active") and grade(report)=="tested" and report["n"]==len(complete)
                    and not report["wrong"] and report["hits"]>=TARGET*report["n"]):
                gallery.diction[person]=language
        last_group=previous.get("long_group",[])
        group=[x.uid for x in complete]
        streak=previous.get("long_streak",0)
        if not report or not ready(report) or person not in gallery.diction:
            streak=0
        elif len(set(group)-set(last_group))>=BATCH:
            # Coalescing several edits must not skip a qualifying round.
            added=len(set(group)-set(last_group))
            if added>=2*BATCH and len(group)>=20+BATCH:
                recent=set(group[-BATCH:])
                prior=[x for x in validation if x.uid not in recent]
                prior_score=evaluate(prior,neg,features,set(serving)-recent,long_only=True)[rule]
                streak=int(ready(prior_score) and prior_score["n"]==len(group)-BATCH)
            streak=min(streak+1,2)
        state.update(long_group=group,long_streak=streak)
        table[key]=state
        if pos:
            gallery.veto.setdefault(device,{})[person]=np.stack([features[x.uid] for x in pos])
        active=state.get("active")
        if active:
            gallery.models.setdefault(device,{})[person]=Model([features[k] for k in active],state["rule"])
        waiting=BATCH-remainder
        items.append(dict(name=person,device=device,valid=len(pos),sessions=len({s.session for s in pos}),
            long_valid=len(long_rows),long_sessions=len({x.session for x in long_rows}),
            language_samples=len(complete) if person in gallery.candidates else 0,
            long_test=report,language_active=person in gallery.diction,stable=streak>=2,
            state=state['state'],rounds=state.get('rounds',0),remaining=waiting,
            active=bool(active),version=state.get("version",0),last=state.get("last"),
            streak=state.get('streak',0),resumes=state.get("resumes",0)))
    items.sort(key=lambda a:(a['name']!='我',-a['valid'],a['name'],a['device']))
    return table,items,gallery


def bounded(samples,history):
    # Bound the computational gallery without expiring a frozen winner as new data arrives.
    by=defaultdict(list)
    for x in samples:
        if x.device == vv.ANKER: by[x.profile].append(x)
    need=set()
    for key,group in by.items():
        old=history.get(key,{})
        need.update(old.get("active",()))
        need.update(old.get("pending",()))
        # Include late edits to old recordings, even outside the rolling
        # evaluation window. Only hashes, never audio, are kept in the index.
        if not old or "catalog" in old:
            catalog=set(old.get("catalog",()))
            need.update(x.uid for x in group if x.uid not in catalog)
        need.update(x.uid for x in group[-WINDOW:])
    return [x for x in samples if x.device==vv.ANKER and x.uid in need]



class DirectMatch:
    """Caption support from independent clicks, without training a cross-session profile."""
    def __init__(self, pairs, other_cam, other_voice):
        self.cam = Model([a for a, b in pairs], 2)
        self.voice = Model([b for a, b in pairs], 0)
        self.other_cam = other_cam
        self.other_voice = other_voice

    def accepts(self, cam, voice):
        return (self.voice.accepts(voice, float((self.other_voice @ voice).max()))
                and self.cam.accepts(cam, float((self.other_cam @ cam).max())))


def direct_matches(refs, cache, items):
    """Use paired CAM++ and ReDimNet only for as-yet untested guests.
    The verifier cache already excludes music, overlapping clicks and revoked references.
    No group mates or automatically inferred names contribute examples.
    """
    result = {}
    tested = {(i["device"], i["name"]) for i in items
              if i["active"] or i["state"] not in ("collecting", "sessions")}
    for device in vv.DEVICES:
        groups = defaultdict(list)
        for r in refs:
            name = r.get("name")
            if r.get("source") != device or not r.get("vec") or not name or ANON.fullmatch(name):
                continue
            a, b = r.get("sample_start", r["start"]), r.get("sample_end", r["end"])
            proof = vv.Proof(device, a, b, name == "我", r.get("revision", ""))
            if proof not in cache or (datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds() < 1.5:
                continue
            cam = np.asarray(r["vec"], dtype=np.float32)
            voice = cache[proof]
            if cam.shape != (192,) or any(cam@x >= .997 or voice@y >= .997 for x,y,_ in groups[name]):
                continue
            groups[name].append((cam, voice, proof))
        if len(groups.get("我", ())) < 3:
            continue
        for name, entries in groups.items():
            if name == "我" or (device, name) in tested or len(entries) < 4:
                continue
            own = {proof for _,_,proof in entries}
            rivals = [v for k,v in cache.items() if k.source == device and k not in own]
            other = [x for n, examples in groups.items() if n != name for x,_,_ in examples]
            if len(rivals) < 8 or len(other) < 3:
                continue
            a, b = np.stack(other), np.stack(rivals)
            pairs = [(x,y) for x,y,_ in entries]
            # Every click must independently match the rest in both models.
            if not all(DirectMatch(pairs[:i]+pairs[i+1:], a, b).accepts(x,y)
                       for i,(x,y) in enumerate(pairs)):
                continue
            model = DirectMatch(pairs, a, b)
            if not any(model.voice.accepts(v, 0.) for v in rivals):
                result.setdefault(device, {})[name] = model
    return result


class Coach:
    def __init__(self):
        self.generation=0
        self.busy=False
        self.failed=False
        self.cache={}
        self.items=[]
        self.gallery=Gallery()
        self.direct={}

    def schedule(self,verifier,refs,tenant):
        self.generation+=1
        self.gallery=Gallery()
        self.direct={}
        self.failed=False
        self.request=(verifier,refs)
        if not self.busy:
            self.busy=True
            tenant.tg.start_soon(self.work,name="speaker-profile-review")

    async def work(self):
        try:
            while True:
                generation=self.generation
                verifier,refs=self.request
                try:
                    while verifier.busy and generation==self.generation:
                        await verifier.ready.wait()
                    if generation!=self.generation:continue
                    saved=db.kv(KEY)
                    history=saved or {}
                    samples=await anyio.to_thread.run_sync(recordings,refs,limiter=threads.DB)
                    if generation!=self.generation:continue
                    wanted=bounded(samples,history)
                    data={}
                    for x in wanted:
                        if generation!=self.generation:break
                        v=verifier.cache.get(x.proof)
                        if v is None:v=self.cache.get(x.uid)
                        if v is None:
                            try:
                                v=await anyio.to_thread.run_sync(vv.extract,x.proof,limiter=threads.INFER)
                            except Exception as ex:
                                log.warning("unavailable speaker sample (%s)",type(ex).__name__)
                                continue
                            await anyio.sleep(.015)
                        data[x.uid]=v
                    if generation!=self.generation:continue
                    missing={x.profile for x in wanted if x.uid not in data and
                             x.uid in history.get(x.profile,{}).get("seen",())}
                    expired={x.uid for x in samples}-{x.uid for x in wanted}
                    expired.update(x.uid for x in wanted if x.uid not in data)
                    table,items,gallery=await anyio.to_thread.run_sync(plan,wanted,data,history,expired,saved is None)
                    if generation!=self.generation:continue
                    direct = direct_matches(refs, verifier.cache, items)
                    catalog=defaultdict(list)
                    for x in samples:
                        if x.profile in table and (x.uid in data or x.uid in expired):catalog[x.profile].append(x.uid)
                    for key,row in table.items():row["catalog"]=catalog[key]
                    for key,prior in history.items():
                        if not key.startswith(vv.ANKER+":") or key in missing:
                            table[key]=prior
                    if table!=saved:db.put_kv(KEY,table)
                    self.direct=direct
                    self.gallery=gallery
                    self.items=items
                    self.cache=data
                    return
                except Exception:
                    if generation!=self.generation:continue
                    self.gallery=Gallery()
                    self.direct={}
                    self.failed=True
                    log.exception("profile review unavailable; using original labeling")
                    return
        finally:
            self.busy=False

    def predict(self,verifier,source,x,cam=None,text=""):
        gen=self.generation
        gallery=self.gallery
        adaptive = source in gallery.models and len(x) >= 24000
        direct = self.direct.get(source) if cam is not None and len(x) >= 16000 else None
        if not (adaptive or direct):return None
        pcm=x[:vv.MAX_SEC*16000]
        if np.max(np.abs(pcm.astype(np.float32)))<200:return None
        key=(source,hashlib.blake2b(pcm.tobytes(),digest_size=16).digest())
        with verifier.lock:v=verifier.queries.get(key)
        if v is None:
            # When "我" has no enrollment on this device V4 may not have computed it.
            v=vv.embedding(pcm)
        name=gallery.decide(source,v,text) if adaptive else None
        if direct and not name:
            hits = [n for n, model in direct.items() if model.accepts(cam, v)]
            if len(hits) == 1:
                name = hits[0]
        if name and gen==self.generation and gallery is self.gallery:
            return (gen,name)
        return None


def refresh(tenant,refs):
    if tenant.id!="main" or not tenant.tg:return
    verifier=getattr(tenant,"voice_verifier",None)
    if verifier is None:return
    if not hasattr(verifier,'learning'):verifier.learning=Coach()
    verifier.learning.schedule(verifier,refs,tenant)


def summary(tenant,offset=0):
    coach=getattr(getattr(tenant,'voice_verifier',None),'learning',None)
    rows=coach.items if coach and not coach.failed and not coach.busy else []
    offset=max(0,min(offset,max(0,(len(rows)-1)//20)*20))
    return dict(direct_profiles=sum(map(len,coach.direct.values())) if coach else 0,
                batch=BATCH,min_chars=MIN_CHARS,target=TARGET,offset=offset,total=len(rows),items=rows[offset:offset+20],
                busy=bool(coach and coach.busy),failed=bool(not coach or coach.failed))
