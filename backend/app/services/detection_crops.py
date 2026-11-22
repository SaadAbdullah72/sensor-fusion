import os

from PIL import Image, ImageDraw


def crop_detection(row, size: int = 240, draw_box: bool = True):
    """The source photo cropped around one detection (None if unavailable).

    `row` needs: bbox_px, filename, file_path.
    """
    if not row.bbox_px or not row.filename:
        return None

    path = os.path.join(row.file_path.split("#")[0], row.filename)
    if not os.path.isfile(path):
        return None

    x1, y1, x2, y2 = row.bbox_px

    with Image.open(path) as im:
        im = im.convert("RGB")

        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        half = max(max(x2 - x1, y2 - y1) * 1.25, 80)
        left, top = max(0, int(cx - half)), max(0, int(cy - half))
        right, bottom = min(im.width, int(cx + half)), min(im.height, int(cy + half))

        crop = im.crop((left, top, right, bottom))

    if draw_box:
        ImageDraw.Draw(crop).rectangle(
            (x1 - left, y1 - top, x2 - left, y2 - top),
            outline=(255, 235, 59),
            width=max(2, crop.width // 100),
        )

    crop.thumbnail((size, size))
    return crop