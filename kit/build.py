#!/usr/bin/env python3
"""
Assemble the published site into _site/ from site.conf.

    python3 kit/build.py            # build into _site/
    python3 kit/build.py --serve    # build, then preview at http://localhost:8000/

This is the same script the deploy workflow runs, so what you preview is what
gets published. It does four things:

  1. Copies ONLY the files and folders named in site.conf's [publish] section.
     Anything not named there (README, tools, drafts, unused images) never
     reaches the web.
  2. Removes macOS clutter (.DS_Store, ._*) that leaks folder contents.
  3. Writes manifest.json into each folder listed under [manifests], so the
     page can find its images on hosts that don't list directories.
  4. If [products] is set, reads every product folder and writes
     products.json, refusing to build if a product file has a mistake.

Image metadata (GPS, camera serials) is stripped afterwards by the workflow
with exiftool; see .github/workflows/deploy.yml.

Part of site-kit. Don't edit it in a single site: change it in site-kit and
run kit/sync.sh in each site so they all stay identical.
"""

import configparser
import http.server
import json
import os
import re
import shutil
import sys
from functools import partial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_site")
IMAGE_RE = re.compile(r"\.(jpe?g|png|webp|gif|avif)$", re.I)
CLUTTER = (".DS_Store",)


def fail(msg):
    sys.exit(f"\nBUILD STOPPED: {msg}\n")


def words(value):
    """Split a config value on whitespace and newlines, ignoring comments."""
    out = []
    for line in (value or "").splitlines():
        line = line.split("#", 1)[0]
        out.extend(line.split())
    return out


def safe_rel(path):
    """Reject absolute paths and anything that climbs out of the repo."""
    norm = os.path.normpath(path)
    if os.path.isabs(norm) or norm.startswith(".."):
        fail(f"'{path}' in site.conf points outside this folder.")
    return norm


def load_conf():
    conf_path = os.path.join(ROOT, "site.conf")
    if not os.path.exists(conf_path):
        fail("site.conf not found next to the kit/ folder.")
    conf = configparser.ConfigParser(inline_comment_prefixes=("#",))
    conf.read(conf_path, encoding="utf-8")
    return conf


def copy_allow_list(conf):
    pub = conf["publish"] if conf.has_section("publish") else {}
    files = [safe_rel(p) for p in words(pub.get("files"))]
    dirs = [safe_rel(p) for p in words(pub.get("dirs"))]
    optional = [safe_rel(p) for p in words(pub.get("optional"))]
    if not files:
        fail("site.conf [publish] names no files. At least index.html is needed.")

    for rel in files:
        src = os.path.join(ROOT, rel)
        if not os.path.isfile(src):
            fail(f"'{rel}' is listed in site.conf but doesn't exist.")
        os.makedirs(os.path.dirname(os.path.join(OUT, rel)), exist_ok=True)
        shutil.copy2(src, os.path.join(OUT, rel))

    for rel in optional:
        src = os.path.join(ROOT, rel)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(os.path.join(OUT, rel)), exist_ok=True)
            shutil.copy2(src, os.path.join(OUT, rel))
        elif os.path.isdir(src):
            shutil.copytree(src, os.path.join(OUT, rel), dirs_exist_ok=True)

    for rel in dirs:
        src = os.path.join(ROOT, rel)
        if not os.path.isdir(src):
            fail(f"folder '{rel}' is listed in site.conf but doesn't exist.")
        shutil.copytree(src, os.path.join(OUT, rel), dirs_exist_ok=True)


def remove_clutter():
    for dirpath, _, filenames in os.walk(OUT):
        for f in filenames:
            if f in CLUTTER or f.startswith("._"):
                os.remove(os.path.join(dirpath, f))


def write_image_manifests(conf):
    if not conf.has_section("manifests"):
        return
    for rel in words(conf["manifests"].get("images")):
        d = os.path.join(OUT, safe_rel(rel))
        if not os.path.isdir(d):
            fail(f"[manifests] names '{rel}', which wasn't published.")
        files = sorted(f for f in os.listdir(d) if IMAGE_RE.search(f))
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump(files, fh, indent=0)
        print(f"  {len(files)} image(s) listed in {rel.rstrip('/')}/manifest.json")


# ── products ──────────────────────────────────────────────────────────────
# Each product is a folder:   products/robin-card/
#                                 product.txt
#                                 1.jpg  2.jpg ...   (shown in name order)
#
# product.txt is "key: value" lines, then a line of three dashes, then the
# description. See PRODUCTS.md in site-kit for every field.

FIELDS = {
    "name": str, "price": float, "category": str, "stock": int,
    "buy_link": str, "wholesale_price": float, "wholesale_min": int,
    "wholesale_pack": int, "hidden": str, "order": int,
}
REQUIRED = ("name", "price")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STRIPE_RE = re.compile(r"^https://buy\.stripe\.com/[A-Za-z0-9_/-]+$")


def parse_product(folder, slug):
    path = os.path.join(folder, "product.txt")
    where = f"products/{slug}/product.txt"
    if not os.path.isfile(path):
        fail(f"products/{slug}/ has no product.txt.")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    head, _, body = text.partition("\n---")
    item = {"id": slug}
    for n, line in enumerate(head.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            fail(f"{where} line {n}: expected 'field: value', got '{line.strip()}'.")
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower().replace(" ", "_")
        if key not in FIELDS:
            fail(f"{where} line {n}: unknown field '{key}'. "
                 f"Known fields: {', '.join(FIELDS)}.")
        if value == "":
            continue
        kind = FIELDS[key]
        try:
            if kind is float:
                value = round(float(value.lstrip("£")), 2)
            elif kind is int:
                value = int(value)
        except ValueError:
            fail(f"{where} line {n}: '{key}' should be a number, got '{value}'.")
        item[key] = value

    for key in REQUIRED:
        if key not in item:
            fail(f"{where} is missing '{key}'.")
    if "buy_link" in item and not STRIPE_RE.match(item["buy_link"]):
        fail(f"{where}: buy_link must be a Stripe payment link "
             f"(https://buy.stripe.com/...).")
    if item.get("hidden", "").lower() in ("yes", "true"):
        return None
    item.pop("hidden", None)

    item["description"] = [p.strip().replace("\n", " ")
                           for p in body.strip().split("\n\n") if p.strip()]
    item["images"] = sorted(f for f in os.listdir(folder) if IMAGE_RE.search(f))
    if not item["images"]:
        fail(f"products/{slug}/ has no photo. Add at least one .jpg or .png.")
    return item


def write_products(conf):
    if not conf.has_section("products"):
        return
    rel = safe_rel(conf["products"].get("dir", "products"))
    src = os.path.join(ROOT, rel)
    if not os.path.isdir(src):
        fail(f"[products] dir '{rel}' doesn't exist.")
    dst = os.path.join(OUT, rel)
    os.makedirs(dst, exist_ok=True)
    items = []
    for slug in sorted(os.listdir(src)):
        folder = os.path.join(src, slug)
        if not os.path.isdir(folder):
            continue
        if not SLUG_RE.match(slug):
            fail(f"product folder '{slug}' should be lower-case letters, "
                 f"numbers and dashes only, e.g. robin-card.")
        item = parse_product(folder, slug)
        if item is None:
            continue
        os.makedirs(os.path.join(dst, slug), exist_ok=True)
        for img in item["images"]:
            shutil.copy2(os.path.join(folder, img), os.path.join(dst, slug, img))
        items.append(item)
    items.sort(key=lambda p: (p.get("order", 10**6), p["name"].lower()))
    with open(os.path.join(dst, "products.json"), "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=1, ensure_ascii=False)
    print(f"  {len(items)} product(s) written to {rel}/products.json")


def main():
    conf = load_conf()
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    copy_allow_list(conf)
    remove_clutter()
    write_image_manifests(conf)
    write_products(conf)
    count = sum(len(f) for _, _, f in os.walk(OUT))
    print(f"Built _site/ ({count} files).")

    if "--serve" in sys.argv:
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=OUT)
        print("Preview at http://localhost:8000/  (Ctrl-C to stop)")
        http.server.ThreadingHTTPServer(("127.0.0.1", 8000), handler).serve_forever()


if __name__ == "__main__":
    main()
