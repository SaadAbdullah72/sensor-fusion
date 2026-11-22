-- seed.sql
INSERT INTO sensors (name, sensor_type, platform, description) VALUES
('Sentinel-2', 'optical_satellite', 'satellite', 'ESA multispectral optical imaging satellite'),
('Sentinel-1', 'sar_satellite', 'satellite', 'ESA C-band SAR imaging satellite'),
('USGS 3DEP', 'lidar', 'airborne', 'USGS national LiDAR elevation program'),
('NEXRAD', 'radar', 'ground_station', 'NOAA weather radar network'),
('UAV-VisLoc', 'uav_optical', 'uav', 'UAV visible-spectrum video feed');

-- One sample optical observation, footprint = a small box over NYC for testing
INSERT INTO observations (sensor_id, acquired_at, footprint, resolution_m, crs, file_path, file_format)
VALUES (
    1,
    '2026-06-01T10:00:00Z',
    ST_GeomFromText('POLYGON((-74.02 40.70, -73.96 40.70, -73.96 40.75, -74.02 40.75, -74.02 40.70))', 4326),
    10,
    'EPSG:32618',
    '/data/sentinel2/2026-06-01_nyc.tif',
    'GeoTIFF'
);