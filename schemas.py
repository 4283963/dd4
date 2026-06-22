from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models import MaterialType, StoneStatus


class StoneCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="玉石编号")
    material_type: MaterialType = Field(..., description="原料种类")
    weight: Decimal = Field(..., gt=0, description="重量(g)")
    oil_score: int = Field(..., ge=1, le=10, description="油润度得分(1-10)")
    fineness_desc: str = Field(default="", max_length=500, description="结构细度描述")
    status: StoneStatus = Field(default=StoneStatus.raw, description="当前状态")
    carver: Optional[str] = Field(default=None, max_length=128, description="雕刻师姓名")
    last_quality_check_at: Optional[datetime] = Field(default=None, description="上一次质检时间")

    @field_validator("code")
    @classmethod
    def normalize_code(cls, v: str) -> str:
        return v.strip()


class StoneOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    material_type: MaterialType
    weight: Decimal
    oil_score: int
    fineness_desc: str
    status: StoneStatus
    carver: Optional[str]
    last_quality_check_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class TraceabilityPayload(BaseModel):
    code: str
    material_type: MaterialType
    weight: Decimal
    oil_score: int
    fineness_desc: str
    status: StoneStatus
    carver: Optional[str]
    last_quality_check_at: Optional[datetime]
    generated_at: datetime


class TraceabilityOut(BaseModel):
    traceability_id: str
    stone_id: int
    code: str
    payload: TraceabilityPayload
    generated_at: datetime
    algorithm: str
    anti_counterfeit_key: str
    encrypted_token: str
    raw_json: str


class TraceabilityVerifyRequest(BaseModel):
    encrypted_token: str = Field(..., description="溯源加密字符串(密文)")


class TraceabilityVerifyResponse(BaseModel):
    valid: bool
    traceability_id: Optional[str] = None
    stone_id: Optional[int] = None
    code: Optional[str] = None
    carver: Optional[str] = None
    last_quality_check_at: Optional[datetime] = None
    generated_at: Optional[datetime] = None
    db_match: Optional[bool] = None
    message: str


class BatchUpdateItem(BaseModel):
    stone_id: int = Field(..., description="玉石主键ID")
    new_status: StoneStatus = Field(..., description="目标状态")
    note: str = Field(default="", max_length=500, description="变动备注")


class BatchUpdateRequest(BaseModel):
    items: list[BatchUpdateItem] = Field(..., min_length=1, max_length=500)


class BatchUpdateResultItem(BaseModel):
    stone_id: int
    code: Optional[str] = None
    old_status: Optional[StoneStatus] = None
    new_status: StoneStatus
    changed: bool
    message: str


class BatchUpdateResponse(BaseModel):
    total: int
    updated: int
    skipped: int
    results: list[BatchUpdateResultItem]
