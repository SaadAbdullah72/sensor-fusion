import os

import numpy as np  # pyright: ignore[reportMissingImports]
import rasterio  # pyright: ignore[reportMissingImports]
from PIL import Image  # pyright: ignore[reportMissingImports]
from pyproj import Geod # pyright: ignore[reportMissingImports]

PREVIEW_DIR = "/app/data/previews"


def generate_sentinel2_preview(
    bands: list[dict],
    observation_id: int,
    max_size: int = 1024,
) -> str:
    """
    Builds a true-color RGB PNG from Sentinel-2 B04 (red),
    B03 (green), and B02 (blue).

    Downsamples to max_size on the long edge for a
    browser-friendly file size.

    Returns the local file path.
    """
    os.makedirs(PREVIEW_DIR, exist_ok=True)

    band_paths = {
        b["band_name"]: b["file_path"]
        for b in bands
    }

    for required in ("B04", "B03", "B02"):
        if required not in band_paths:
            raise ValueError(
                f"Missing {required} band — cannot build true-color preview"
            )

    def read_band(path):
        with rasterio.open(path) as src:
            scale = min(
                1.0,
                max_size / max(src.width, src.height),
            )

            out_shape = (
                int(src.height * scale),
                int(src.width * scale),
            )

            return src.read(
                1,
                out_shape=out_shape,
            ).astype(np.float32)

    def normalize(band, low_pct=2, high_pct=98):
        lo, hi = np.percentile(
            band,
            [low_pct, high_pct],
        )

        band = np.clip(
            (band - lo) / (hi - lo + 1e-6),
            0,
            1,
        )

        return (band * 255).astype(np.uint8)

    red = normalize(
        read_band(band_paths["B04"])
    )

    green = normalize(
        read_band(band_paths["B03"])
    )

    blue = normalize(
        read_band(band_paths["B02"])
    )

    rgb = np.dstack([
        red,
        green,
        blue,
    ])

    out_path = os.path.join(
        PREVIEW_DIR,
        f"{observation_id}.png",
    )

    Image.fromarray(rgb).save(out_path)

    return out_path


def generate_ndvi_preview(
    bands: list[dict],
    observation_id: int,
    max_size: int = 1024,
) -> str:
    """
    Computes NDVI = (NIR - Red) / (NIR + Red) from Sentinel-2
    B08 (NIR) and B04 (Red), and renders it with a standard
    vegetation colormap:

    brown/red (low, bare/water)
    -> yellow (sparse)
    -> green (dense vegetation)
    """
    os.makedirs(PREVIEW_DIR, exist_ok=True)

    band_paths = {
        b["band_name"]: b["file_path"]
        for b in bands
    }

    for required in ("B08", "B04"):
        if required not in band_paths:
            raise ValueError(
                f"Missing {required} band — cannot compute NDVI"
            )

    def read_band(path):
        with rasterio.open(path) as src:
            scale = min(
                1.0,
                max_size / max(src.width, src.height),
            )

            out_shape = (
                int(src.height * scale),
                int(src.width * scale),
            )

            return src.read(
                1,
                out_shape=out_shape,
            ).astype(np.float32)

    nir = read_band(
        band_paths["B08"]
    )

    red = read_band(
        band_paths["B04"]
    )

    with np.errstate(
        divide="ignore",
        invalid="ignore",
    ):
        ndvi = (nir - red) / (
            nir + red + 1e-6
        )

    ndvi = np.clip(
        ndvi,
        -1,
        1,
    )

    # Standard NDVI colormap:
    # -1.0 -> brown
    #  0.0 -> tan/yellow
    #  1.0 -> green
    color_stops = np.array(
        [
            [140, 90, 50],      # -1.0: bare soil / water
            [220, 200, 120],    #  0.0: sparse/transitional
            [40, 140, 40],      #  1.0: dense vegetation
        ],
        dtype=np.float32,
    )

    stop_positions = np.array([
        -1.0,
        0.0,
        1.0,
    ])

    rgb = np.zeros(
        (*ndvi.shape, 3),
        dtype=np.uint8,
    )

    for channel in range(3):
        rgb[..., channel] = np.interp(
            ndvi,
            stop_positions,
            color_stops[:, channel],
        ).astype(np.uint8)

    out_path = os.path.join(
        PREVIEW_DIR,
        f"ndvi_{observation_id}.png",
    )

    Image.fromarray(rgb).save(
        out_path
    )

    return out_path


def generate_sar_preview(
    polarizations: list[dict],
    observation_id: int,
    max_size: int = 1024,
) -> str:
    """
    Builds a grayscale intensity PNG from one Sentinel-1
    polarization band.

    Prefers VV and falls back to whatever polarization
    is available.

    SAR backscatter spans a huge dynamic range, so a
    logarithmic stretch is applied before normalization.

    Returns the local file path.
    """
    os.makedirs(
        PREVIEW_DIR,
        exist_ok=True,
    )

    pol_paths = {
        p["polarization"]: p["file_path"]
        for p in polarizations
    }

    band_path = (
        pol_paths.get("VV")
        or next(iter(pol_paths.values()), None)
    )

    if band_path is None:
        raise ValueError(
            "No polarization bands available — "
            "cannot build SAR preview"
        )

    with rasterio.open(band_path) as src:
        scale = min(
            1.0,
            max_size / max(src.width, src.height),
        )

        out_shape = (
            int(src.height * scale),
            int(src.width * scale),
        )

        data = src.read(
            1,
            out_shape=out_shape,
        ).astype(np.float32)

    # Log stretch:
    # SAR intensity is heavily right-skewed.
    data = np.log1p(
        np.clip(data, 0, None)
    )

    lo, hi = np.percentile(
        data,
        [2, 98],
    )

    data = np.clip(
        (data - lo) / (hi - lo + 1e-6),
        0,
        1,
    )

    gray = (
        data * 255
    ).astype(np.uint8)

    out_path = os.path.join(
        PREVIEW_DIR,
        f"{observation_id}.png",
    )

    Image.fromarray(
        gray,
        mode="L",
    ).save(out_path)

    return out_path


def generate_nexrad_preview(
    source_path: str,
    observation_id: int,
    station_lat: float,
    station_lon: float,
    max_range_m: float,
    max_size: int = 800,
) -> tuple[str, list]:
    """
    Generates a preview image from a NEXRAD radar file.

    The lowest-elevation reflectivity sweep is gridded onto
    a regular latitude/longitude raster and saved as a
    transparent-background PNG.

    Pixels where there is no radar return are made fully
    transparent so that the image can be overlaid cleanly
    on a map.

    Returns:
        (
            preview_file_path,
            [
                [south_lat, west_lon],
                [north_lat, east_lon]
            ]
        )
    """
    import pyart  # pyright: ignore[reportMissingImports]

    os.makedirs(
        PREVIEW_DIR,
        exist_ok=True,
    )

    # Read the NEXRAD archive file.
    radar = pyart.io.read_nexrad_archive(
        source_path
    )

    # Create a regular grid centered around the radar.
    grid = pyart.map.grid_from_radars(
        radar,
        grid_shape=(
            1,
            max_size,
            max_size,
        ),
        grid_limits=(
            (0, 1000),
            (-max_range_m, max_range_m),
            (-max_range_m, max_range_m),
        ),
        fields=[
            "reflectivity",
        ],
    )

    # Extract the only vertical level.
    data = grid.fields[
        "reflectivity"
    ]["data"][0]

    # Normalize reflectivity from -20 dBZ to 70 dBZ.
    normalized = np.clip(
        (
            data - (-20)
        ) / (
            70 - (-20)
        ),
        0,
        1,
    )

    # ---------------------------------------------------------
    # Convert normalized reflectivity values to RGBA.
    # ---------------------------------------------------------
    # We avoid Matplotlib completely here.
    #
    # Color gradient:
    #   0.00 -> dark blue
    #   0.25 -> cyan
    #   0.50 -> green
    #   0.75 -> yellow
    #   1.00 -> red
    # ---------------------------------------------------------

    color_stops = np.array(
        [
            [0, 0, 80],
            [0, 180, 255],
            [0, 200, 0],
            [255, 255, 0],
            [255, 0, 0],
        ],
        dtype=np.float32,
    )

    stop_positions = np.linspace(
        0.0,
        1.0,
        len(color_stops),
    )

    rgb = np.zeros(
        (*normalized.shape, 3),
        dtype=np.uint8,
    )

    for channel in range(3):
        rgb[..., channel] = np.interp(
            normalized,
            stop_positions,
            color_stops[:, channel],
        ).astype(np.uint8)

    # Create a fully opaque alpha channel.
    alpha = np.full(
        normalized.shape,
        255,
        dtype=np.uint8,
    )

    # Combine RGB and alpha.
    rgba = np.dstack([
        rgb,
        alpha,
    ])

    # Get mask for pixels where there is no radar return.
    mask = np.ma.getmaskarray(data)

    # Make no-return pixels transparent.
    rgba[mask, 3] = 0

    # Flip vertically so that the generated PNG is north-up.
    rgba = np.flipud(rgba)

    # Save the generated preview.
    out_path = os.path.join(
        PREVIEW_DIR,
        f"{observation_id}.png",
    )

    Image.fromarray(
        rgba,
        mode="RGBA",
    ).save(out_path)

    # ---------------------------------------------------------
    # Calculate geographic bounds.
    # ---------------------------------------------------------

    geod = Geod(
        ellps="WGS84"
    )

    # North
    north_lon, north_lat, _ = geod.fwd(
        station_lon,
        station_lat,
        0,
        max_range_m,
    )

    # East
    east_lon, east_lat, _ = geod.fwd(
        station_lon,
        station_lat,
        90,
        max_range_m,
    )

    # South
    south_lon, south_lat, _ = geod.fwd(
        station_lon,
        station_lat,
        180,
        max_range_m,
    )

    # West
    west_lon, west_lat, _ = geod.fwd(
        station_lon,
        station_lat,
        270,
        max_range_m,
    )

    # Leaflet/map bounds format:
    #
    # [
    #     [south, west],
    #     [north, east]
    # ]

    bounds = [
        [south_lat, west_lon],
        [north_lat, east_lon],
    ]

    return out_path, bounds


def generate_uav_preview(
    images_folder: str,
    parsed_images: list[dict],
    observation_id: int,
    max_size: int = 1024,
) -> str:
    """
    Picks the single photo closest to the centroid of all
    geotagged image locations in this flight and saves a
    resized copy as the observation's preview.

    This represents the flight with one representative
    photo rather than attempting a full photogrammetric
    mosaic.

    Parameters
    ----------
    images_folder:
        Folder containing the UAV images.

    parsed_images:
        List of parsed UAV image metadata dictionaries.
        Each dictionary must contain:
            - filename
            - latitude
            - longitude

    observation_id:
        Database observation ID. Used as the output filename.

    max_size:
        Maximum size of the preview's longest edge.

    Returns
    -------
    str
        Local file path of the generated preview.
    """
    os.makedirs(
        PREVIEW_DIR,
        exist_ok=True,
    )

    if not parsed_images:
        raise ValueError(
            "No parsed UAV images available — "
            "cannot build UAV preview"
        )

    # Keep only images that contain valid coordinates.
    geotagged_images = [
        img
        for img in parsed_images
        if img.get("latitude") is not None
        and img.get("longitude") is not None
    ]

    if not geotagged_images:
        raise ValueError(
            "No geotagged UAV images available — "
            "cannot build UAV preview"
        )

    # Calculate geographic center of the flight.
    lats = [
        img["latitude"]
        for img in geotagged_images
    ]

    lons = [
        img["longitude"]
        for img in geotagged_images
    ]

    center_lat = sum(lats) / len(lats)
    center_lon = sum(lons) / len(lons)

    # Calculate squared distance from center.
    def dist_sq(img):
        return (
            (img["latitude"] - center_lat) ** 2
            + (img["longitude"] - center_lon) ** 2
        )

    # Pick image closest to flight centroid.
    closest = min(
        geotagged_images,
        key=dist_sq,
    )

    source_path = os.path.join(
        images_folder,
        closest["filename"],
    )

    if not os.path.isfile(source_path):
        raise FileNotFoundError(
            f"UAV image not found: {source_path}"
        )

    # Open representative UAV image.
    with Image.open(source_path) as img:
        # Convert to RGB for browser/map compatibility.
        img = img.convert("RGB")

        # Resize while preserving aspect ratio.
        img.thumbnail(
            (max_size, max_size)
        )

        out_path = os.path.join(
            PREVIEW_DIR,
            f"{observation_id}.png",
        )

        # Save representative image as PNG.
        img.save(
            out_path,
            format="PNG",
        )

    return out_path


def generate_uav_preview_by_time(
    images_folder: str,
    parsed_images: list[dict],
    observation_id: int,
    pick: str = "earliest",
    max_size: int = 1024,
) -> tuple[str, object]:
    """
    Picks the earliest- or latest-captured photo in a flight
    instead of the geographically-centered one.

    This is useful for demonstrating a within-flight time
    comparison when only one flight dataset is available.

    Parameters
    ----------
    images_folder:
        Folder containing the UAV images.

    parsed_images:
        List of parsed UAV image metadata dictionaries.

        Each dictionary must contain:
            - filename
            - captured_at

        captured_at should be a sortable datetime-like value,
        preferably a datetime object or ISO-formatted timestamp.

    observation_id:
        Database observation ID. Used as the output filename.

    pick:
        "earliest" to select the first captured image.
        "latest" to select the last captured image.

    max_size:
        Maximum size of the preview's longest edge.

    Returns
    -------
    tuple[str, object]
        A tuple containing:

        1. The generated preview file path.
        2. The selected image's captured_at value.
    """
    os.makedirs(
        PREVIEW_DIR,
        exist_ok=True,
    )

    if not parsed_images:
        raise ValueError(
            "No parsed UAV images available — "
            "cannot build time-based UAV preview"
        )

    if pick not in ("earliest", "latest"):
        raise ValueError(
            f"Invalid pick value '{pick}'. "
            "Expected 'earliest' or 'latest'."
        )

    # Only use images that have a capture timestamp.
    timed_images = [
        img
        for img in parsed_images
        if img.get("captured_at") is not None
    ]

    if not timed_images:
        raise ValueError(
            "No UAV images with captured_at timestamps available "
            "— cannot build time-based UAV preview"
        )

    # Sort images by capture time.
    sorted_images = sorted(
        timed_images,
        key=lambda img: img["captured_at"],
    )

    # Select the requested point in time.
    if pick == "earliest":
        chosen = sorted_images[0]
    else:
        chosen = sorted_images[-1]

    if not chosen.get("filename"):
        raise ValueError(
            "Selected UAV image does not contain a filename"
        )

    source_path = os.path.join(
        images_folder,
        chosen["filename"],
    )

    if not os.path.isfile(source_path):
        raise FileNotFoundError(
            f"UAV image not found: {source_path}"
        )

    # Open selected UAV image.
    with Image.open(source_path) as img:
        # Convert to RGB so the output is consistently
        # compatible with browser/map preview rendering.
        img = img.convert("RGB")

        # Resize while preserving the original aspect ratio.
        img.thumbnail(
            (max_size, max_size)
        )

        out_path = os.path.join(
            PREVIEW_DIR,
            f"{observation_id}.png",
        )

        # Save selected image as PNG.
        img.save(
            out_path,
            format="PNG",
        )

    return out_path, chosen["captured_at"]


def generate_lidar_preview(
    laz_path: str,
    crs,
    observation_id: int,
    grid_size: int = 400,
    sun_azimuth_deg: float = 315,
    sun_altitude_deg: float = 45,
) -> str:
    """
    Builds a grayscale hillshade PNG from a LAZ point cloud.

    Processing steps:
        1. Reads the actual X/Y/Z point data from the LAZ file.
        2. Bins the points into a grid_size x grid_size grid.
        3. Averages elevation for each grid cell.
        4. Fills gaps using nearest-neighbor interpolation.
        5. Calculates terrain slope and aspect.
        6. Applies simulated sunlight to create a hillshade.
        7. Saves the result as a transparent PNG.

    Parameters
    ----------
    laz_path:
        Path to the LAZ/LAS point-cloud file.

    crs:
        Coordinate reference system of the point cloud.
        Currently accepted for compatibility with the
        ingestion pipeline. The point cloud is assumed to
        already be in a projected coordinate system suitable
        for elevation calculations.

    observation_id:
        Database observation ID. Used as the output filename.

    grid_size:
        Number of cells along each grid dimension.

    sun_azimuth_deg:
        Direction from which the simulated sunlight comes,
        measured clockwise from north.

    sun_altitude_deg:
        Height of the simulated sun above the horizon.

    Returns
    -------
    str
        Local file path of the generated hillshade preview.
    """
    import laspy  # pyright: ignore[reportMissingImports]

    os.makedirs(
        PREVIEW_DIR,
        exist_ok=True,
    )

    # ---------------------------------------------------------
    # Read and process the LiDAR point cloud in chunks.
    # ---------------------------------------------------------
    # Streaming prevents large LAZ files from being loaded
    # entirely into memory during preview generation.
    # ---------------------------------------------------------

    # Stream the point cloud in chunks so large tiles never sit in memory.
    with laspy.open(laz_path) as reader:
        header = reader.header

        x_min, y_min = float(header.mins[0]), float(header.mins[1])
        x_max, y_max = float(header.maxs[0]), float(header.maxs[1])

        if x_max <= x_min or y_max <= y_min:
            raise ValueError("LiDAR point cloud does not cover a valid area")

        extent = [[x_min, x_max], [y_min, y_max]]
        sum_z = np.zeros((grid_size, grid_size), dtype=np.float64)
        counts = np.zeros((grid_size, grid_size), dtype=np.float64)

        for points in reader.chunk_iterator(2_000_000):
            x = np.asarray(points.x, dtype=np.float64)
            y = np.asarray(points.y, dtype=np.float64)
            z = np.asarray(points.z, dtype=np.float64)

            valid = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
            x, y, z = x[valid], y[valid], z[valid]

            if x.size == 0:
                continue

            s, _, _ = np.histogram2d(
                x, y, bins=grid_size, range=extent, weights=z
            )
            c, _, _ = np.histogram2d(
                x, y, bins=grid_size, range=extent
            )
            sum_z += s
            counts += c

    if counts.sum() == 0:
        raise ValueError("LiDAR point cloud contains no valid X/Y/Z points")

    with np.errstate(invalid="ignore", divide="ignore"):
        elevation_grid = sum_z / counts

    # ---------------------------------------------------------
    # Remember which cells originally contained no LiDAR data.
    #
    # These cells must remain transparent in the final image.
    # ---------------------------------------------------------

    original_nan_mask = np.isnan(
        elevation_grid
    )

    # ---------------------------------------------------------
    # Fill gaps for hillshade calculations.
    #
    # Nearest-neighbor filling prevents small holes in the
    # point cloud from producing holes throughout the
    # hillshade.
    # ---------------------------------------------------------

    filled = elevation_grid.copy()

    if (
        original_nan_mask.any()
        and not original_nan_mask.all()
    ):
        # Use a dependency-free nearest-neighbor-style fill
        # so preview generation does not require SciPy.
        for _ in range(10):
            missing = np.isnan(filled)

            if not missing.any():
                break

            padded = np.pad(
                filled,
                1,
                mode="edge",
            )

            candidates = [
                padded[:-2, 1:-1],
                padded[2:, 1:-1],
                padded[1:-1, :-2],
                padded[1:-1, 2:],
            ]

            for candidate in candidates:
                fillable = (
                    missing
                    & np.isfinite(candidate)
                )

                filled[fillable] = candidate[
                    fillable
                ]

    if np.isnan(filled).all():
        raise ValueError(
            "Unable to create an elevation grid from "
            "the LiDAR point cloud"
        )

    # ---------------------------------------------------------
    # Handle any remaining NaN cells.
    #
    # These can occur when a gap is too large for the fallback
    # interpolation. Use the mean elevation only for the
    # mathematical hillshade calculation.
    #
    # The original mask is still used for transparency.
    # ---------------------------------------------------------

    remaining_nan = np.isnan(filled)

    if remaining_nan.any():
        valid_elevations = filled[
            np.isfinite(filled)
        ]

        if valid_elevations.size == 0:
            raise ValueError(
                "LiDAR elevation grid contains no usable elevation"
            )

        filled[remaining_nan] = np.mean(
            valid_elevations
        )

    # ---------------------------------------------------------
    # Calculate grid cell size.
    #
    # The LiDAR data should normally be in a projected CRS
    # where X/Y are measured in meters or another linear unit.
    # ---------------------------------------------------------

    cell_size_x = (
        x_max - x_min
    ) / grid_size

    cell_size_y = (
        y_max - y_min
    ) / grid_size

    if (
        cell_size_x <= 0
        or cell_size_y <= 0
    ):
        raise ValueError(
            "Invalid LiDAR grid cell size"
        )

    # ---------------------------------------------------------
    # Calculate terrain gradient.
    # ---------------------------------------------------------

    dz_dy, dz_dx = np.gradient(
        filled,
        cell_size_y,
        cell_size_x,
    )

    # ---------------------------------------------------------
    # Calculate slope.
    # ---------------------------------------------------------

    slope = (
        np.pi / 2
        - np.arctan(
            np.hypot(
                dz_dx,
                dz_dy,
            )
        )
    )

    # ---------------------------------------------------------
    # Calculate terrain aspect.
    # ---------------------------------------------------------

    aspect = np.arctan2(
        -dz_dx,
        dz_dy,
    )

    # ---------------------------------------------------------
    # Convert sun position to radians.
    # ---------------------------------------------------------

    azimuth_rad = np.deg2rad(
        360.0
        - sun_azimuth_deg
        + 90.0
    )

    altitude_rad = np.deg2rad(
        sun_altitude_deg
    )

    # ---------------------------------------------------------
    # Calculate hillshade.
    #
    # Bright areas face the simulated light source.
    # Dark areas face away from it.
    # ---------------------------------------------------------

    shaded = (
        np.sin(altitude_rad)
        * np.sin(slope)
        + np.cos(altitude_rad)
        * np.cos(slope)
        * np.cos(
            azimuth_rad - aspect
        )
    )

    shaded = np.clip(
        shaded,
        0,
        1,
    )

    gray = (
        shaded * 255
    ).astype(np.uint8)

    # ---------------------------------------------------------
    # Build transparent RGBA image.
    #
    # Only cells that originally contained LiDAR points are
    # made visible. Interpolated cells are used internally for
    # hillshade calculation but remain transparent where the
    # original point cloud had no data.
    # ---------------------------------------------------------

    alpha = np.where(
        original_nan_mask,
        0,
        255,
    ).astype(np.uint8)

    rgba = np.dstack([
        gray,
        gray,
        gray,
        alpha,
    ])

    # ---------------------------------------------------------
    # Convert histogram orientation to image orientation.
    #
    # histogram2d creates:
    #   axis 0 -> X
    #   axis 1 -> Y
    #
    # Image arrays use:
    #   rows -> Y
    #   columns -> X
    #
    # Transpose first, then flip vertically so north/up is
    # represented correctly.
    # ---------------------------------------------------------

    rgba = np.transpose(
        rgba,
        (1, 0, 2),
    )

    rgba = np.flipud(
        rgba
    )

    # ---------------------------------------------------------
    # Save preview.
    # ---------------------------------------------------------

    out_path = os.path.join(
        PREVIEW_DIR,
        f"{observation_id}.png",
    )

    Image.fromarray(
        rgba,
        mode="RGBA",
    ).save(out_path)

    return out_path
def render_sentinel2_crop(
    bands: list[dict],
    bbox: tuple[float, float, float, float],
    max_size: int = 1024,
) -> bytes:
    """True-colour PNG of a lon/lat box cut from a Sentinel-2 scene at native resolution.

    Pixels outside the scene are transparent. Raises ValueError if the box misses the scene.
    """
    import io

    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    paths = {b["band_name"]: b["file_path"] for b in bands}
    for required in ("B04", "B03", "B02"):
        if required not in paths:
            raise ValueError(f"Missing {required} band")

    min_lon, min_lat, max_lon, max_lat = bbox
    channels = []

    for name in ("B04", "B03", "B02"):
        with rasterio.open(paths[name]) as src:
            left, bottom, right, top = transform_bounds(
                "EPSG:4326", src.crs, min_lon, min_lat, max_lon, max_lat
            )
            window = from_bounds(left, bottom, right, top, transform=src.transform)

            scale = min(1.0, max_size / max(window.width, window.height))
            shape = (
                max(1, int(window.height * scale)),
                max(1, int(window.width * scale)),
            )

            channels.append(
                src.read(
                    1, window=window, out_shape=shape, boundless=True, fill_value=0
                ).astype(np.float32)
            )

    valid = channels[0] > 0
    if not valid.any():
        raise ValueError("Box does not intersect the scene")

    def stretch(band):
        lo, hi = np.percentile(band[valid], [2, 98])
        return (np.clip((band - lo) / (hi - lo + 1e-6), 0, 1) * 255).astype(np.uint8)

    rgba = np.dstack([*(stretch(c) for c in channels), valid.astype(np.uint8) * 255])

    buffer = io.BytesIO()
    Image.fromarray(rgba).save(buffer, format="PNG")
    return buffer.getvalue()