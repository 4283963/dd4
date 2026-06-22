from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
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
    TraceabilityVerifyRequest,
    TraceabilityVerifyResponse,
)


def _fernet() -> Fernet:
    digest = hashlib.sha256(settings.TRACE_SALT.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)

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


def _stone_payload(stone: Stone, generated_at: datetime) -> dict:
    def _iso(value):
        return value.isoformat() if isinstance(value, datetime) else value

    return {
        "code": stone.code,
        "material_type": stone.material_type.value,
        "weight": str(stone.weight),
        "oil_score": stone.oil_score,
        "fineness_desc": stone.fineness_desc,
        "status": stone.status.value,
        "carver": stone.carver,
        "last_quality_check_at": _iso(stone.last_quality_check_at),
        "generated_at": generated_at.isoformat(),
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
        carver=payload.carver,
        last_quality_check_at=payload.last_quality_check_at,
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

    generated_at = datetime.now(timezone.utc)
    payload = _stone_payload(stone, generated_at)
    key = _build_anti_counterfeit_key(payload, settings.TRACE_SALT)
    traceability_id = f"TRACE-{stone.code}-{uuid.uuid4().hex[:8].upper()}"

    trace_doc = {
        "traceability_id": traceability_id,
        "stone_id": stone.id,
        "code": stone.code,
        "payload": payload,
        "generated_at": generated_at.isoformat(),
        "algorithm": "SHA256(salted)+Fernet(AES-128-CBC+HMAC)",
        "anti_counterfeit_key": key,
    }
    raw_json = json.dumps(trace_doc, ensure_ascii=False, sort_keys=True)
    encrypted_token = _fernet().encrypt(raw_json.encode("utf-8")).decode("ascii")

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
            carver=stone.carver,
            last_quality_check_at=stone.last_quality_check_at,
            generated_at=generated_at,
        ),
        generated_at=generated_at,
        algorithm="SHA256(salted)+Fernet(AES-128-CBC+HMAC)",
        anti_counterfeit_key=key,
        encrypted_token=encrypted_token,
        raw_json=raw_json,
    )


@app.post("/traceability/verify", response_model=TraceabilityVerifyResponse)
def verify_traceability(
    body: TraceabilityVerifyRequest, db: Session = Depends(get_db)
) -> TraceabilityVerifyResponse:
    token = body.encrypted_token.strip()
    if not token:
        return TraceabilityVerifyResponse(valid=False, message="密文为空")

    try:
        raw = _fernet().decrypt(token.encode("ascii"), ttl=None)
    except InvalidToken:
        return TraceabilityVerifyResponse(
            valid=False, message="密文无效或被篡改(Fernet 签名校验失败)"
        )
    except Exception as exc:
        return TraceabilityVerifyResponse(valid=False, message=f"解密失败: {exc}")

    try:
        trace_doc = json.loads(raw.decode("utf-8"))
    except Exception:
        return TraceabilityVerifyResponse(valid=False, message="解密后的内容不是合法 JSON")

    required = {"traceability_id", "stone_id", "code", "payload", "generated_at",
                "anti_counterfeit_key"}
    if not required.issubset(trace_doc.keys()):
        return TraceabilityVerifyResponse(valid=False, message="JSON 缺少必要字段")

    payload = trace_doc.get("payload") or {}
    expected_key = _build_anti_counterfeit_key(payload, settings.TRACE_SALT)
    if expected_key != trace_doc.get("anti_counterfeit_key"):
        return TraceabilityVerifyResponse(
            valid=False, message="哈希校验失败,内容已被篡改"
        )

    code = trace_doc.get("code")
    carver = (payload or {}).get("carver")
    try:
        generated_at = datetime.fromisoformat(trace_doc["generated_at"])
    except Exception:
        generated_at = None
    lqca_raw = (payload or {}).get("last_quality_check_at")
    try:
        last_qc = datetime.fromisoformat(lqca_raw) if lqca_raw else None
    except Exception:
        last_qc = None

    db_stone = db.scalars(select(Stone).where(Stone.code == code).limit(1)).first()
    db_match = False
    if db_stone is not None:
        db_match = (
            db_stone.id == int(trace_doc["stone_id"])
            and db_stone.code == code
            and (db_stone.carver or None) == (carver or None)
        )

    return TraceabilityVerifyResponse(
        valid=True,
        traceability_id=trace_doc["traceability_id"],
        stone_id=int(trace_doc["stone_id"]),
        code=code,
        carver=carver,
        last_quality_check_at=last_qc,
        generated_at=generated_at,
        db_match=db_match,
        message="校验通过" if db_match else "密文合法但数据库中玉石信息不匹配",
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
