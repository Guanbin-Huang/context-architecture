"""Local, caption-only owner verification. Enrollment is rebuilt from active human corrections.
Never persist a test voice, pool automatic predictions, or increase wake-word permissions.
"""
from __future__ import annotations
from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
import hashlib
import logging
import os
import json
import threading
import time
import anyio
import numpy as np

from alldayrec import db, infer, threads
from alldayrec.tenant import T

log=logging.getLogger("live")
VERSION="jarvis-voice-v4"
ANKER=(os.environ.get("JARVIS_DEVICE") or "unconfigured")
DEVICES=(ANKER,)
RDM="redimnet2-b6.onnx"
RDM_SHA="0a17d6472e4e7a31ffe254858574f6f1203acd5a5fa9a153a12556f4aaa72d81"
MAX_SEC=6
def unit(v):
    norm=float(np.linalg.norm(v))
    if not np.isfinite(norm) or norm<1e-6:raise ValueError("empty voice")
    return (v/norm).astype(np.float32)

def create_model(file,checksum):
    import onnxruntime as ort
    path=infer.DIR/file
    if infer.sha(path)!=checksum: raise ValueError("verification model digest")
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=2
    opts.inter_op_num_threads=1
    opts.enable_cpu_mem_arena=False
    opts.add_session_config_entry("session.intra_op.allow_spinning","0")
    return ort.InferenceSession(str(path),opts,providers=["CPUExecutionProvider"])

@lru_cache(maxsize=1)
def redim():
    return create_model(RDM,RDM_SHA)

def embedding(x):
    w=x[:MAX_SEC*16000].astype(np.float32)/32768
    return unit(redim().run(None,{"wav":w[None]})[0][0])

@dataclass(frozen=True)
class Proof:
    source: str
    start: str
    end: str
    own: bool
    revision: str

def lower_bound(start):
    # Final turns fit within the engine's 300 s window. Include an extra
    # window for timestamps adjusted at a seam, using the start index.
    from alldayrec.segmenter import CHUNK_S
    return (datetime.fromisoformat(start)-timedelta(seconds=2*CHUNK_S)).isoformat(timespec="milliseconds")


def proofs(refs):
    # Use the single explicitly played/clicked excerpt. Same-label neighbours are NOT training examples.
    c=db.conn()
    rows=[]
    for r in refs:
        source=r.get("source")
        if source not in DEVICES or not r.get("vec") or r.get("name") in (None,"","S?"):continue
        a=r.get("sample_start",r["start"])
        b=r.get("sample_end",r["end"])
        if (datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()<1.:continue
        if c.execute("SELECT 1 FROM sentences WHERE start>=? AND start<? AND source=? AND end>? AND music=1 LIMIT 1",
                     (lower_bound(a),b,source,a)).fetchone():continue
        rows.append(Proof(source,a,b,r["name"]=="我",r.get("revision","")))
    # The enrolled ledger, unlike an inferred speaker field, requires human confirmation.
    for dev,a,b in c.execute("""SELECT source,start,end FROM (
            SELECT s.source,s.start,s.end,row_number() OVER (PARTITION BY s.source ORDER BY s.start DESC) AS n
            FROM enrolled e CROSS JOIN sentences s
            ON s.rowid=e.row AND s.speaker=e.name
            JOIN conversations cv ON cv.id=e.conv AND cv.device=s.source AND s.start BETWEEN cv.start AND cv.end
            WHERE s.source=? AND e.name!='我' AND e.name!='S?' AND coalesce(s.music,0)=0
            AND e.e IS NOT NULL) WHERE n<=48""",DEVICES):
        rows.append(Proof(dev,a,b,False,'ledger'))
    selected=[]
    counts=Counter()
    for r in sorted(rows,key=lambda x:x.start,reverse=True):
        if counts[r.source,r.own]>=48:continue
        if any(x.source==r.source and x.start<r.end and x.end>r.start for x in selected):continue
        selected.append(r)
        counts[r.source,r.own]+=1
    return tuple(selected)

def extract(proof):
    from alldayrec.quick_ask import clip
    a,b=(round(datetime.fromisoformat(z).timestamp()*1000) for z in (proof.start,proof.end))
    x=clip(a,min(b,a+MAX_SEC*1000),proof.source)
    if len(x)<16000 or np.max(np.abs(x.astype(np.float32)))<200:
        raise ValueError("weak sample")
    # The live verifier may already have analyzed exactly this waveform.
    # Reuse only its embedding, never a previous name or authorization decision.
    verifier=getattr(T(),"voice_verifier",None)
    if verifier is not None:
        key=(proof.source,hashlib.blake2b(x.tobytes(),digest_size=16).digest())
        with verifier.lock:
            known=verifier.queries.get(key)
        if known is not None:return known
    return embedding(x)

class Pool:
    def __init__(self,entries):
        self.groups={}
        # Each distinct human example has at most one vote.
        for dev in DEVICES:
            vectors=[]
            for key,v in entries.items():
                if key.own and key.source==dev and all(float(x@v)<.997 for x in vectors):
                    vectors.append(v)
            if vectors:
                m=np.stack(vectors)
                self.groups[dev]=(m,unit(m.mean(0)))
        self.others={}
        for dev in DEVICES:
            rivals=[v for key,v in entries.items() if not key.own and key.source==dev]
            if rivals:self.others[dev]=np.stack(rivals)
        self.counts={k:len(v[0]) for k,v in self.groups.items()}
    def compare(self,source,v):
        mat,center=self.groups[source]
        top=np.sort(mat@v)[-3:]
        other=float(np.max(self.others[source]@v)) if source in self.others else 0.
        score=.5*float(center@v)+.5*float(top.mean())
        return score,score-other,float(top[-2])

    def match(self,source,v,seconds,music=False,cam_support=False,context=None):
        if self.counts.get(source,0)<3 or seconds<.40:return False
        score,gap,second=self.compare(source,v)
        if len(self.others.get(source,()))<3:
            return score>=(.65 if music else .56) and second>=.45 and gap>=.16
        if music:
            if score>=.60 and second>=.49 and gap>=.18:return True
        elif seconds<.75:
            if score>=.49 and second>=.39 and gap>=.12:return True
            # For clipped syllables, both the original and its bounded, unoccupied
            # margin must prefer the owner. A clear mismatch is never rescued.
            if context is None or score<.40 or second<.36 or gap<.10:return False
            extended=embedding(context)
            if float(extended@v)<.70:return False
            support,delta,next_best=self.compare(source,extended)
            return support>=.49 and delta>=.12 and next_best>=.39
        else:
            # Strong separation from other confirmed speakers can support a moderately low absolute score.
            if second>=.32 and ((score>=.40 and gap>=.06) or (score>=.36 and gap>=.11)):return True
            if cam_support and score>=.46 and second>=.42 and gap>=.01:return True
        # A short turn can be cut off at a syllable. Require consistent timbre and
        # a stronger second decision using only an available, bounded audio margin.
        if context is None or seconds>2.5 or score<.33 or gap<.04:return False
        extend=embedding(context)
        if float(extend@v)<.68:return False
        support,delta,next_best=self.compare(source,extend)
        return (support>=(.55 if music else .46) and delta>=(.20 if music else .12)
                and next_best>=(.42 if music else .36))

PLUS="redimnet2-plus-v4.onnx"
PLUS_SHA="567e20568262b39b1d78fb34d0b783759ce33a8033fb6fdc0436a6bd315e17ec"

@lru_cache(maxsize=1)
def plus_model():
    return create_model(PLUS,PLUS_SHA)

def plus_embedding(x):
    wave=x[:MAX_SEC*16000].astype(np.float32)/32768.
    return unit(plus_model().run(None,{"waveform":wave[None]})[0][0])

@dataclass(frozen=True)
class DirectReference:
    source: str
    start: str
    end: str
    segments: tuple
    pcm: str
    owner: tuple

def current_reference(data,refs):
    """A personal setup recording is valid only while both the active bank and the explicit row agree."""
    from alldayrec.routes_speakers import owner_bank
    path=data/'voice4-reference.json'
    if not path.is_file():return None
    meta=json.loads(path.read_text())
    active=owner_bank().get('self')
    if active is None or hashlib.sha256(active.tobytes()).hexdigest()!=meta["owner"]:return None
    source,a,b=meta["source"],meta["start"],meta["end"]
    if source!=ANKER or not 1<=(datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()<=30:return None
    if any(r.get("source")==source and r.get("name")!="我" and any(
            m["start"]<b and m["end"]>a for m in (r.get("members") or [r])) for r in refs):
        return None
    row=db.conn().execute("""SELECT speaker,coalesce(music,0) FROM sentences
                               WHERE source=? AND start=? AND end=?""",(source,a,b)).fetchone()
    if not row or row[0]!="我" or row[1]:return None
    return DirectReference(source,a,b,tuple(tuple(pair) for pair in meta["segments"]),meta["pcm"],tuple(active.tolist()))

@dataclass(frozen=True)
class ReferenceModels:
    source: str
    primary: np.ndarray
    plus: np.ndarray
    components: np.ndarray

    @classmethod
    def build(cls,ref):
        from alldayrec.quick_ask import clip
        a,b=(round(datetime.fromisoformat(t).timestamp()*1000) for t in (ref.start,ref.end))
        x=clip(a,b,ref.source)
        if hashlib.sha256(x.tobytes()).hexdigest()!=ref.pcm:
            raise ValueError("reference audio changed")
        if not 1<=len(ref.segments)<=10 or not all(0<=o and 1000<=n<=6000 and
                (o+n)*16<=len(x) for o,n in ref.segments):
            raise ValueError("invalid reference ranges")
        windows=[x[o*16:(o+n)*16] for o,n in ref.segments]
        def average(matrix):
            return unit(np.average(matrix,axis=0,weights=[n for o,n in ref.segments]))
        # Verify the actual ranges against the original enrollment, not just the overall file.
        cam=infer.embedder()
        reconstructed=average(np.stack([cam(w) for w in windows]))
        if not float(reconstructed@np.asarray(ref.owner))>.9999:
            raise ValueError("enrollment windows do not match the active owner")
        # One setup recording is one reference, independent of its number of windows.
        primary=average(np.stack([embedding(w) for w in windows]))
        vectors=np.stack([plus_embedding(w) for w in windows])
        return cls(ref.source,primary,average(vectors),vectors)

    def compare(self,pcm):
        z=plus_embedding(pcm)
        return float(z@self.plus),float(np.min(self.components@z))

    def supports(self,pool,v,pcm,music,context,judge):
        """A second network corroborates the claimed owner. No change to primary clustering."""
        source=self.source
        if len(pool.others.get(source,()))<3:return False
        ref=float(self.primary@v)
        if ref<.36:return False
        delta=ref-float(np.max(pool.others[source]@v))
        if delta<.04:return False
        seconds=len(pcm)/16000
        if music:
            if ref>=.60 and delta>=.18:
                return judge(pcm)[0]>=.45
            if seconds>2.5 or delta<.08:return False
            # For music-gated speech, require agreement over the full setup recording.
            # A good match to just one window is not enough.
            overall,weakest=judge(pcm)
            if overall>=.32 and weakest>=.25 and len(self.components)>=3:return True
            if context is None:return False
            extended=embedding(context)
            if float(v@extended)<.68 or float(self.primary@extended)<.55:return False
            if float(self.primary@extended)-float(np.max(pool.others[source]@extended))<.18:return False
            return overall>=.32 and judge(context)[0]>=.32
        if seconds<.75:
            # Low-information syllables require a consistent second reading with a clear margin.
            if context is None or ref<.40:return False
            extended=embedding(context)
            if float(v@extended)<.70 or float(self.primary@extended)<.38:return False
            if float(self.primary@extended)-float(np.max(pool.others[source]@extended))<.10:return False
            return judge(pcm)[0]>=.20 and judge(context)[0]>=.32
        return ref>=.42 and delta>=.08 and judge(pcm)[0]>=.32

class Verifier:
    def __init__(self):
        self.wanted=()
        self.version=0
        self.pool=Pool({})
        self.cache={}
        self.busy=False
        self.lock=threading.Lock()
        self.queries=OrderedDict()
        self.checked=self.hits=self.errors=self.cached=0
        self.elapsed=0.
        self.reference=None
        self.extra=None
        self.plus_checks=self.plus_hits=self.plus_errors=0
        self.plus_queries=OrderedDict()
    def info(self):
        with self.lock:
            return dict(enhanced_ready=any(n>=3 for n in self.pool.counts.values()),
                enhanced_by_device={d:self.pool.counts.get(d,0) for d in DEVICES},
                enhanced_negative=sum(not r.own for r in self.cache),enhanced_pending=self.busy,
                enhanced_model="ReDimNet2-B6",plus_model="ReDimNet2+",plus_ready=self.extra is not None,
                plus_checks=self.plus_checks,plus_hits=self.plus_hits,plus_errors=self.plus_errors,checks=self.checked,hits=self.hits,cache_hits=self.cached,
                errors=self.errors,mean_check_ms=round(self.elapsed*1000/max(1,self.checked-self.cached),2))
    def rebuild(self,refs,tenant):
        wanted=proofs(refs)
        try:ref=current_reference(tenant.data,refs)
        except Exception as ex:
            log.warning("owner reference not available (%s)",type(ex).__name__)
            ref=None
        if ref!=self.reference:
            self.version+=1
            self.reference=ref
            self.extra=None
            self.plus_queries.clear()
        if wanted!=self.wanted:
            self.wanted=wanted
            self.version+=1
            # Remove revoked or superseded samples before any further inference.
            self.cache={k:self.cache[k] for k in wanted if k in self.cache}
            self.pool=Pool(self.cache)
        if not self.busy and (len(self.cache)<len(wanted) or (ref and self.extra is None)):
            self.busy=True
            self.ready=anyio.Event()
            tenant.tg.start_soon(self.fill,name="private-owner-verification")
    async def fill(self):
        try:
            while True:
                version=self.version
                refs=self.wanted
                result=self.cache.copy()
                for key in refs:
                    if version!=self.version:break
                    if key in result:continue
                    try:
                        result[key]=await anyio.to_thread.run_sync(extract,key,limiter=threads.INFER)
                    except Exception as ex:
                        log.warning("Voice verifier: unusable reference (%s)",type(ex).__name__)
                        continue
                    if len(refs)-len(self.cache)>2:await anyio.sleep(.015)
                if version!=self.version:continue
                self.cache=result
                self.pool=Pool(result)
                if self.reference and self.extra is None:
                    try:
                        model=await anyio.to_thread.run_sync(ReferenceModels.build,self.reference,limiter=threads.INFER)
                    except Exception as ex:
                        log.warning("ReDimNet2+ offline (%s)",type(ex).__name__)
                        self.plus_errors+=1
                        if version!=self.version:continue
                        return
                    if version!=self.version:continue
                    self.extra=model
                return
        except Exception:
            log.exception("Voice verification refresh failed; retaining CAM++")
        finally:
            self.busy=False
            self.ready.set()
    def check(self,source,x,music=False,context=None,cam_support=False):
        pool=self.pool
        version=self.version
        extra=self.extra
        if len(x)<6400 or pool.counts.get(source,0)<3:return None
        pcm=x[:MAX_SEC*16000]
        if np.max(np.abs(pcm.astype(np.float32)))<120:return None
        key=(source,hashlib.blake2b(pcm.tobytes(),digest_size=16).digest())
        t=time.perf_counter()
        with self.lock:
            v=self.queries.get(key)
            cached=v is not None
        try:
            if not cached:
                v=embedding(pcm)

            hit=pool.match(source,v,len(x)/16000,music,cam_support,context)
            supported=False
            if not hit and extra is not None and source==extra.source:
                def judge(data):
                    fingerprint=hashlib.blake2b(data.tobytes(),digest_size=16).digest()
                    with self.lock:
                        score=self.plus_queries.get(fingerprint)
                        if score is not None:return score
                    score=extra.compare(data)
                    with self.lock:
                        self.plus_checks+=1
                        if version==self.version and extra is self.extra:
                            self.plus_queries[fingerprint]=score
                            if len(self.plus_queries)>128:self.plus_queries.popitem(last=False)
                    return score
                try:
                    supported=extra.supports(pool,v,pcm,music,context,judge)
                    hit=supported
                except Exception as ex:
                    with self.lock:
                        self.plus_errors+=1
                        if self.plus_errors<=3:log.warning("ReDimNet2+ skipped (%s)",type(ex).__name__)
            with self.lock:
                if version!=self.version or pool is not self.pool:return None
                self.plus_hits+=int(supported)
                if not cached:
                    self.queries[key]=v
                    self.elapsed+=time.perf_counter()-t
                    if len(self.queries)>128:self.queries.popitem(last=False)
                self.checked+=1
                self.cached+=int(cached)
                self.hits+=int(hit)
            return version if hit else None
        except Exception as ex:
            with self.lock:
                self.errors+=1
                if self.errors<4:log.warning("Voice verifier: CAM++ fallback (%s)",type(ex).__name__)
            return None

def refresh(tenant,refs):
    if tenant.id!="main" or not tenant.tg:return
    v=getattr(tenant,"voice_verifier",None)
    if v is None: v=tenant.voice_verifier=Verifier()
    for dia in tenant.dias:
        if getattr(dia,"jarvis_device",None) in DEVICES:
            dia.voice_verifier=v
    try:v.rebuild(refs,tenant)
    except Exception:
        v.version+=1
        v.wanted=()
        v.reference=v.extra=None
        v.plus_queries.clear()
        v.cache={}
        v.pool=Pool({})
        log.exception("Voice verification disabled due to reference error")
