-- 玉石库存与溯源 数据库初始化脚本 (PostgreSQL)
-- 用法: psql -d jade_inventory -f schema.sql
--
-- 说明: 枚举值与 SQLAlchemy 模型中的 values_callable 保持一致,
--       直接以中文业务值入库,便于人工查询。

DO $$ BEGIN
    CREATE TYPE material_type AS ENUM ('糖料','青白料','年糕料','墨料','碧玉','其他');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE stone_status AS ENUM ('原石','已剥皮','已雕刻','已出货');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS stones (
    id                    SERIAL PRIMARY KEY,
    code                  VARCHAR(64) NOT NULL UNIQUE,
    material_type         material_type NOT NULL,
    weight                NUMERIC(10,3) NOT NULL,
    oil_score             INTEGER NOT NULL CHECK (oil_score BETWEEN 1 AND 10),
    fineness_desc         TEXT NOT NULL DEFAULT '',
    status                stone_status NOT NULL DEFAULT '原石',
    carver                VARCHAR(128),
    last_quality_check_at TIMESTAMPTZ,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_stones_status ON stones(status);
CREATE INDEX IF NOT EXISTS idx_stones_material_type ON stones(material_type);
CREATE INDEX IF NOT EXISTS idx_stones_code ON stones(code);

-- 已存在的老库如果缺字段,执行下面两行即可安全补齐:
-- ALTER TABLE stones ADD COLUMN IF NOT EXISTS carver VARCHAR(128);
-- ALTER TABLE stones ADD COLUMN IF NOT EXISTS last_quality_check_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS stone_history (
    id          SERIAL PRIMARY KEY,
    stone_id    INTEGER NOT NULL REFERENCES stones(id) ON DELETE CASCADE,
    old_status  stone_status,
    new_status  stone_status NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_stone_history_stone_id ON stone_history(stone_id);
CREATE INDEX IF NOT EXISTS idx_stone_history_changed_at ON stone_history(changed_at);
