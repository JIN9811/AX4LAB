"""Build the guide pages and a self-contained, executed workshop from a source checkout."""
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

import mistune
import nbformat
from nbclient import NotebookClient

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STATIC = ROOT / "runtime/web/static/tutorials"
KIT = "AX4LAB-Harness"
DOCS = ("docs/tutorials/harness_workshop.*.md", "docs/concepts/agent_harness.*.md",
        "system/runtime/agent_harness.md")
FILES = ("[0-9][0-9]_*.ipynb", "requirements.lock", "lab.py", "lab_profile.py",
         "compare.py", "virtual_campaign.py", "start.py", "data/examples/reproduction.zip", "run_lab.sh", "requirements.txt", "workshop.py", "launch.py",
         "owner.py", "campaign.py", "data/examples/0[4-8].json", "data/examples/coupon-01.png",
         "sources.txt", "web/index.html", "web/main.js", "web/main.css",
         "data/cycle.json", "data/profiles.json", "data/traces/*.json")
STYLE = """
:root{color-scheme:dark;font:16px/1.65 system-ui,sans-serif;color:#d5e1ee;background:#0b1320}
body{max-width:880px;margin:auto;padding:28px clamp(16px,4vw,50px) 80px}
nav{display:flex;gap:16px;font-size:14px;color:#9bb2c8;border-bottom:1px solid #31455c;padding-bottom:14px}
nav strong{margin-right:auto}h1,h2{line-height:1.24;color:#f5f8ff;letter-spacing:-.025em}
h1{font-size:clamp(26px,4vw,36px);margin:32px 0 12px}h2{font-size:21px;margin-top:36px}
a,code{color:#82d9f0}a{text-underline-offset:3px}code{font-size:.9em;overflow-wrap:anywhere}
pre{padding:16px;border:1px solid #31455c;background:#111f31;white-space:pre-wrap}
table{border-collapse:collapse;font-size:15px}td,th{text-align:left;vertical-align:top;border-bottom:1px solid #31455c;padding:10px}
th{background:#172638}td:first-child{width:22%}li{margin-bottom:10px}summary{cursor:pointer}
@media(max-width:640px){thead{display:none}tr,td,td:first-child{box-sizing:border-box;display:block;width:100%}td{border:0;padding:4px 0}td:first-child{font-weight:600;color:white}tr{border-bottom:1px solid #31455c;padding:10px 0}}
"""


def guide(lang):
    """Render the same maintained Markdown in the web app and the standalone kit."""
    doc = ROOT / f"docs/tutorials/harness_workshop.{lang}.md"
    content = doc.read_text(encoding="utf-8").split("-->", 1)[1].strip()
    refs = {}

    def link(match):
        dest, title = match.groups()
        path = (doc.parent / dest).resolve()
        assert path.is_file(), dest
        if path.name.startswith("harness_workshop."):
            return f'<a href="guide.{path.name.split(".")[1]}.html">{title}</a>'
        ref = path.relative_to(ROOT).as_posix()
        key = refs.setdefault(ref, len(refs) + 1)
        return f'<a href="#file-{key}" title="{html.escape(ref)}">{title}</a>'

    body = mistune.create_markdown(plugins=["table"])(content)
    body = re.sub(r'<a href="([^"]+)">([^<]+)</a>', link, body)
    title = content.splitlines()[0].lstrip("# ")
    refs_html = "".join(f'<li id="file-{n}"><code>{html.escape(path)}</code></li>' for path, n in refs.items())
    heading = "Files in the kit" if lang == "en" else "실습 패키지 안의 파일 경로"
    return f"""<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · AX4LAB</title><style>{STYLE}li:target{{background:#1c3852}}</style>
<nav><strong>AX4LAB · Jupyter</strong><a href="guide.en.html">EN</a><a href="guide.ko.html">KO</a></nav>
<main>{body}<h2>{heading}</h2><ol>{refs_html}</ol></main></html>"""


def build():
    for lang in ("en", "ko"):
        (STATIC / f"guide.{lang}.html").write_text(guide(lang), encoding="utf-8")
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    # Do not inherit imports or the live workshop's inspector during a reference build.
    for key in ("PYTHONPATH", "AX4LAB_WORKSHOP_FEED", "AX4LAB_WORKSHOP_ROOM", "ATR_LAYOUT_CONFIG",
                "ATR_PATH_BINDINGS", "ATR_INSTALL_PROFILE", "AX4LAB_WORKSHOP_MODEL", "AX4LAB_WORKSHOP_BASE_URL"):
        os.environ.pop(key, None)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with TemporaryDirectory(prefix="ax4lab-kit-") as tmp:
        root = Path(tmp) / KIT
        station = root / HERE.relative_to(ROOT)
        selected = [ROOT / "runtime" / rel for rel in (HERE / "sources.txt").read_text().splitlines()]
        selected.extend(file for pattern in DOCS for file in ROOT.glob(pattern))
        selected.extend(file for pattern in FILES for file in HERE.glob(pattern))
        selected.extend(STATIC / f"guide.{lang}.html" for lang in ("en", "ko"))
        files = []
        for source in selected:
            target = root / source.relative_to(ROOT)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy(source, target)
            files.append(target)
        shutil.copyfile(station/"start.py", root/"start.py")
        files.append(root/"start.py")
        intro = root / "README.md"
        intro.write_text("""# AX4LAB · Harness workshop

Use Python 3.11–3.13. Run `python start.py` in this folder. The first launch installs a
separate Python environment. Open [the guide](docs/tutorials/harness_workshop.en.md) or
[한국어 실습](docs/tutorials/harness_workshop.ko.md). Rendered guides are in
`runtime/web/static/tutorials/`. Start with 01 for the harness, 04 for the experiment cycle or 10 for a new lab.
Run 04 through 09 in order to carry your results forward, or use a bundled example. In JupyterLab,
open the adjacent `executed-*.ipynb` files to see reference outputs without running a model.
The default lessons run offline after installation. A new inference needs a local CLI and model.

## A virtual lab in one folder

```sh
python start.py init --room ./class --name "Materials lab" --printers Atlas Boreas
python start.py doctor --room ./class
python start.py run --room ./class --lhs 4 --bo 6
python start.py replay runtime/workshops/harness/data/examples/reproduction.zip --room ./class
python start.py workshop --room ./class
```

Use `--domain airless_straight` for the tire study. Use `--meshes` to carry the generated STL files.
Run results appear under `class/results/`. Open report.html or load reproduction.zip in lesson 12.
A fresh install needs network access or a populated Python package cache. The virtual campaign
uses deterministic teaching data. It cannot establish real equipment or material performance.

Source and documentation © their respective AX4LAB authors. See [license status](runtime/LICENSE).
The base revision identifies the checkout. SOURCE_MANIFEST.json records the packaged working files.
""", encoding="utf-8")
        files.append(intro)
        for source in sorted(station.glob("[0-9][0-9]_*.ipynb")):
            book = nbformat.read(source, as_version=4)
            nbformat.validate(book)
            NotebookClient(book, timeout=120, kernel_name="python3",
                           resources={"metadata": {"path": str(station)}}).execute()
            nbformat.validate(book)
            copy = station / ("executed-" + source.name)
            nbformat.write(book, copy)
            files.append(copy)
            print(source.name, sum(c.cell_type == "code" for c in book.cells), "executed", flush=True)
        # Every stand-alone entry point should use the same handoff as the reference run.
        for example in (station / "data/examples").iterdir():
            if example.suffix != ".zip":
                shutil.copyfile(station / "results/campaign" / example.name, example)
        manifest = root / "SOURCE_MANIFEST.json"
        manifest.write_text(json.dumps({
            "base_revision": revision, "source": "working tree", "python": sys.version.split()[0],
            "sha256": {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(files)}
        }, indent=2) + "\n")
        with ZipFile(root.with_suffix(".zip"), "w", compression=ZIP_DEFLATED) as archive:
            for file in sorted([*files, manifest]):
                archive.write(file, file.relative_to(tmp))
        for source in selected:
            if source.parent == HERE / "data/examples":
                continue  # These are generated from the packaged lessons above.
            if source.read_bytes() != (root / source.relative_to(ROOT)).read_bytes():
                raise RuntimeError(f"Source changed during build. Rebuild the kit after {source.name} settles.")
        example = station / "data/examples/reproduction.zip"
        with ZipFile(example) as sample:
            (STATIC / "example-report.html").write_bytes(sample.read("report.html"))
        shutil.copyfile(example, STATIC / "example-study.zip")
        target = STATIC / (KIT + ".zip")
        shutil.copyfile(root.with_suffix(".zip"), target.with_suffix(".zip.tmp"))
        target.with_suffix(".zip.tmp").replace(target)
        print(target, target.stat().st_size, "bytes")


if __name__ == "__main__":
    build()
