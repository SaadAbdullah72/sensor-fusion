import os
import time
from xml.etree import ElementTree

import requests  # type: ignore[reportMissingModuleSource]

S3_BUCKET_URL = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
USER_AGENT = "Mozilla/5.0 (compatible; sensor-fusion-prototype/1.0)"


def list_project_files(prefix: str, max_keys: int = 50) -> list[str]:
    """
    Lists .laz files under a prefix in NOAA's public coastal LiDAR S3 bucket.
    No AWS credentials needed.
    e.g. prefix='laz/geoid18/8488/BLK_24/'
    """
    resp = requests.get(
        S3_BUCKET_URL,
        params={"list-type": "2", "prefix": prefix, "max-keys": max_keys},
        timeout=30,
    )
    resp.raise_for_status()

    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    root = ElementTree.fromstring(resp.content)
    keys = [
        el.text
        for el in root.findall(".//s3:Key", ns)
        if el.text and el.text.endswith(".laz")
    ]

    return [f"{S3_BUCKET_URL}/{key}" for key in keys]


def download_file(url: str, dest_dir: str, attempts: int = 6) -> str:
    """
    Downloads a file over HTTPS into dest_dir and returns its path.

    - Retries on 429/503 with backoff (honours Retry-After).
    - Resumes an interrupted download from <file>.part.
    - Raises ValueError if the file is empty, truncated or never completes.
    """
    os.makedirs(dest_dir, exist_ok=True)
    dest_path = os.path.join(dest_dir, url.split("/")[-1])
    part_path = dest_path + ".part"
    last_error = "unknown error"

    for attempt in range(attempts):
        resume_from = os.path.getsize(part_path) if os.path.exists(part_path) else 0
        headers = {"User-Agent": USER_AGENT}
        if resume_from:
            headers["Range"] = f"bytes={resume_from}-"

        total = 0

        try:
            with requests.get(
                url, stream=True, timeout=(15, 120), headers=headers
            ) as resp:
                if resp.status_code in (429, 503):
                    retry_after = resp.headers.get("Retry-After", "")
                    wait = int(retry_after) if retry_after.isdigit() else 5 * 2**attempt
                    last_error = f"HTTP {resp.status_code} (rate limited)"
                    time.sleep(min(wait, 120))
                    continue

                resp.raise_for_status()  # other 4xx/5xx: fail immediately

                resumed = resp.status_code == 206 and resume_from > 0
                total = int(resp.headers.get("Content-Length", 0)) + (
                    resume_from if resumed else 0
                )

                with open(part_path, "ab" if resumed else "wb") as f:
                    for chunk in resp.iter_content(chunk_size=1 << 20):
                        f.write(chunk)

        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ) as exc:
            last_error = str(exc)
            time.sleep(5)
            continue

        size = os.path.getsize(part_path)

        if size > 0 and (not total or size >= total):
            os.replace(part_path, dest_path)
            return dest_path

        last_error = f"incomplete download ({size}/{total} bytes)"

    raise ValueError(
        f"Download failed after {attempts} attempts: {last_error} ({url})"
    )