"""在工作区 demo-data 内生成模拟 .minecraft 的假数据，不读取或清理真实备份。"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_ROOT = (PROJECT_ROOT / "demo-data").resolve()
DEFAULT_OUTPUT = DEMO_ROOT
SCAN_DIRECTORY_NAME = ".minecraft"
CHAIN_RELATIVE = "simplebackups/新世界/2026-12-11_08-00-00"
FTB_DIRECTORY_RELATIVE = "backups/2026-12-17_19-00-00"
EXPECTED_CANDIDATE_RELATIVE_PATHS = frozenset(
    {
        "backups/2026-12-19_19-00-00.zip",
        "backups/2026-12-18_19-00-00.tar.zst",
        FTB_DIRECTORY_RELATIVE,
        "backups/saves/zips/backup_2026-12-12_10-30-00.zip",
        "simplebackups/老世界/老世界_2026-12-10_08-00-00.zip",
        CHAIN_RELATIVE,
        "bkups/Manual/Manual_假世界_2026-12-09.zip",
        "backup/假世界/2026.12.08_21-15-00.zip",
        "backup/假世界/2026.12.08_21-20-00#手动备份.tar.gz",
        "saves/假世界/世界_2026-12-07_12-00-00.zip",
        "downloads/old-backup.7z",
        "versions/1.20.1FORGE/backups/2026-12-09_18-30-00.zip",
    }
)


def _pattern(size: int, seed: int) -> bytes:
    block = bytes((index * 37 + seed) % 256 for index in range(256))
    return (block * ((size + len(block) - 1) // len(block)))[:size]


def _write(path: Path, size: int, seed: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_pattern(size, seed))
    return path


def create_demo_data(output: Path | str | None = None) -> Path:
    """只允许在项目根下的 demo-data 内创建；目标非空时拒绝覆盖。返回假的 .minecraft 根。"""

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

    mc = target / SCAN_DIRECTORY_NAME
    mc.mkdir()

    # 多数备份模组（FTB Backups 2、Advanced Backups、AromaBackup 旧式等）的 backups。
    backups = mc / "backups"
    backups.mkdir()
    first_zip = backups / "2026-12-19_19-00-00.zip"
    with zipfile.ZipFile(first_zip, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "假世界/level-name.txt",
            "工作区里的假备份演示文件，不是真实 Minecraft 存档。\n".encode("utf-8"),
        )
    _write(backups / "2026-12-18_19-00-00.tar.zst", 16 * 1024, 1)
    _write(backups / FTB_DIRECTORY_RELATIVE.removeprefix("backups/") / "level.dat", 4096, 2)
    _write(backups / "saves" / "zips" / "backup_2026-12-12_10-30-00.zip", 8 * 1024, 3)
    (backups / "backups.json").write_text('{"demo": true}\n', encoding="utf-8")

    # Simple Backups 旧版直接 zip；当前版为时间戳目录中的 full + child 链。
    simple = mc / "simplebackups"
    _write(
        simple / "老世界" / "老世界_2026-12-10_08-00-00.zip",
        9 * 1024,
        4,
    )
    chain = simple / CHAIN_RELATIVE.removeprefix("simplebackups/")
    _write(chain / "full.zip", 20 * 1024, 5)
    _write(chain / "child-0001.zip", 3 * 1024, 6)
    (chain / "metadata.json").write_text(
        '{"demo": true, "note": "假链元数据，不是真实备份"}\n', encoding="utf-8"
    )

    # Bkups：只把 Manual / Auto / Exit 当作备份区域。
    _write(mc / "bkups" / "Manual" / "Manual_假世界_2026-12-09.zip", 6 * 1024, 7)
    _write(mc / "bkups" / "trash" / "deleted-backup.zip", 2 * 1024, 8)

    # Textile Backup：单数 backup/<世界名>/，点号日期，# 后是注释。
    textile = mc / "backup" / "假世界"
    _write(textile / "2026.12.08_21-15-00.zip", 7 * 1024, 9)
    _write(textile / "2026.12.08_21-20-00#手动备份.tar.gz", 5 * 1024, 10)

    # 不在已知备份目录内，但名称含日期/时间：按名称规则成为候选。
    _write(mc / "saves" / "假世界" / "世界_2026-12-07_12-00-00.zip", 11 * 1024, 11)
    _write(mc / "downloads" / "old-backup.7z", 4 * 1024, 12)

    # 版本隔离实例的游戏目录位于 versions/<实例名>：其中的 backups 同样应被找到。
    instance = mc / "versions" / "1.20.1FORGE"
    _write(instance / "backups" / "2026-12-09_18-30-00.zip", 10 * 1024, 17)
    _write(instance / "1.20.1FORGE.jar", 2 * 1024, 18)
    _write(instance / "普通版本文件.zip", 1024, 19)

    # 以下都是工作区假文件，用于确认默认不会列入普通模组/资源包/下载压缩包。
    _write(mc / "mods" / "普通模组包.zip", 1024, 13)
    _write(mc / "mods" / "一个模组的备份功能.zip", 1024, 14)
    _write(mc / "resourcepacks" / "World_2026-12-06_12-00-00.zip", 1024, 15)
    _write(mc / "downloads" / "普通整合包.zip", 1024, 16)
    (mc / "options.txt").write_text("demo-only=true\n", encoding="utf-8")
    (mc / "普通目录").mkdir()
    (mc / "普通目录" / "说明 文件.txt").write_text(
        "这是假演示数据。普通压缩包不应成为候选。\n", encoding="utf-8"
    )
    (target / "演示数据说明.txt").write_text(
        "这是由 scripts/create_demo_data.py 生成的工作区假 .minecraft 数据，不是真实备份或游戏目录。\n"
        "仅用于试用 MC 备份清理器。可在关闭程序后安全删除整个 demo-data 目录。",
        encoding="utf-8",
    )
    return mc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在工作区 demo-data 内生成仅用于试用的假 .minecraft 数据")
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
    print("请启动程序后点击“添加文件夹…”，只选择上面的假 .minecraft 目录。")
    print("可选用工作区规则文件：py -X utf8 -m mc_backup_cleaner --config demo-data/settings.json")
    print("没有扫描或改动任何真实备份或真实 .minecraft。关闭程序后可删除工作区 demo-data 目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
