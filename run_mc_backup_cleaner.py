"""PyInstaller 的固定入口，也便于从编辑器中直接运行。"""

from mc_backup_cleaner.app import main


if __name__ == "__main__":
    raise SystemExit(main())

