"""把本机导入的序列帧打成人人可用的仓库素材包（`--write` 才落盘）。

为什么要有自带包：序列帧是从剪映缓存拷出来的，换台机器就没有，得先装剪映再跑
`scripts/import_anim_assets.py`。打进 `assets/anim_effects/` 之后，目标机器克隆
仓库就能出片，装剪映只是"想更新素材"时才需要。

    .venv\\Scripts\\python.exe scripts/anim/bundle_effect_assets.py --write

输出：`assets/anim_effects/<序列名>.zip`（只放帧 PNG，用 store 不再压）+ manifest.json。
同一份输入重跑必须字节一样，所以 zip 里的时间戳写死。
"""

import argparse
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import import_anim_assets as anim  # noqa: E402  包 id / 前缀只在那里维护一份

OUTPUT_DIR = REPO / "assets" / "anim_effects"
MANIFEST_VERSION = 1
#: zip 里的时间戳写死：不写死的话每次重跑字节都不一样，git 会一直有 diff。
ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)


def frame_files(folder: Path, prefix: str) -> list[Path]:
    files = sorted(folder.glob(f"{prefix}*.png"))
    if not files:
        raise FileNotFoundError(
            f"{folder} 里没有 {prefix}*.png，先跑 scripts/import_anim_assets.py")
    return files


def frame_pattern(files: list[Path], prefix: str) -> str:
    """帧名必须是前缀 + 定宽序号；有断号就当场报错，别把缺帧的包发出去。"""
    pattern = prefix + "%05d.png"
    for index, path in enumerate(files):
        if path.name != pattern % index:
            raise ValueError(f"{path} 对不上连续序号（应该是 {pattern % index}）")
    return pattern


def build_zip(files: list[Path]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.name, date_time=ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    return buffer.getvalue()


def build_packs(texture_root: Path) -> list[dict]:
    """按导入脚本里的包清单打 zip；包内只放帧文件，不带剪映原始目录结构。"""
    packs = []
    for pack_id, _sub, name, prefix in anim.PACKS:
        files = frame_files(texture_root / name, prefix)
        payload = build_zip(files)
        packs.append({"name": name, "payload": payload, "meta": {
            "zip": f"{name}.zip",
            "effect_package_id": pack_id,
            "pattern": frame_pattern(files, prefix),
            "frames": len(files),
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }})
    return packs


def write_packs(packs: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"version": MANIFEST_VERSION,
                "packs": {pack["name"]: pack["meta"] for pack in packs}}
    for pack in packs:
        (out_dir / pack["meta"]["zip"]).write_bytes(pack["payload"])
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="把剪映序列帧打成本仓库自带的素材包")
    parser.add_argument("--texture-root", default=str(anim.TEXTURE_ROOT),
                        help="本机导入目录（默认 workspace/assets/jianying_textures）")
    parser.add_argument("--out", default=str(OUTPUT_DIR),
                        help="输出目录（默认 assets/anim_effects）")
    parser.add_argument("--write", action="store_true", help="真正写文件（不加只打印）")
    args = parser.parse_args()
    out_dir = Path(args.out)
    packs = build_packs(Path(args.texture_root))
    for pack in packs:
        meta = pack["meta"]
        print(f"{pack['name']}: {meta['frames']} 帧，{meta['bytes']} 字节，"
              f"sha256={meta['sha256'][:12]}…")
    if not args.write:
        print(f"没加 --write，不落盘（目标目录 {out_dir}）")
        return 0
    write_packs(packs, out_dir)
    print(f"写出 {len(packs)} 个包 + manifest.json -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
