"""Strict telemetry windows. Network scope/resolution stay explicit."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class ProcessEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    app: str=Field(max_length=200)
    cpu_percent: float=Field(ge=0,le=100)


class EvidenceData(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    subject_key: str=Field(default='',max_length=180)
    screen_state: Literal['locked','unlocked','unknown']='unknown'
    sample_count: int=Field(default=0,ge=0,le=10000)
    interactive_samples: int=Field(default=0,ge=0,le=10000)
    input_changes: int=Field(default=0,ge=0,le=10000)
    idle_seconds_end: float|None=Field(default=None,ge=0,le=366*86400)
    cpu_percent: float|None=Field(default=None,ge=0,le=100)
    foreground_cpu_percent: float|None=Field(default=None,ge=0,le=100)
    background_processes: list[ProcessEvidence]=Field(default_factory=list,max_length=8)
    network_state: Literal['available','unsupported','permission_denied','counter_reset','warming_up','partial']='unsupported'
    interface_count: int=Field(default=0,ge=0,le=128)
    app_candidates: list[str]=Field(default_factory=list,max_length=20)
    uid: int|None=Field(default=None,ge=0,le=2**31-1)
    category_hint: Literal['development','reading','video','audio','communication','unknown']='unknown'


class Observation(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    id: str=Field(min_length=1,max_length=180)
    kind: Literal['device_activity','network_bucket']
    start: float
    end: float
    sampled_at: float
    app: str=Field(default='',max_length=200)
    label: str=Field(default='',max_length=100)
    source: Literal['windows_native','android_networkstats','synthetic']
    rx_bytes: int|None=Field(default=None,ge=0,le=2**63-1)
    tx_bytes: int|None=Field(default=None,ge=0,le=2**63-1)
    network_scope: Literal['device','uid','none']='none'
    network_type: Literal['physical','wifi','mobile','unknown']='unknown'
    resolution_seconds: float=Field(ge=1,le=7*86400)
    data: EvidenceData=Field(default_factory=EvidenceData)


def save(connection,device,rows,now):
    for row in rows:
        if not 946684800<=row.start<row.end<=row.sampled_at<=now+600 or row.end-row.start>2*86400:
            raise HTTPException(422,'行为证据的时间区间无效')
        if row.data.interactive_samples>row.data.sample_count or row.data.input_changes>row.data.sample_count:
            raise HTTPException(422,'行为采样计数无效')
        if row.kind=='network_bucket' and (row.network_scope!='uid' or not row.data.subject_key):
            raise HTTPException(422,'应用流量必须保留UID来源与原始时间桶')
        if row.kind=='network_bucket' and (row.data.uid is None or row.source not in {'android_networkstats','synthetic'} or row.network_type not in {'wifi','mobile'}):
            raise HTTPException(422,'应用流量来源、UID或网络类型无效')
        if row.kind=='device_activity' and (row.source=='android_networkstats' or row.network_scope=='uid'):
            raise HTTPException(422,'设备流量不能冒充应用流量')
        payload=row.model_dump()
        encoded=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        if len(encoded.encode())>8000:raise HTTPException(422,'行为证据记录过大')
        old=connection.execute('SELECT kind,start,sampled_at,payload FROM observations WHERE device=? AND id=?',(device,row.id)).fetchone()
        if old:
            previous=json.loads(old['payload'])
            if old['kind']!=row.kind or old['start']!=row.start or previous['data'].get('subject_key')!=row.data.subject_key or any(previous.get(k)!=payload.get(k) for k in ('network_scope','network_type','source')):
                raise HTTPException(409,'行为记录身份与区间不匹配')
            if row.sampled_at<old['sampled_at']:continue
            if row.sampled_at==old['sampled_at'] and old['payload']!=encoded:
                raise HTTPException(409,'同一行为快照出现不同内容')
        connection.execute('INSERT INTO observations(device,id,kind,start,end,sampled_at,app,label,payload) VALUES(?,?,?,?,?,?,?,?,?) '
            'ON CONFLICT(device,id) DO UPDATE SET end=excluded.end,sampled_at=excluded.sampled_at,app=excluded.app,label=excluded.label,payload=excluded.payload',
            (device,row.id,row.kind,row.start,row.end,row.sampled_at,row.app,row.label,encoded))


def affected_dates(start,end):
    from datetime import datetime,timedelta
    from .analytics import TZ
    first=datetime.fromtimestamp(start,TZ).date()
    last=datetime.fromtimestamp(max(start,end-.001),TZ).date()
    return [(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)]


def dirty(connection,dates):
    for day in set(dates):
        connection.execute('INSERT INTO day_revisions(date,revision) VALUES(?,1) ON CONFLICT(date) DO UPDATE SET revision=revision+1',(day,))
