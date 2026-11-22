
import os
import json
from importlib import import_module
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from app.config import settings


TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
CATALOG_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
S3_ENDPOINT = "https://eodata.dataspace.copernicus.eu"


def _require(*names: str) -> None:
    missing = [n for n in names if not getattr(settings, n)]

    if missing:
        raise RuntimeError(
            f"Missing Copernicus settings in .env: {', '.join(missing)}"
        )


def get_access_token() -> str:
    """OAuth client_credentials token — used for catalog search."""

    _require(
        "copernicus_client_id",
        "copernicus_client_secret",
    )

    request = Request(
        TOKEN_URL,
        data=urlencode({
            "client_id": settings.copernicus_client_id,
            "client_secret": settings.copernicus_client_secret,
            "grant_type": "client_credentials",
        }).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    with urlopen(request) as response:
        return json.loads(response.read())["access_token"]


def get_s3_client():
    _require(
        "copernicus_s3_access_key",
        "copernicus_s3_secret_key",
    )

    try:
        boto3 = import_module("boto3")
    except ImportError as exc:
        raise RuntimeError(
            "The boto3 package is required for Copernicus S3 access."
        ) from exc

    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=settings.copernicus_s3_access_key,
        aws_secret_access_key=settings.copernicus_s3_secret_key,
        region_name="default",
    )


def bbox_to_polygon(bbox: str) -> str:
    min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(","))

    return (
        f"{min_lon} {min_lat}, {max_lon} {min_lat}, "
        f"{max_lon} {max_lat}, {min_lon} {max_lat}, {min_lon} {min_lat}"
    )


def list_product_files(s3_prefix: str):
    s3 = get_s3_client()
    paginator = s3.get_paginator("list_objects_v2")

    files = []

    for page in paginator.paginate(Bucket="eodata", Prefix=s3_prefix):
        for obj in page.get("Contents", []):
            files.append({
                "key": obj["Key"],
                "size_mb": round(obj["Size"] / 1e6, 2),
            })

    return files

def download_product_s3(
    s3_prefix: str, dest_folder: str, include: str | None = None
) -> str:
    """
    Downloads the files under a .SAFE product prefix from Copernicus's S3
    bucket, preserving folder structure. If `include` (a regex) is given,
    only keys matching it are downloaded.
    """
    import re

    s3_prefix = s3_prefix.removeprefix("/eodata/").removeprefix("eodata/")
    pattern = re.compile(include) if include else None

    s3 = get_s3_client()
    paginator = s3.get_paginator("list_objects_v2")

    safe_name = s3_prefix.rstrip("/").split("/")[-1]
    local_root = os.path.join(dest_folder, safe_name)

    file_count = 0
    total_bytes = 0

    for page in paginator.paginate(Bucket="eodata", Prefix=s3_prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]

            if pattern and not pattern.search(key):
                continue

            relative_path = key[len(s3_prefix):].lstrip("/")
            local_path = os.path.join(local_root, relative_path)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)

            print(f"Downloading: {relative_path} ({obj['Size']/1e6:.2f} MB)")
            s3.download_file("eodata", key, local_path)

            file_count += 1
            total_bytes += obj["Size"]

    print(f"Done. {file_count} files, {total_bytes/1e9:.2f} GB total.")
    return local_root