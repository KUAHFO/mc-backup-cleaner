"""在工作区 demo-data 内生成可安全试用的假数据，不读取或清理任何真实备份。"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_ROOT = (PROJECT_ROOT / "demo-data").resolve()
DEFAULT_OUTPUT = DEMO_ROOT
SCAN_DIRECTORY_NAME = "我的整合包"
REQUIRED_SCAN_NAMES = frozenset(
    {
        "backup-2026-01-01",
        "backups",
        "备份 空目录",
        "旧版 整合包.7z",
        "整合包 稳定版.ZIP",
    }
)


def _pattern(size: int, seed: int) -> bytes:
    block = bytes((index * 37 + seed) % 256 for index in range(256))
    return (block * ((size + len(block) - 1) // len(block)))[:size]


def create_demo_data(output: Path | str | None = None) -> Path:
    """只允许在项目根下的 demo-data 内创建；目标非空时拒绝覆盖。返回扫描根。"""

    target = Path(output).resolve() if output is not None else DEMO_ROOT
    if target != DEMO_ROOT and DEMO_ROOT not in target.parents:
        raise ValueError(f"演示数据只能创建在工作区的 demo-data 目录内：{target}")
    if target.exists():
        if not target.is_dir():
            raise FileExistsError(f"目标不是目录，拒绝覆盖：{target}")
        if any(target.iterdir()):
            raise FileExistsError(f"目标目录非空，拒绝覆盖：{target}")
    else:
        target.mkdir(parents=True)

    scan_root = target / SCAN_DIRECTORY_NAME
    (scan_root / "saves" / "世界 假存档" / "backups" / "region").mkdir(parents=True)
    (scan_root / "mods").mkdir()
    (scan_root / "downloads").mkdir()
    (scan_root / "普通目录").mkdir()

    # 一个名为 backups 的文件夹：内部内容递归计入文件夹大小，内部 zip 不重复列出。
    backups = scan_root / "saves" / "世界 假存档" / "backups"
    (backups / "level.dat").write_bytes(_pattern(4096, 1))
    (backups / "region" / "r.0.0.mca").write_bytes(_pattern(48 * 1024, 2))
    (backups / "内部旧快照.zip").write_bytes(_pattern(8192, 3))

    # 另一个常见命名规则文件夹，带一个小文件。
    dated = scan_root / "backup-2026-01-01"
    dated.mkdir()
    (dated / "data.bin").write_bytes(_pattern(1536, 4))

    # 命中“备份*”的空备份目录：大小应为 0 B，仍应列为候选。
    (scan_root / "备份 空目录").mkdir()

    # 真正的 ZIP 文件（只有少量占位文本）；中文与空格路径。
    with zipfile.ZipFile(scan_root / "mods" / "整合包 稳定版.ZIP", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.txt", "这是工作区里的假整合包演示文件，不是真实备份。\n".encode("utf-8"))

    # 7z 由扩展名识别；这里只放假字节，程序不解压它。
    (scan_root / "downloads" / "旧版 整合包.7z").write_bytes(_pattern(12 * 1024, 5))

    # 以下普通文件不会成为候选，用于确认规则不做无差别匹配。
    (scan_root / "mods" / "普通模组.jar").write_bytes(_pattern(1024, 6))
    (scan_root / "普通目录" / "说明 文件.txt").write_text(
        "这是假演示数据。扩展名不是 .zip / .7z，目录名也不匹配备份规则，不应列为候选。\n",
        encoding="utf-8",
    )
    (scan_root / "options.txt").write_text("demo-only=true\n", encoding="utf-8")
    (target / "演示数据说明.txt").write_text(
        "这是由 scripts/create_demo_data.py 生成的工作区假数据，不是真实 Minecraft 备份。\n"
        "仅用于试用 MC 备份清理器。可在关闭程序后安全删除整个 demo-data 目录。",
        encoding="utf-8",
    )
    return scan_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在工作区 demo-data 内生成仅用于试用的假备份数据")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="可选：demo-data 内的自定义输出目录（目标必须不存在或为空，非空目录绝不覆盖）",
    )
    args = parser.parse_args(argv)
    try:
        scan_root = create_demo_data(args.output)
    except (OSError, ValueError) as exc:
        print(f"未生成演示数据：{exc}", file=sys.stderr)
        return 1
    print(f"已生成演示假数据：{scan_root}")
    print("请启动程序后点击“添加文件夹…”，只选择上面的演示扫描根目录。")
    print("可选用工作区规则文件：py -X utf8 -m mc_backup_cleaner --config demo-data/settings.json")
    print("没有扫描或改动任何真实备份。关闭程序后，如需清理演示数据，可删除工作区 demo-data 目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
