"""一次性下载前端依赖到 web/vendor（运行时不依赖 CDN）。"""
import sys
from pathlib import Path

import requests

V = Path(__file__).resolve().parents[1] / "web" / "vendor"
FILES = {
    "echarts.min.js": "https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js",
    "cytoscape.min.js": "https://cdn.jsdelivr.net/npm/cytoscape@3.30.2/dist/cytoscape.min.js",
    # Manrope，SIL Open Font License 1.1（fontsource 打包）
    "manrope-latin-600-normal.woff2": "https://cdn.jsdelivr.net/npm/@fontsource/manrope@5.1.0/files/manrope-latin-600-normal.woff2",
    "manrope-latin-800-normal.woff2": "https://cdn.jsdelivr.net/npm/@fontsource/manrope@5.1.0/files/manrope-latin-800-normal.woff2",
    "LICENSE-manrope.txt": "https://cdn.jsdelivr.net/npm/@fontsource/manrope@5.1.0/LICENSE",
}


def main():
    V.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        p = V / name
        if p.exists() and p.stat().st_size > 0:
            print("cached", name)
            continue
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        p.write_bytes(r.content)
        print("ok", name, len(r.content))


if __name__ == "__main__":
    sys.exit(main())
