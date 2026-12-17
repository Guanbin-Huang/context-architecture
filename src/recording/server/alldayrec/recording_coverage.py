"""Only record from a configured first binding. Do not infer prior coverage."""
import os
from fastapi import APIRouter, Depends, HTTPException
from alldayrec import quick_ask

router=APIRouter(dependencies=[Depends(quick_ask.guard)])
# Hardware file ID for the first session with the new app, converted to epoch ms.
HANDOVER_MS=int(os.getenv("JARVIS_FIRST_BIND_MS") or 0)

@router.get('/api/coverage')
def coverage(device:str,since:int,until:int):
    if device!=quick_ask.DEVICE or not 0<=since<until<=2**63-1 or until-since>31*86400000:
        raise HTTPException(400,'Invalid device or range')
    # BeanSync applies first_bind to both backlog and deletion eligibility.
    # Never present skipped audio as received. The phone tracks its own new uploads.
    if HANDOVER_MS<=0:raise HTTPException(409,"Configure first bind before recorder sync")
    return dict(first_bind=HANDOVER_MS,spans=[])
