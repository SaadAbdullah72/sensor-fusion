import glob
from importlib import import_module
import sys

try:
    Image = import_module("PIL.Image")
except ModuleNotFoundError as exc:
    if exc.name == "PIL":
        raise SystemExit("Pillow is required; install it with: python -m pip install Pillow") from exc
    raise

folder = sys.argv[1]
files = sorted(glob.glob(f"{folder}/*.[jJ][pP][gG]"))
print(len(files), "images")

im = Image.open(files[0])
print("size:", im.size)
print("GPS:", dict(im.getexif().get_ifd(0x8825)))

xmp = im.info.get("xmp", b"")
if isinstance(xmp, str):
    xmp = xmp.encode()
for tag in (b"GimbalYawDegree", b"GimbalPitchDegree", b"RelativeAltitude", b"FlightYawDegree"):
    print(tag.decode(), tag in xmp)