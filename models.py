from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


def _enum_values(enum_cls):
    return [m.value for m in enum_cls]


class MaterialType(str, enum.Enum):
    sugar = "糖料"
    green_white = "青白料"
    rice_cake = "年糕料"
    ink = "墨料"
    jasper = "碧玉"
    other = "其他"


class StoneStatus(str, enum.Enum):
    raw = "原石"
    peeled = "已剥皮"
    carved = "已雕刻"
    shipped = "已出货"


class Stone(Base):
    __tablename__ = "stones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    material_type: Mapped[MaterialType] = mapped_column(
        Enum(MaterialType, name="material_type", values_callable=_enum_values),
        nullable=False,
    )
    weight: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    oil_score: Mapped[int] = mapped_column(Integer, nullable=False)
    fineness_desc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[StoneStatus] = mapped_column(
        Enum(StoneStatus, name="stone_status", values_callable=_enum_values),
        nullable=False,
        default=StoneStatus.raw,
    )
    carver: Mapped[Optional[str]] = mapped_column(
        String(128), nullable=True, comment="雕刻师姓名"
    )
    last_quality_check_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="上一次质检时间"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    history: Mapped[list["StoneHistory"]] = relationship(
        back_populates="stone", cascade="all, delete-orphan"
    )


class StoneHistory(Base):
    __tablename__ = "stone_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stone_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("stones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_status: Mapped[Optional[StoneStatus]] = mapped_column(
        Enum(StoneStatus, name="stone_status", values_callable=_enum_values),
        nullable=True,
    )
    new_status: Mapped[StoneStatus] = mapped_column(
        Enum(StoneStatus, name="stone_status", values_callable=_enum_values),
        nullable=False,
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    stone: Mapped["Stone"] = relationship(back_populates="history")
