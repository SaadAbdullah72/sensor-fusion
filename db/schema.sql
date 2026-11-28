-- schema.sql

-- Enable PostGIS (spatial types + indexes)

CREATE EXTENSION IF NOT EXISTS postgis;

-- ─────────────────────────────────────────────
-- Core reference table: what sensors exist
-- ─────────────────────────────────────────────

CREATE TABLE sensors (
    sensor_id       SERIAL PRIMARY KEY,
    name            VARCHAR(100) NOT NULL,          -- e.g. 'Sentinel-2', 'NEXRAD KOKX'
    sensor_type     VARCHAR(50) NOT NULL,            -- 'optical_satellite','sar_satellite','lidar','radar','uav_optical'
    platform        VARCHAR(100),                    -- e.g. 'satellite','ground_station','uav'
    description     TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- ─────────────────────────────────────────────
-- Core shared table: one row per data acquisition,
-- regardless of sensor type
-- ─────────────────────────────────────────────

CREATE TABLE observations (
    observation_id  SERIAL PRIMARY KEY,
    sensor_id       INTEGER NOT NULL REFERENCES sensors(sensor_id),
    acquired_at     TIMESTAMPTZ NOT NULL,            -- when the data was captured
    footprint       GEOMETRY(POLYGON, 4326) NOT NULL,-- geographic area covered (WGS84)
    location_name   TEXT,                            -- human-readable location name
    resolution_m    NUMERIC,                          -- spatial resolution in meters, if applicable
    crs             TEXT,                            -- native coordinate system of source file
    file_path       TEXT NOT NULL,                    -- path/URL to raw data (not stored in DB)
    preview_path    TEXT,                            -- path/URL to generated preview image
    file_format     VARCHAR(30),                      -- 'GeoTIFF','LAS','MP4','NEXRAD_L2', etc.
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- Spatial index — makes bbox queries fast

CREATE INDEX idx_observations_footprint
    ON observations USING GIST (footprint);

-- Time index — makes date-range queries fast

CREATE INDEX idx_observations_acquired_at
    ON observations (acquired_at);

CREATE INDEX idx_observations_sensor_id
    ON observations (sensor_id);

ALTER TABLE observations
    ADD CONSTRAINT uq_observations_sensor_filepath
    UNIQUE (sensor_id, file_path);

-- ─────────────────────────────────────────────
-- Sensor-specific detail tables
-- ─────────────────────────────────────────────

-- Optical satellite (Sentinel-2) — band-level detail

CREATE TABLE optical_bands (
    id              SERIAL PRIMARY KEY,
    observation_id  INTEGER NOT NULL
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    band_name       VARCHAR(20) NOT NULL,             -- 'B02','B03','B04','B08', etc.
    wavelength_nm   NUMERIC,
    file_path       TEXT NOT NULL
);

-- SAR satellite (Sentinel-1)

CREATE TABLE sar_details (
    observation_id  INTEGER PRIMARY KEY
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    polarization    VARCHAR(10),                      -- 'VV','VH','HH','HV'
    orbit_direction VARCHAR(20),                      -- 'ascending','descending'
    incidence_angle NUMERIC
);

-- LiDAR (USGS 3DEP)

CREATE TABLE lidar_details (
    observation_id  INTEGER PRIMARY KEY
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    point_density   NUMERIC,                           -- points per square meter
    point_cloud_path TEXT,                             -- raw LAS/LAZ file
    dem_path        TEXT                               -- derived elevation raster, if generated
);

-- Weather radar (NEXRAD)

CREATE TABLE radar_scans (
    observation_id  INTEGER PRIMARY KEY
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    station_id      VARCHAR(10),                       -- e.g. 'KOKX'
    elevation_angle NUMERIC,                           -- radar tilt angle in degrees
    volume_scan_id  VARCHAR(50)
);

-- UAV optical imagery (discrete geotagged photos per flight)

CREATE TABLE uav_images (
    id              SERIAL PRIMARY KEY,
    observation_id  INTEGER NOT NULL
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    filename        VARCHAR(255) NOT NULL,
    location        GEOMETRY(POINT, 4326) NOT NULL,
    altitude_m      NUMERIC,                           -- 'height' column
    omega_deg       NUMERIC,                            -- camera roll
    kappa_deg       NUMERIC,                            -- camera yaw
    phi1_deg        NUMERIC,                            -- camera pitch (dataset provides two Phi values)
    phi2_deg        NUMERIC,
    captured_at     TIMESTAMPTZ                         -- 'date' column
);

CREATE INDEX idx_uav_images_location
    ON uav_images USING GIST (location);

-- ─────────────────────────────────────────────
-- Fusion output: results of combining sensors
-- ─────────────────────────────────────────────

CREATE TABLE fused_products (
    product_id       SERIAL PRIMARY KEY,
    name             VARCHAR(150),
    product_type     VARCHAR(50),                     -- 'change_detection','coregistered_stack', etc.
    footprint        GEOMETRY(POLYGON, 4326) NOT NULL,
    time_range_start TIMESTAMPTZ,
    time_range_end   TIMESTAMPTZ,
    file_path        TEXT,
    created_at       TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_fused_products_footprint
    ON fused_products USING GIST (footprint);

-- Join table: which observations went into a fused product

CREATE TABLE fusion_sources (
    product_id      INTEGER NOT NULL
                    REFERENCES fused_products(product_id)
                    ON DELETE CASCADE,
    observation_id  INTEGER NOT NULL
                    REFERENCES observations(observation_id)
                    ON DELETE CASCADE,
    PRIMARY KEY (product_id, observation_id)
);

-- ─────────────────────────────────────────────
-- Object detection results
-- ─────────────────────────────────────────────

CREATE TABLE detections (
    id              SERIAL PRIMARY KEY,
    observation_id  INTEGER NOT NULL
                    REFERENCES observations(observation_id) ON DELETE CASCADE,
    uav_image_id    INTEGER REFERENCES uav_images(id) ON DELETE SET NULL,
    class_name      VARCHAR(50) NOT NULL,
    confidence      REAL NOT NULL,
    location        GEOMETRY(POINT, 4326) NOT NULL,
    bbox_px         INTEGER[],
    model           VARCHAR(50),
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_detections_location
    ON detections USING GIST (location);

CREATE INDEX idx_detections_observation
    ON detections (observation_id);


-- ─────────────────────────────────────────────
-- Evidence behind each detection (AIS / GFW / repeat test)
-- ─────────────────────────────────────────────

CREATE TABLE detection_evidence (
    detection_id      INTEGER PRIMARY KEY
                      REFERENCES detections(id) ON DELETE CASCADE,
    status            VARCHAR(30) NOT NULL,
    ais_mmsi          VARCHAR(20),
    ais_length_m      REAL,
    gfw_mmsi          VARCHAR(20),
    gfw_length_m      REAL,
    repeats_in_scenes INTEGER,
    updated_at        TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_detection_evidence_status ON detection_evidence (status);
-- ─────────────────────────────────────────────
-- LiDAR building footprints and their evaluation
-- ─────────────────────────────────────────────

CREATE TABLE lidar_buildings (
    id               SERIAL PRIMARY KEY,
    observation_id   INTEGER NOT NULL
                     REFERENCES observations(observation_id) ON DELETE CASCADE,
    method           VARCHAR(30) NOT NULL,
    footprint        GEOMETRY(POLYGON, 4326) NOT NULL,
    area_m2          REAL,
    height_m         REAL,
    status           VARCHAR(30) NOT NULL,
    osm_overlap      REAL,
    provider_overlap REAL,
    created_at       TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_lidar_buildings_geom ON lidar_buildings USING GIST (footprint);
CREATE INDEX idx_lidar_buildings_obs ON lidar_buildings (observation_id, method);

CREATE TABLE lidar_evaluation (
    observation_id INTEGER NOT NULL
                   REFERENCES observations(observation_id) ON DELETE CASCADE,
    method         VARCHAR(30) NOT NULL,
    metrics        JSONB NOT NULL,
    updated_at     TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (observation_id, method)
);