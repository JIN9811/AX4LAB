#!/usr/bin/env python3
"""Reproduce retained X2D SKU silhouettes from the included vendor photos.

Optional rebuild step using opencv-python and numpy. Does not download images
or change the original photos; outputs normalized polygon coordinates only.
"""
import hashlib
import json
from pathlib import Path
import cv2

ROOT = Path(__file__).resolve().parent

def main():
    profiles = {}
    for name in ('fae053', 'fae054'):
        path = ROOT/'sources/official-reference'/f'replace-toolhead-housing__{name}.png'
        image = cv2.imread(str(path))
        if image is None:
            raise ValueError(f'Cannot read {path}')
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        mask = (gray < 215).astype('uint8') * 255
        mask[:20] = 0; mask[-20:] = 0; mask[:, :20] = 0; mask[:, -20:] = 0
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contour = max(contours, key=cv2.contourArea)
        x, y, w, h = cv2.boundingRect(contour)
        points = cv2.approxPolyDP(contour, 4, True)[:, 0].astype(float)
        points[:, 0] = (points[:, 0] - (x + (w-1)/2)) / (w-1)
        points[:, 1] = (y + h - 1 - points[:, 1]) / (w-1)
        profiles[name] = {
            'source_url': f'https://public-cdn.bblmw.com/wiki/new/x2d/sku_pics/{name}.png',
            'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'crop_px': [x, y, w, h], 'height_over_width': (h-1)/(w-1),
            'points_width_normalized': points.tolist(),
            'method': 'Largest external dark-product contour (<215 grayscale), source border excluded; Douglas-Peucker 4 px. Photo silhouette, not perspective-calibrated manufacturing dimensions.'
        }
    target = ROOT/'sources/photo-profiles.json'
    target.write_text(json.dumps(profiles, indent=2))
    print(target)

if __name__ == '__main__':
    main()
