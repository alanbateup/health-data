-- Health Data Pipeline — Supabase Schema
-- Run this in the Supabase SQL editor.
-- All tables use upsert-safe design (ON CONFLICT DO UPDATE).

-- ============================================================
-- OURA RING
-- ============================================================

CREATE TABLE IF NOT EXISTS oura_daily_readiness (
    date                    DATE        PRIMARY KEY,
    score                   INTEGER,
    temperature_deviation   REAL,
    temperature_trend_deviation REAL,
    hrv_balance             INTEGER,
    recovery_index          INTEGER,
    resting_heart_rate      INTEGER,
    activity_balance        INTEGER,
    body_temperature        INTEGER,
    previous_day_activity   INTEGER,
    previous_night          INTEGER,
    sleep_balance           INTEGER,
    contributors            JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS oura_daily_sleep (
    date                    DATE        PRIMARY KEY,
    score                   INTEGER,
    total_sleep_duration    INTEGER,    -- seconds
    rem_sleep_duration      INTEGER,    -- seconds
    deep_sleep_duration     INTEGER,    -- seconds
    light_sleep_duration    INTEGER,    -- seconds
    awake_time              INTEGER,    -- seconds
    efficiency              INTEGER,    -- percentage
    latency                 INTEGER,    -- seconds
    restfulness             INTEGER,
    timing                  INTEGER,
    contributors            JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS oura_daily_activity (
    date                    DATE        PRIMARY KEY,
    score                   INTEGER,
    steps                   INTEGER,
    active_calories         INTEGER,
    total_calories          INTEGER,
    met_minutes             REAL,
    equivalent_walking_distance INTEGER, -- meters
    high_activity_time      INTEGER,    -- seconds
    medium_activity_time    INTEGER,    -- seconds
    low_activity_time       INTEGER,    -- seconds
    sedentary_time          INTEGER,    -- seconds
    resting_time            INTEGER,    -- seconds
    meet_daily_targets      INTEGER,
    move_every_hour         INTEGER,
    recovery_time           INTEGER,
    stay_active             INTEGER,
    training_frequency      INTEGER,
    training_volume         INTEGER,
    contributors            JSONB,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS oura_heart_rate (
    timestamp               TIMESTAMPTZ PRIMARY KEY,
    bpm                     INTEGER     NOT NULL,
    source                  TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Index for time-range queries on heart rate
CREATE INDEX IF NOT EXISTS oura_heart_rate_ts_idx ON oura_heart_rate (timestamp DESC);

-- ============================================================
-- APPLE HEALTH
-- ============================================================

CREATE TABLE IF NOT EXISTS apple_health_daily (
    date                    DATE        PRIMARY KEY,
    steps                   INTEGER,
    active_energy_kcal      REAL,
    basal_energy_kcal       REAL,
    exercise_minutes        INTEGER,
    stand_hours             INTEGER,
    flights_climbed         INTEGER,
    distance_walking_running_m REAL,    -- meters
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS apple_health_heart (
    date                    DATE        PRIMARY KEY,
    resting_hr              INTEGER,
    hrv_sdnn                REAL,       -- ms
    avg_hr                  INTEGER,
    min_hr                  INTEGER,
    max_hr                  INTEGER,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS apple_health_sleep (
    date                    DATE        PRIMARY KEY,
    in_bed_minutes          INTEGER,
    asleep_minutes          INTEGER,
    deep_minutes            INTEGER,
    rem_minutes             INTEGER,
    core_minutes            INTEGER,    -- light sleep
    awake_minutes           INTEGER,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS apple_health_body (
    date                    DATE        PRIMARY KEY,
    weight_kg               REAL,
    body_fat_pct            REAL,
    bmi                     REAL,
    lean_body_mass_kg       REAL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS apple_health_workouts (
    id                      TEXT        PRIMARY KEY,  -- UUID from export
    date                    DATE        NOT NULL,
    activity_type           TEXT        NOT NULL,
    duration_minutes        REAL,
    distance_m              REAL,
    active_calories         REAL,
    total_calories          REAL,
    avg_hr                  INTEGER,
    max_hr                  INTEGER,
    source                  TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS apple_health_workouts_date_idx ON apple_health_workouts (date DESC);

-- ============================================================
-- UPDATED_AT trigger (applied to all tables with updated_at)
-- ============================================================

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'oura_daily_readiness',
        'oura_daily_sleep',
        'oura_daily_activity',
        'apple_health_daily',
        'apple_health_heart',
        'apple_health_sleep',
        'apple_health_body',
        'apple_health_workouts'
    ] LOOP
        EXECUTE format(
            'DROP TRIGGER IF EXISTS trg_%s_updated_at ON %s;
             CREATE TRIGGER trg_%s_updated_at
             BEFORE UPDATE ON %s
             FOR EACH ROW EXECUTE FUNCTION set_updated_at();',
            t, t, t, t
        );
    END LOOP;
END;
$$;
