import os

import boto3  # pyright: ignore[reportMissingImports]
from botocore import UNSIGNED  # pyright: ignore[reportMissingImports]
from botocore.config import Config  # pyright: ignore[reportMissingImports]


# Current public NOAA/Unidata NEXRAD Level II archive bucket.
BUCKET = "unidata-nexrad-level2"


def get_s3_client():
    """
    Creates an anonymous S3 client.

    The NEXRAD archive is a public dataset, so AWS credentials
    are not required.
    """
    return boto3.client(
        "s3",
        region_name="us-east-1",
        config=Config(
            signature_version=UNSIGNED
        ),
    )


def list_scans(
    station_id: str,
    date: str,
) -> list[str]:
    """
    Returns S3 keys for all NEXRAD Level II volume scans
    for a station on a specific date.

    Parameters
    ----------
    station_id:
        Four-character radar station ID, for example "KTLX".

    date:
        Date in YYYY/MM/DD format, for example "2023/04/01".

    Returns
    -------
    list[str]
        S3 object keys for the available radar scans.
    """
    s3 = get_s3_client()

    prefix = f"{date}/{station_id}/"

    paginator = s3.get_paginator(
        "list_objects_v2"
    )

    keys = []

    for page in paginator.paginate(
        Bucket=BUCKET,
        Prefix=prefix,
    ):
        for obj in page.get("Contents", []):
            key = obj["Key"]

            # Skip metadata-only companion files.
            if key.endswith("_MDM"):
                continue

            keys.append(key)

    return keys


def download_scan(
    s3_key: str,
    dest_folder: str,
) -> str:
    """
    Downloads a NEXRAD Level II scan from the public S3
    archive and returns the local file path.

    Parameters
    ----------
    s3_key:
        Full S3 object key returned by list_scans().

    dest_folder:
        Local directory where the radar file should be saved.

    Returns
    -------
    str
        Local path to the downloaded radar file.
    """
    s3 = get_s3_client()

    filename = s3_key.split("/")[-1]

    local_path = os.path.join(
        dest_folder,
        filename,
    )

    os.makedirs(
        dest_folder,
        exist_ok=True,
    )

    s3.download_file(
        BUCKET,
        s3_key,
        local_path,
    )

    return local_path
