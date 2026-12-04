"""Runs GeoCLIP inside the EDITH container on ARM: checks the CPU-only PyTorch build,
times a photo, and reports memory (docs/DEPLOY.md quotes these numbers)."""

from __future__ import annotations

import io
import logging
import resource
import time

import torch
from PIL import Image

from edith.geo import geoclip_prior

logging.basicConfig(level=logging.INFO)
print("torch", torch.__version__, "cuda build:", torch.version.cuda)
assert torch.version.cuda is None, "expected the CPU-only PyTorch build"
assert geoclip_prior.installed(), "geoclip is not installed"

img = Image.new("RGB", (640, 480))
for x in range(640):
    for y in range(0, 480, 4):
        img.putpixel((x, y), (x % 256, y % 256, (x * y) % 256))
buf = io.BytesIO()
img.save(buf, "JPEG")

t0 = time.monotonic()
points = geoclip_prior.predict(buf.getvalue(), top_k=5)
t1 = time.monotonic()
points_again = geoclip_prior.predict(buf.getvalue(), top_k=5)
t2 = time.monotonic()

assert points, "GeoCLIP returned nothing"
rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(f"first run (loads model): {t1 - t0:.1f}s, second run: {t2 - t1:.1f}s")
print(f"peak memory: {rss_mb:.0f} MB")
print("top guesses:", points[:3])
