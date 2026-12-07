#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch the pinned runtime dependencies and OCR models for subtitleOCR.

The add-on ships its own offline OCR stack, but the binaries are not kept in
source control.  Run this script once before ``tools/build.py``:

    python tools/fetch_vendor.py

It downloads pinned wheels from PyPI, extracts the required directories into
``addon/globalPlugins/subtitleOCR/_vendor``, extracts the OCR models into
``addon/globalPlugins/subtitleOCR/models/<pack>`` and records SHA-256 digests in
``vendor_manifest.json``.

Three model packs are fetched (PaddleOCR / PP-OCR generations 4 to 6):

* ``ppocr_v4`` - PP-OCRv4 mobile, the oldest generation,
* ``ppocr_v5`` - PP-OCRv5 mobile, the default pack,
* ``ppocr_v6`` - PP-OCRv6 small, the newest generation and the biggest pack.

Everything is cached in ``tools/.cache`` so that later runs are offline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
VENDOR = ADDON / "_vendor"
MODELS = ADDON / "models"
CACHE = ROOT / "tools" / ".cache"
MANIFEST = ADDON / "vendor_manifest.json"

PY_TAG = "cp313"
ABI_TAG = "cp313"
PLATFORM = "win_amd64"
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"

#: Packages whose Python packages are copied into ``_vendor``.
VENDOR_PACKAGES = (
	{
		"name": "numpy",
		"version": "2.1.3",
		# Pinned SHA-256 of the wheel file itself.  The PyPI JSON API supplies a
		# digest, but that digest comes from the same server as the download, so
		# a compromised account or mirror could change both.  Pinning it here is
		# the last line of defence for the released add-on.
		"wheel_sha256": "747641635d3d44bcb380d950679462fae44f54b131be347d5ec2bce47d3df9ed",
		"prefixes": ("numpy/", "numpy.libs/", "numpy-2.1.3.dist-info/"),
		"needed": ("numpy/__init__.py", "numpy.libs"),
	},
	{
		"name": "onnxruntime-directml",
		"version": "1.24.4",
		"wheel_sha256": "2f1031cb2281e5b27cca9efe0b9399317c7286e4d226f7a79d4ab79bbd94d19e",
		"prefixes": ("onnxruntime/", "onnxruntime_directml-1.24.4.dist-info/"),
		"needed": ("onnxruntime/capi/onnxruntime_pybind11_state.pyd",),
	},
)

#: PaddleOCR's 6623 character dictionary used by PP-OCRv4.
DICT_V1_URLS = (
	"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/paddle/PP-OCRv4/rec/ch_PP-OCRv4_rec_mobile/ppocr_keys_v1.txt",
	"https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/ppocr/utils/ppocr_keys_v1.txt",
	"https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.7/ppocr/utils/ppocr_keys_v1.txt",
)
DICT_V1_SHA256 = "28b2362ad4ab2dc38769aa72feb535e3a9ddb3fd2a7585a05920e6393b1dc7f7"
DICT_V1_SIZE = 26249
#: Optional local copies of the same dictionary, used when there is no network
#: (some third-party OCR installations ship an identical character list).
DICT_V1_FALLBACKS = (
	Path(r"C:\Program Files (x86)\zdsr\zdsr\addins\OCR\PaddleOCRjson\PaddleOCR-json_v1.4.1\models\dict_chinese.txt"),
)

MODEL_PACKS: tuple[dict[str, Any], ...] = (
	{
		"id": "ppocr_v4",
		"label": "PP-OCRv4",
		"wheel": {
			"name": "rapidocr-onnxruntime",
			"version": "1.4.4",
			"wheel_sha256": "971d7d5f223a7a808662229df1ef69893809d8457d834e6373d3854bc1782cbf",
			"members": {
				"rapidocr_onnxruntime/models/ch_PP-OCRv4_det_infer.onnx": (
					"det.onnx",
					"d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
					4745517,
				),
				"rapidocr_onnxruntime/models/ch_PP-OCRv4_rec_infer.onnx": (
					"rec.onnx",
					"48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
					10857958,
				),
			},
		},
		"dict": {"urls": DICT_V1_URLS, "sha256": DICT_V1_SHA256, "size": DICT_V1_SIZE},
	},
	{
		"id": "ppocr_v5",
		"label": "PP-OCRv5",
		"files": {
			"det.onnx": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx",
				"4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae",
				4819576,
			),
			"rec.onnx": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/onnx/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile.onnx",
				"5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5",
				16631306,
			),
		},
		"dict": {
			"urls": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/paddle/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile/ppocrv5_dict.txt",
			),
			"sha256": "d1979e9f794c464c0d2e0b70a7fe14dd978e9dc644c0e71f14158cdf8342af1b",
			"size": 74012,
		},
	},
	{
		"id": "ppocr_v6",
		"label": "PP-OCRv6",
		"files": {
			"det.onnx": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
				"090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
				9929594,
			),
			"rec.onnx": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/onnx/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
				"6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
				21234383,
			),
		},
		"dict": {
			"urls": (
				"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/paddle/PP-OCRv6/rec/PP-OCRv6_rec_small/ppocrv6_dict.txt",
			),
			"sha256": "b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d",
			"size": 74947,
		},
	},
)

PRUNE_DIR_NAMES = {"tests", "test", "f2py", "distutils", "doc", "__pycache__"}
PRUNE_FILE_SUFFIXES = (".pyi", ".pxd", ".c", ".h", ".pyx")
PRUNE_RELATIVE = (
	"numpy/_pyinstaller",
	"numpy/random/tests",
	"numpy/typing/tests",
	# onnxruntime ships training/quantisation examples and model helpers that
	# the inference runtime never imports.  They are pure Python and only make
	# the add-on larger.
	"onnxruntime/datasets",
	"onnxruntime/quantization",
	"onnxruntime/tools",
	"onnxruntime/transformers",
)


def log(message: str) -> None:
	print(message, flush=True)


def sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as handle:
		for chunk in iter(lambda: handle.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def verify_file(path: Path, expectedSha256: str | None, expectedSize: int | None) -> bool:
	if not path.is_file():
		return False
	if expectedSize is not None and path.stat().st_size != expectedSize:
		return False
	if expectedSha256 is not None and sha256_file(path) != expectedSha256:
		return False
	return True


def download(url: str, dest: Path, expectedSha256: str | None = None, expectedSize: int | None = None) -> Path:
	"""Download ``url`` into the cache, verifying the digest when known."""
	dest.parent.mkdir(parents=True, exist_ok=True)
	if verify_file(dest, expectedSha256, expectedSize):
		log(f"cached  {dest.name}")
		return dest
	if dest.exists():
		dest.unlink()
	log(f"download {url}")
	request = urllib.request.Request(url, headers={"User-Agent": "subtitleOCR-fetch/1.1"})
	temporary = dest.with_suffix(dest.suffix + ".part")
	with urllib.request.urlopen(request, timeout=300) as response, temporary.open("wb") as handle:
		shutil.copyfileobj(response, handle)
	if expectedSha256 is not None:
		actual = sha256_file(temporary)
		if actual != expectedSha256:
			temporary.unlink()
			raise RuntimeError(f"SHA-256 mismatch for {url}: {actual} != {expectedSha256}")
	if expectedSize is not None and temporary.stat().st_size != expectedSize:
		actual = temporary.stat().st_size
		temporary.unlink()
		raise RuntimeError(f"size mismatch for {url}: {actual} != {expectedSize}")
	temporary.replace(dest)
	return dest


def pypi_release_files(package: str, version: str) -> list[dict[str, Any]]:
	url = f"https://pypi.org/pypi/{package}/{version}/json"
	request = urllib.request.Request(url, headers={"User-Agent": "subtitleOCR-fetch/1.1"})
	with urllib.request.urlopen(request, timeout=60) as response:
		payload = json.load(response)
	return list(payload.get("urls", []))


def pick_wheel(files: list[dict[str, Any]], package: str, version: str) -> dict[str, Any]:
	candidates = [item for item in files if item["filename"].endswith(".whl")]
	preferred = [
		item
		for item in candidates
		if f"-{PY_TAG}-{ABI_TAG}-{PLATFORM}.whl" in item["filename"]
		or item["filename"].endswith(f"-{PY_TAG}-{ABI_TAG}-{PLATFORM}.whl")
	]
	if not preferred:
		preferred = [item for item in candidates if item["filename"].endswith("py3-none-any.whl")]
	if not preferred:
		names = "\n  ".join(item["filename"] for item in candidates)
		raise RuntimeError(f"no suitable wheel for {package} {version}; available:\n  {names}")
	if len(preferred) > 1:
		preferred.sort(key=lambda item: item["filename"])
	return preferred[0]


def pip_download(package: str, version: str) -> Path:
	"""Download a wheel with pip when the PyPI JSON API is unreachable."""
	log(f"pip download {package}=={version}")
	subprocess.run(
		[
			sys.executable,
			"-m",
			"pip",
			"download",
			f"{package}=={version}",
			"--no-deps",
			"--only-binary=:all:",
			"-d",
			str(CACHE),
			"-i",
			MIRROR,
		],
		check=True,
	)
	matches = sorted(CACHE.glob(f"{package.replace('-', '_')}-{version}-*.whl"))
	if not matches:
		matches = sorted(CACHE.glob(f"{package}-{version}-*.whl"))
	if not matches:
		raise RuntimeError(f"pip did not download a wheel for {package}=={version}")
	return matches[-1]


def ensure_wheel(package: str, version: str, expectedSha256: str | None = None) -> Path:
	"""Return the cached wheel, verifying it against the pinned digest."""
	existing = sorted(CACHE.glob(f"{package.replace('-', '_')}-{version}-*.whl"))
	if existing:
		wheel = existing[-1]
		if expectedSha256 is None or verify_file(wheel, expectedSha256, None):
			return wheel
		log(f"cached wheel {wheel.name} does not match the pinned digest; downloading again")
		wheel.unlink(missing_ok=True)
	try:
		files = pypi_release_files(package, version)
		choice = pick_wheel(files, package, version)
		return download(
			choice["url"],
			CACHE / choice["filename"],
			expectedSha256 or choice.get("digests", {}).get("sha256"),
		)
	except Exception as error:  # noqa: BLE001 - fall back to the PyPI mirror
		log(f"PyPI JSON failed for {package}=={version} ({error}); trying pip")
		wheel = pip_download(package, version)
		if expectedSha256 is not None and not verify_file(wheel, expectedSha256, None):
			wheel.unlink(missing_ok=True)
			raise RuntimeError(
				f"pip wheel for {package}=={version} does not match the pinned SHA-256",
			) from error
		return wheel


def extract_members(wheel: Path, prefixes: tuple[str, ...], dest: Path) -> list[str]:
	extracted: list[str] = []
	with zipfile.ZipFile(wheel) as archive:
		for info in archive.infolist():
			if info.is_dir() or not info.filename.startswith(prefixes):
				continue
			target = dest / info.filename
			target.parent.mkdir(parents=True, exist_ok=True)
			with archive.open(info) as source, target.open("wb") as output:
				shutil.copyfileobj(source, output)
			extracted.append(info.filename)
	return extracted


def prune_vendor() -> int:
	"""Drop test suites and type stubs to keep the add-on small."""
	removed = 0
	for path in sorted(VENDOR.rglob("*"), reverse=True):
		if path.is_dir() and path.name in PRUNE_DIR_NAMES:
			shutil.rmtree(path, ignore_errors=True)
			removed += 1
			continue
		if path.is_file() and path.suffix.lower() in PRUNE_FILE_SUFFIXES:
			path.unlink(missing_ok=True)
			removed += 1
	for relative in PRUNE_RELATIVE:
		target = VENDOR / relative
		if target.is_dir():
			shutil.rmtree(target, ignore_errors=True)
			removed += 1
	return removed


def directory_size(path: Path) -> int:
	if not path.exists():
		return 0
	return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def fetch_dict(spec: dict[str, Any], target: Path) -> None:
	if verify_file(target, spec["sha256"], spec["size"]):
		log(f"cached  {target.name}")
		return
	target.parent.mkdir(parents=True, exist_ok=True)
	for url in spec["urls"]:
		try:
			download(url, target, spec["sha256"], spec["size"])
			return
		except Exception as error:  # noqa: BLE001 - try the next mirror
			log(f"dictionary download failed from {url}: {error}")
	for fallback in DICT_V1_FALLBACKS:
		if fallback.is_file() and sha256_file(fallback) == spec["sha256"]:
			shutil.copyfile(fallback, target)
			log(f"used local dictionary fallback {fallback}")
			return
	raise RuntimeError(f"could not obtain {target.name}")


def fetch_models(records: dict[str, Any]) -> None:
	records["models"] = {}
	for pack in MODEL_PACKS:
		model_dir = MODELS / pack["id"]
		model_dir.mkdir(parents=True, exist_ok=True)
		files: dict[str, tuple[Path, str, int]] = {}
		if "wheel" in pack:
			wheel_spec = pack["wheel"]
			wheel = ensure_wheel(
				wheel_spec["name"], wheel_spec["version"], wheel_spec.get("wheel_sha256"),
			)
			log(f"extract {pack['id']} from {wheel.name}")
			with zipfile.ZipFile(wheel) as archive:
				for member, (target_name, sha, size) in wheel_spec["members"].items():
					target = model_dir / target_name
					if not verify_file(target, sha, size):
						with archive.open(member) as source, target.open("wb") as output:
							shutil.copyfileobj(source, output)
					if not verify_file(target, sha, size):
						raise RuntimeError(f"{pack['id']}/{target_name} did not match its digest")
					files[target_name] = (
						target,
						f"{wheel_spec['name']}=={wheel_spec['version']}:{member}",
						sha,
					)
		else:
			for target_name, (url, sha, size) in pack["files"].items():
				target = download(url, CACHE / f"{pack['id']}-{target_name}", sha, size)
				destination = model_dir / target_name
				if not verify_file(destination, sha, size):
					shutil.copyfile(target, destination)
				files[target_name] = (destination, url, sha)
		fetch_dict(pack["dict"], model_dir / "dict.txt")
		files["dict.txt"] = (
			model_dir / "dict.txt",
			str(pack["dict"]["urls"][0]),
			pack["dict"]["sha256"],
		)
		records["models"][pack["id"]] = {}
		for name, (path, source, sha) in files.items():
			records["models"][pack["id"]][name] = {
				"source": source,
				"sha256": sha,
				"bytes": path.stat().st_size,
			}
		log(
			f"{pack['id']}: "
			f"{sum(path.stat().st_size for path, _source, _sha in files.values()) / 1048576:.1f} MB",
		)


def verify() -> list[str]:
	problems: list[str] = []
	for package in VENDOR_PACKAGES:
		for relative in package["needed"]:
			if not (VENDOR / relative).exists():
				problems.append(f"missing vendor file: {relative}")
	for pack in MODEL_PACKS:
		model_dir = MODELS / pack["id"]
		for name in ("det.onnx", "rec.onnx", "dict.txt"):
			path = model_dir / name
			if not path.is_file():
				problems.append(f"missing model file: {pack['id']}/{name}")
			elif path.stat().st_size < 1000:
				problems.append(f"model file looks truncated: {pack['id']}/{name}")
		if "files" in pack:
			for name, (_url, sha, size) in pack["files"].items():
				path = model_dir / name
				if path.is_file() and path.stat().st_size != size:
					problems.append(f"model size mismatch: {pack['id']}/{name}")
	return problems


def main() -> int:
	parser = argparse.ArgumentParser(description="Fetch subtitleOCR vendor binaries and models")
	parser.add_argument("--force", action="store_true", help="re-extract even if the vendor directory exists")
	parser.add_argument("--check", action="store_true", help="only verify the current state")
	parser.add_argument("--no-prune", action="store_true", help="keep numpy tests and type stubs")
	args = parser.parse_args()

	if args.check:
		problems = verify()
		for problem in problems:
			print(f"ERROR: {problem}")
		print("OK" if not problems else f"{len(problems)} problem(s)")
		return 0 if not problems else 1

	if not args.force and not verify():
		print("vendor and models already complete; use --force to refresh")
		return 0

	records: dict[str, Any] = {"packages": [], "models": {}}

	for package in VENDOR_PACKAGES:
		name = package["name"]
		version = package["version"]
		wheel = ensure_wheel(name, version, package.get("wheel_sha256"))
		log(f"extract {wheel.name}")
		extract_members(wheel, tuple(package["prefixes"]), VENDOR)
		records["packages"].append(
			{
				"name": name,
				"version": version,
				"wheel": wheel.name,
				"sha256": sha256_file(wheel),
			},
		)

	fetch_models(records)
	if not args.no_prune:
		removed = prune_vendor()
		log(f"pruned {removed} test/stub entries")

	MANIFEST.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

	problems = verify()
	if problems:
		for problem in problems:
			print(f"ERROR: {problem}")
		return 1
	log(f"vendor:   {directory_size(VENDOR) / 1048576:.1f} MB")
	log(f"models:   {directory_size(MODELS) / 1048576:.1f} MB")
	log(f"manifest: {MANIFEST.relative_to(ROOT)}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
