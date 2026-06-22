from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from config import settings
from database import Base, engine, get_db
from models import MaterialType, Stone, StoneHistory, StoneStatus
from schemas import (
    BatchUpdateItem,
    BatchUpdateRequest,
    BatchUpdateResponse,
    BatchUpdateResultItem,
    StoneCreate,
    StoneOut,
    TraceabilityOut,
    TraceabilityPayload,
)

app = FastAPI(
    title="玉石库存与溯源 API",
    description="内部玉石库存管理 + 防伪溯源 + 批量状态变更(自动写 stone_history 日志)",
    version="1.0.0",
)


@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def _get_stone_or_404(db: Session, stone_id: int) -> Stone:
    stone = db.get(Stone, stone_id)
    if stone is None:
        raise HTTPException(status_code=404, detail=f"玉石 id={stone_id} 不存在")
    return stone


def _stone_payload(stone: Stone) -> dict:
    return {
        "code": stone.code,
        "material_type": stone.material_type.value,
        "weight": str(stone.weight),
        "oil_score": stone.oil_score,
        "fineness_desc": stone.fineness_desc,
        "status": stone.status.value,
    }


def _build_anti_counterfeit_key(payload: dict, salt: str) -> str:
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    raw = f"{canonical}{salt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@app.post("/stones", response_model=StoneOut, status_code=201)
def create_stone(payload: StoneCreate, db: Session = Depends(get_db)) -> Stone:
    stone = Stone(
        code=payload.code,
        material_type=payload.material_type,
        weight=payload.weight,
        oil_score=payload.oil_score,
        fineness_desc=payload.fineness_desc,
        status=payload.status,
    )
    db.add(stone)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"编号 '{payload.code}' 已存在")
    db.refresh(stone)
    return stone


@app.get("/stones", response_model=list[StoneOut])
def list_stones(
    status: Optional[StoneStatus] = Query(default=None, description="按状态筛选"),
    material_type: Optional[MaterialType] = Query(default=None, description="按原料种类筛选"),
    db: Session = Depends(get_db),
) -> list[Stone]:
    stmt = select(Stone).order_by(Stone.id.desc())
    if status is not None:
        stmt = stmt.where(Stone.status == status)
    if material_type is not None:
        stmt = stmt.where(Stone.material_type == material_type)
    return list(db.scalars(stmt).all())


@app.get("/stones/{stone_id}", response_model=StoneOut)
def get_stone(stone_id: int, db: Session = Depends(get_db)) -> Stone:
    return _get_stone_or_404(db, stone_id)


@app.get("/stones/{stone_id}/traceability", response_model=TraceabilityOut)
def generate_traceability(stone_id: int, db: Session = Depends(get_db)) -> TraceabilityOut:
    stone = _get_stone_or_404(db, stone_id)

    payload = _stone_payload(stone)
    key = _build_anti_counterfeit_key(payload, settings.TRACE_SALT)
    generated_at = datetime.now(timezone.utc)
    traceability_id = f"TRACE-{stone.code}-{uuid.uuid4().hex[:8].upper()}"

    trace_doc = {
        "traceability_id": traceability_id,
        "stone_id": stone.id,
        "code": stone.code,
        "payload": payload,
        "generated_at": generated_at.isoformat(),
        "algorithm": "SHA256(salted)",
        "anti_counterfeit_key": key,
    }
    raw_json = json.dumps(trace_doc, ensure_ascii=False, sort_keys=True)

    return TraceabilityOut(
        traceability_id=traceability_id,
        stone_id=stone.id,
        code=stone.code,
        payload=TraceabilityPayload(
            code=stone.code,
            material_type=stone.material_type,
            weight=stone.weight,
            oil_score=stone.oil_score,
            fineness_desc=stone.fineness_desc,
            status=stone.status,
        ),
        generated_at=generated_at,
        algorithm="SHA256(salted)",
        anti_counterfeit_key=key,
        raw_json=raw_json,
    )


@app.post("/stones/batch-update-status", response_model=BatchUpdateResponse)
def batch_update_status(
    body: BatchUpdateRequest, db: Session = Depends(get_db)
) -> BatchUpdateResponse:
    results: list[BatchUpdateResultItem] = []
    updated = 0
    skipped = 0

    try:
        db.execute(text("SET LOCAL lock_timeout = '3s'"))
    except Exception:
        pass

    deduped: dict[int, BatchUpdateItem] = {}
    for item in body.items:
        deduped[item.stone_id] = item
    ordered_ids = sorted(deduped.keys())

    stones_map: dict[int, Stone] = {}
    if ordered_ids:
        try:
            rows = db.scalars(
                select(Stone)
                .where(Stone.id.in_(ordered_ids))
                .order_by(Stone.id.asc())
                .with_for_update(skip_locked=False)
            ).all()
            stones_map = {s.id: s for s in rows}
        except OperationalError as exc:
            db.rollback()
            msg = str(exc).lower()
            if "lock" in msg or "timeout" in msg:
                raise HTTPException(
                    status_code=409,
                    detail="部分玉石数据被其他操作锁定,请稍后重试(已自动回滚)",
                )
            raise HTTPException(status_code=500, detail="批量更新失败,已回滚")

    for orig in body.items:
        stone = stones_map.get(orig.stone_id)
        if stone is None:
            results.append(
                BatchUpdateResultItem(
                    stone_id=orig.stone_id,
                    new_status=orig.new_status,
                    changed=False,
                    message="玉石不存在,已跳过",
                )
            )
            skipped += 1
            continue

        old_status = stone.status
        if old_status == orig.new_status:
            results.append(
                BatchUpdateResultItem(
                    stone_id=stone.id,
                    code=stone.code,
                    old_status=old_status,
                    new_status=orig.new_status,
                    changed=False,
                    message="状态未变化,已跳过",
                )
            )
            skipped += 1
            continue

        stone.status = orig.new_status
        db.add(
            StoneHistory(
                stone_id=stone.id,
                old_status=old_status,
                new_status=orig.new_status,
                note=orig.note,
            )
        )
        results.append(
            BatchUpdateResultItem(
                stone_id=stone.id,
                code=stone.code,
                old_status=old_status,
                new_status=orig.new_status,
                changed=True,
                message="状态已更新并写入 stone_history 日志",
            )
        )
        updated += 1

    try:
        db.commit()
    except OperationalError as exc:
        db.rollback()
        msg = str(exc).lower()
        if "deadlock" in msg:
            raise HTTPException(
                status_code=409,
                detail="检测到死锁,本次批量已全部回滚,请稍后重试",
            )
        if "lock" in msg or "timeout" in msg:
            raise HTTPException(
                status_code=409,
                detail="等待锁超时,本次批量已全部回滚,请稍后重试",
            )
        raise HTTPException(status_code=500, detail="批量更新失败,已整体回滚")
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="批量更新失败,已整体回滚")

    return BatchUpdateResponse(
        total=len(body.items),
        updated=updated,
        skipped=skipped,
        results=results,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
