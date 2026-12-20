# MC 备份清理器

版本 `1.3.0`。一个离线可用的 Windows 桌面小工具：以**只读**方式从你明确选择的根目录（例如 `.minecraft`）中找出**有依据的候选备份**，让你核对来源整合包、完整路径、类型、大小、时间和命中依据，再自行勾选、明确确认，把所选候选**移到 Windows 回收站**。

> 所有结果仍只是“候选备份”，不是绝对安全可删的结论。默认规则不读取或解压归档内容，只根据所在位置、文件名和扩展名判断；移到回收站**不会立即释放磁盘空间**。

> 纯ai，0手工，有问题本人完全不会修，只能交给ai，谨慎使用。

## 1.3.0 界面重设计

- **更柔和、更有层次：** 低饱和蓝灰底色、白色轻圆角卡片和更克制的按钮颜色取代了大块亮黄提示与高饱和操作按钮；标题、正文、辅助说明和数字有了清楚的层级。保留原生 Tk 键盘焦点、禁用态和 Windows DPI 缩放，不引入第三方界面库。
- **首页只突出下一步：** 没添加目录时突出“添加扫描目录…”，“开始扫描”为禁用灰态；记住目录后突出“开始扫描（只读）”；只有存在完整结果并勾选后，“移到回收站…”才变成暖色可用重点。
- **扫描范围默认收成一句话：** 主界面显示根目录数量与路径摘要；“管理目录”展开后才可以查看、添加或移除目录。不会自动扫描。
- **列表只留五个重点：** 主表默认显示勾选、来源整合包、备份名称、大小、创建时间，行高更舒展、带柔和斑马纹和选中浅蓝底。完整路径、候选类型、命中依据、修改时间（参考）以及“复制完整路径”移到右侧详情面板，选中任意一项即可查看；没有候选时详情区隐藏，把空间留给空状态。
- **工具栏按需展开：** 搜索框只在已有候选时显示；类型筛选、排序下拉、批量勾选和清除勾选收进“筛选与排序 ▾”。类型筛选启用而面板收起时，按钮会显示“已启用”。搜索框有清除按钮。
- **明确的空状态：** 未添加目录、已记住但尚未扫描、扫描中、扫描取消/未完成、没有找到候选、筛选无匹配，各有对应提示；“筛选无匹配”提供一键“清除筛选”。
- **底部更安静：** 扫描/删除时进度条和取消按钮才出现；普通扫描完成后“报告”只显示一行摘要，有访问问题或刚完成回收站操作时才自动展开完整报告，可随时收起或重新展开。
- **弹窗统一：** 规则编辑窗口与回收站确认窗口使用相同柔和配色和更大留白；确认窗口仍默认聚焦“取消”、完整列出已勾选项并保持永久删除禁用。规则窗口里过期的默认排除说明已修正为“`versions` 不排除”。

## 1.2.0 新功能

- **记住扫描根目录：** 通过“添加文件夹…”添加或移除根目录时立即写入本地状态文件；下次启动自动恢复根目录列表，**不会自动开始扫描**，仍由你点击“开始扫描（只读）”。默认状态文件是 `%APPDATA%\MCBackupCleaner\app-state.json`；用 `--config` 时状态文件与规则文件放在同一目录（名为 `app-state.json`）。状态文件不可读或保存失败会明确提示，不会导致程序无法使用。详见“本地状态与根目录记忆”。
- **显示来源整合包：** 列表新增“**来源整合包**”列。完整路径位于 `...\versions\<文件夹名>\...` 下的候选显示该文件夹名；例如 `.minecraft\versions\1.20.1FORGE\backups\2026-12-19_19-31-54.zip` 显示 `1.20.1FORGE`。不在 `versions` 下的备份仅凭路径无法判断来源，显示“未归属版本”，不猜测。筛选框可输入整合包名，例如 `1.20.1FORGE`。详见“来源整合包怎么判断”。

## 候选规则（1.1.x）

- **v1.1.1 修复版本隔离目录漏检：** `versions` 不再默认排除；`.minecraft\versions\<实例名>\` 会正常下钻，内部的 `backups`、`simplebackups`、`backup`、`bkups` 等容器照常识别。例如 `.minecraft\versions\1.20.1FORGE\backups\2026-12-19_19-31-54.zip` 会按位置命中。实例里的普通 `.jar`、不含备份词或日期的普通 ZIP 仍不列为候选，实例里的 `mods` 等排除目录仍跳过。
- **不再默认把所有 ZIP、7z 列为候选。** 已知备份目录之外的压缩包，文件名必须含备份词或日期/时间命名才会列为候选；普通资源包、模组包、整合包安装包、下载压缩包默认不列出。
- `mods`、`resourcepacks`、`shaderpacks`、`datapacks`、`libraries`、`assets`、`screenshots`、`logs`、`crash-reports`、`.git`、`cache`、`.cache` 目录默认**整棵跳过**，不会把里面的普通归档当备份。
- `backups`、`backup`、`simplebackups`、`bkups`、`备份` 被当作**备份存储容器**：容器本身不再列成一项，而是列出里面具体的备份文件/整组备份。这修正了选择 `.minecraft` 时整个 `backups` 被合成一项、无法逐项选择的问题。
- 列表新增“**命中依据**”列，明确说明是按位置、备份词、日期命名还是旧的全归档开关入选。筛选也支持搜索命中依据。
- “列出所有已配置扩展名的归档”保留为**默认关闭**的可选项，需要全量看压缩包时可显式开启，界面会标记其依据。
- 默认归档扩展名在 `.zip`、`.7z` 之外，加入常见备份模组可选的 `.tar.zst`、`.tar.gz`、`.tar.bz2`、`.tar.xz`、`.sbk`、`.tar`，均显示为“候选 · 其他归档”。

## 其余功能

- 用系统文件夹选择器添加任意多个具体扫描根目录，并可移除所选根目录；首次启动列表为空，之后恢复上次的根目录，但不会自动扫描 C 盘或任何其他位置。
- 主表默认显示勾选、来源整合包、名称、大小、创建时间；“来源整合包”来自 `versions\<文件夹名>\`。选中后在详情面板查看完整路径、候选类型、命中依据、创建时间、修改时间（参考），并可按“复制完整路径”。
- 文件夹大小递归汇总普通文件；读不到部分内容时显示“至少 …（不完整）”。
- 默认按创建时间新到旧排序；可按创建时间或大小升降序排序，创建时间未知的项始终在最后。
- 搜索始终支持名称、来源整合包、路径、类型或命中依据；类型下拉与批量勾选在“筛选与排序”折叠区。筛选不会丢失已勾选状态；点击选择框或按空格勾选，显示已勾选数量和总大小。
- 扫描在后台线程运行，界面保持响应，可随时取消；不会跟随符号链接、目录联接或其他重解析点。权限不足、路径消失、跳过的链接等写入报告并继续。
- 勾选后点击“移到回收站…”，先弹出确认窗口：列出数量、合计大小、每项完整路径，默认聚焦“取消”；窗口内“永久删除”始终禁用。
- 只有当前完整扫描结果中的已勾选项可以进入计划。实际移动前复核路径、文件身份、时间、大小和文件夹内容；可在项与项之间取消。成功项才从列表移除，失败/未处理项保留并保持勾选。结果不会说成“立即释放空间”。
- 普通用户权限运行，不请求管理员提权，不联网，不需要 API key。

## 运行

**直接运行已构建的 exe：** 双击 [dist/MCBackupCleaner.exe](dist/MCBackupCleaner.exe)，或在终端执行 `.\dist\MCBackupCleaner.exe`。这是单文件、无控制台窗口的 64 位 Windows 程序，自带 Python/Tk 运行环境；可传 `--config .\my-rules.json` 指定规则文件。它在启动时把运行时解包到当前用户可写的 `TEMP` 目录；若 `TEMP`/`TMP` 指向不可写位置，PyInstaller 会提示无法创建临时目录。exe 未做代码签名，Windows SmartScreen 可能提示“未知发布者”。

**从源码运行：** 要求 Windows 10/11（64 位）、Python 3.11 或更新版本，并带有 Tk 8.6。本次验证环境为 Windows 11（10.0.26100）、Python 3.13.0、Tk 8.6。源码运行没有第三方依赖，无需 `pip install`。

```powershell
py -X utf8 -m mc_backup_cleaner
# 指定规则文件（推荐先用演示配置）
py -X utf8 -m mc_backup_cleaner --config .\my-rules.json
py -X utf8 -m mc_backup_cleaner --version
```

首次启动没有规则文件时使用内置默认规则；规则只在点击“保存并应用”时写入指定文件，未指定时写 `%APPDATA%\MCBackupCleaner\settings.json`。根目录记忆单独写入同目录的 `app-state.json`，规则文件不保存扫描根目录。使用 `--config .\my-rules.json` 时，根目录记在同目录 `app-state.json`，不会影响默认 `%APPDATA%` 下的状态。

## 用工作区假 `.minecraft` 快速试用

不需要、也不应该先拿真实 `.minecraft` 或真实备份试用。下面的脚本只会在项目根的 `demo-data/` 内生成假 `.minecraft` 树（被 Git 忽略）；目标非空时拒绝覆盖，输出路径不在 `demo-data` 内时拒绝创建。下面全部是工作区伪造目录，不使用你的真实 `.minecraft`。

```powershell
py -X utf8 scripts/create_demo_data.py
py -X utf8 -m mc_backup_cleaner --config .\demo-data\settings.json
```

点击“添加文件夹…”，选择 `demo-data\.minecraft`。应看到 **12 项候选**：

- `backups\` 容器内 4 项：`2026-12-19_19-00-00.zip`（假 ZIP）、`2026-12-18_19-00-00.tar.zst`、`2026-12-17_19-00-00\` 目录格式备份，以及 `saves\zips\backup_2026-12-12_10-30-00.zip`。
- `simplebackups\` 内 2 项：旧式直接 ZIP `老世界_2026-12-10_08-00-00.zip`，以及新版时间戳链目录 `新世界\2026-12-11_08-00-00\`（包含 `full.zip`、`child-0001.zip`、`metadata.json`，按**一整项**列出）。
- `bkups\Manual\Manual_假世界_2026-12-09.zip` 1 项。
- Textile 的 `backup\假世界\` 下 `2026.12.08_21-15-00.zip` 与 `2026.12.08_21-20-00#手动备份.tar.gz` 2 项。
- 已知目录之外按名称入选 2 项：`saves\假世界\世界_2026-12-07_12-00-00.zip`（日期命名）和 `downloads\old-backup.7z`（含 `backup`）。
- 版本隔离实例 1 项：`versions\1.20.1FORGE\backups\2026-12-09_18-30-00.zip`，其父目录 `backups` 是已知容器，按位置命中；**来源整合包列显示 `1.20.1FORGE`**，其余 11 项显示“未归属版本”。

以下假文件**不会**列为候选：`mods\普通模组包.zip`、`mods\一个模组的备份功能.zip`（`mods` 整棵跳过）、`resourcepacks\World_2026-12-06_12-00-00.zip`（资源包目录跳过）、`downloads\普通整合包.zip`、`bkups\trash\deleted-backup.zip`、`backups\backups.json`、Simple 链内的 `full.zip`/`child-0001.zip`/`metadata.json`、`versions\1.20.1FORGE\普通版本文件.zip`（无备份词/日期）和 `versions\1.20.1FORGE\1.20.1FORGE.jar`（非配置归档扩展名）。可自由勾选，再确认把假项移到 Windows 回收站试验；关闭程序后可删除整个 `demo-data\`。

## 主流备份模组默认放在哪里

2026-12 查阅各模组官方文档、README、默认配置或源码。单人游戏以 `.minecraft` 为根；**模组允许自定义路径/格式/文件名，用户配置不同就可能不在下表位置，也不保证名字符合默认规则**。

| 模组 | 默认备份位置（相对 `.minecraft`） | 默认命名 / 格式 |
|---|---|---|
| [FTB Backups 2](https://docs.feed-the-beast.com/mod-docs/1.21.1/mods/suite/Backups-2/config/)（[源码](https://github.com/FTBTeam/FTB-Backups-2/blob/main/common/src/main/java/net/creeperhost/ftbbackups/BackupHandler.java)） | `backups\`；配置 `ftbbackups2.json` 的 `backup_location` 默认 `"."`，源码解析为游戏/服务器根目录下的 `backups`；元数据 `backups.json`。 | 默认 `ZIP`：`年-月-日_时-分-秒.zip`（如 `2026-12-19_19-0-0.zip`）；可选 `.tar.zst` 或同名目录（`DIRECTORY`）。 |
| [Simple Backups](https://modrinth.com/mod/simple-backups)（[当前源码](https://github.com/ChaoticTrials/SimpleBackups/blob/26.3/src/main/java/de/melanx/simplebackups/BackupThread.java) / [1.20.x 源码](https://github.com/ChaoticTrials/SimpleBackups/blob/1.20.x/src/main/java/de/melanx/simplebackups/BackupThread.java)） | `simplebackups\`；`outputPath` 默认 `"simplebackups"`。当前分支 `createSubDirs` 默认按世界分目录；1.20.x 默认不分，且直接放 ZIP。 | 旧版：`<世界名>_YYYY-MM-DD_HH-MM-SS.zip`（世界子目录可选）。当前：`simplebackups\<世界名>\<YYYY-MM-DD_HH-MM-SS>\full.zip`、`child-0001.zip` 等、`metadata.json`；可选格式扩展名 `.zip`、`.tar.zst`、`.sbk`。 |
| [Advanced Backups](https://modrinth.com/mod/advanced-backups)（[默认配置源码](https://github.com/MommyHeather/AdvancedBackups/blob/main/core/src/main/java/computer/heather/advancedbackups/core/config/ConfigManager.java)） | 默认 `config.advancedbackups.path=./backups`；内部使用 `zips\`、`differential\`、`incremental\`、`snapshots\` 等子目录，源码按世界路径追加一层目录。 | 常规/快照 ZIP 名 `backup_YYYY-MM-DD_HH-mm-ss.zip`；差分/增量压缩形式 `backup_YYYY-MM-DD_HH-mm-ss-full.zip` / `...-partial.zip`，不压缩时可为目录。默认类型 `differential`，`purge`/`keep` 等不改变命名。 |
| [Bkups](https://modrinth.com/mod/bkups)（[官方 README](https://github.com/BlanqKy/bkups/blob/main/README.md)） | `.minecraft\bkups\` 下按 `Manual\`、`Auto\`、`Exit\` 分类；Legacy 备份在 `.minecraft\backups`。另有 `trash`、`replaced`、`extracted` 等工作目录。 | `.zip`（默认偏微分/full+partial 备份，依赖整组还原；路径可用命令改，默认 `bkups`）。 |
| [Textile Backup](https://modrinth.com/mod/textile_backup)（[默认配置](https://github.com/Szum123321/textile_backup/blob/2.x/src/main/java/net/szum123321/textile_backup/config/ConfigPOJO.java) / [目录代码](https://github.com/Szum123321/textile_backup/blob/2.x/src/main/java/net/szum123321/textile_backup/core/Utilities.java)） | `backup\<世界名>\`（单数 `backup`）；`backupDirectoryPath` 默认 `"backup/"`、`perWorldBackup` 默认 `true`。 | 默认 `dateTimeFormat="yyyy.MM.dd_HH-mm-ss"`、`ZIP`：`2026.12.19_19-00-00.zip`，可在 `#` 后附注释；可选 `.tar.gz`、`.tar.bz2`、`.tar.xz`、`.tar`。 |
| [FTB Backups（旧版）](https://github.com/FTBTeam/FTB-Backups/blob/main/src/main/java/com/feed_the_beast/mods/ftbbackups/Backups.java) | `backups\`（`GAMEDIR/backups`，单人即 `.minecraft\backups`）。 | 默认压缩：`YYYY-MM-DD-HH-MM-SS.zip`（补零、全用 `-`），压缩级别为 0 时是同名目录；旧版也写 `backups.json`。 |
| [FastBack](https://pcal43.github.io/fastback/faq.html) | **世界目录内**的 `.git`（Git 增量快照），不是独立备份归档。 | 无 ZIP 备份文件；不应当作普通压缩包删除。本工具默认整棵跳过 `.git`。 |
| [QuickBackupMulti](https://modrinth.com/mod/quickbackupmulti)（[源码](https://github.com/QuickBackupMultiMod-Dev/QuickBackupM-Reforged/blob/1.21/common/src/main/java/io/github/skydynamic/quickbackupmulti/utils/BackupManager.java)） | `QuickBackupMulti\`（`storagePath` 默认 `./QuickBackupMulti`），内部按世界、`full/`、`blogs/` 与数据库保存。 | 自有去重格式与数据库；不是独立 ZIP。`export\` 下的导出 ZIP 属于用户手动导出。本工具默认**不会**把内部去重存储当独立备份列出，请不要绕过模组手动删这些内部目录。 |

AromaBackup 等旧模组也常用 `backups\` 下的世界/日期子目录，通用 `backups` 容器规则会覆盖这类 ZIP；自定义位置或其他备份模组可能漏报。

## 默认候选规则细节

扫描根目录本身永远不列为候选。默认只读，不读取归档内容。匹配不区分大小写。

### 1. 已知备份存储容器（按位置，优先于文件名）

目录名精确等于 `backup`、`backups`、`simplebackups`、`bkups`、`备份` 时视为容器，**容器自身不作为候选**，继续检查内部：

- **通用 `backups` / `backup` / `备份`：** 任意深度的已配置归档文件均按位置列为候选（所以 `backups\2026-...zip`、`backup\<世界>\日期.zip`、`backups\...\zips\backup_...zip` 都能列出）；内部名称为日期/时间格式的目录（如 `2026-12-17_19-00-00`）按**整个目录格式备份**列为一项。
- **`simplebackups`：** 旧式归档按位置列出；名为 `YYYY-MM-DD_HH-MM-SS` 的时间戳目录视为新版备份链，**整个目录作为一项**，不拆出 `full.zip`/`child-*.zip`/`metadata.json`。
- **`bkups`：** 只进入 `Manual`、`Auto`、`Exit` 三个分类目录；其中的已配置归档按位置列出，时间戳目录可作目录格式备份。`trash`、`replaced`、`extracted` 等其他目录整棵忽略。

### 2. 容器外的归档：备份词或日期命名（按名称）

已配置归档扩展名的普通文件，只有在文件名命中 `archive_name_patterns`（默认 `*backup*`、`*back-up*`、`*备份*`、`*備份*`）或包含形如 `2025-05-06`、`World_2025-05-06_17-01-02`、`2025.05.06_17.01.02` 的日期/时间命名时才列为候选。普通 `resource-pack.zip`、`ordinary.7z` 即使扩展名受支持也**不会**列入。

### 3. 排除目录（整棵跳过）

默认排除目录名（精确、不区分大小写）：`mods`、`resourcepacks`、`shaderpacks`、`datapacks`、`libraries`、`assets`、`screenshots`、`logs`、`crash-reports`、`.git`、`cache`、`.cache`。扫描器不会进入这些目录，所以不会把模组包、资源包、库文件或 Git 对象当候选。**已知备份容器内部**不套用这层排除。**`versions` 不排除**：Forge/NeoForge 等版本隔离实例的整个游戏目录可以位于 `.minecraft\versions\<实例名>\`，其中的备份容器会像普通 `.minecraft` 下一样被识别。若你确实想排除它，可在 v3 规则文件中显式写回 `versions`。

### 4. 普通备份名称文件夹（整个文件夹一项）

不在容器里的目录，若文件夹名匹配 `folder_patterns`（如 `backup-2026-01-01`、`backup_*`、`*-backups`、`mc-backup`、`备份 2026` 等）则整个文件夹作为候选，内部 ZIP 计入大小但不重复列出。根目录本身即使叫这些名字也不列为候选。

### 5. 可选的旧全归档行为

在“识别规则设置… → 归档与识别方式”勾选“列出所有已配置扩展名的归档”，或规则文件设 `"include_all_archives": true`，就会把扫描范围内的所有已配置归档（包括被排除目录里的）逐一列出，命中依据会标明“已开启…”。**默认关闭**；开启后容易像 1.0.0 一样把普通压缩包都扫出来，仅适合你明确想全量盘点时。

### 重要限制

- 规则是启发式：能减少普通模组/资源包误报，但不能证明某个候选一定来自备份模组，更不能证明可安全删除；改过文件夹名/归档名的备份可能漏报。
- 不会解压、校验归档完整性或判断是否含 Minecraft 世界。只要名称、位置命中，损坏的 ZIP、仅改扩展名的文件、普通下载包仍可能成为候选。
- 差分/增量备份可能有依赖：Advanced Backups 的 `differential`/`incremental` 以及 Bkups 的默认差分集合中，一个 `partial` 可能依赖同组 `full` 或其他分片。本工具会把这类文件的依据标成“可能依赖同组其他文件”，但仍按单个文件列出，不会自动判断哪组必须一起保留。不确定时请先在对应模组内确认或整组处理；只移入回收站仍可从回收站还原。Simple Backups 当前时间戳链已单独按整组列出。
- 自定义容器名、排除目录、备份词、扩展名、是否列全部归档，都可以在规则窗口或规则文件修改。

## 来源整合包怎么判断

- 只看候选的**完整路径**：找到路径中的 `versions` 目录（不区分大小写），把它的下一层文件夹名作为来源整合包。例如 `...\versions\1.20.1FORGE\backups\2026-12-19_19-31-54.zip` 的来源整合包是 `1.20.1FORGE`。这是只读路径判断，不打开实例目录里的 `versions\<名称>.json` 或任何游戏文件。
- 即使你只把 `...\versions\1.20.1FORGE` 或它的 `backups` 子目录加成扫描根目录，完整路径仍包含 `versions\1.20.1FORGE`，所以仍能显示正确名称。
- 位于 `.minecraft\backups`、`.minecraft\simplebackups`、`.minecraft\backup` 等**不在 `versions` 下**的候选没有可靠的路径归属线索，来源列显示“未归属版本”。这不表示它一定不属于某个整合包，只表示仅凭路径无法确定，程序不猜测；如需按整合包区分，可添加具体的版本实例目录作为根目录并在核对时结合完整路径。
- 该列只用于展示和筛选（筛选框输入 `1.20.1FORGE` 或“未归属”即可过滤），不参与候选资格；不是 `versions` 下的候选不会因此被排除，也不会改变删除计划或确认窗口。来源名称来自文件夹名本身，重命名 `versions` 下的实例目录会改变显示名称。

## 本地状态与根目录记忆

- 添加或移除扫描根目录时，程序立即把当前根目录列表写入 `app-state.json`；每个根目录仍是添加时校验过的规范化路径。**不保存勾选状态、扫描结果、删除记录或备份内容。**
- 默认位置：`%APPDATA%\MCBackupCleaner\app-state.json`（与默认规则 `settings.json` 同目录）。如果启动时传了 `--config .\某目录\my-rules.json`，状态文件就在 `.\某目录\app-state.json`，不会写入默认 `%APPDATA%`，也不会写入规则文件。仓库的 `.gitignore` 排除了 `app-state.json`，其中可能有本机路径，不应入库。
- 文件格式仅有两项，例如：`{"version": 1, "scan_roots": ["C:\\...\\.minecraft"]}`。本版本没有提供自动扫描；恢复根目录后仍需点击“开始扫描（只读）”。
- 启动恢复时会重新校验每个记忆路径：不存在、变成链接/不合法、受保护或互相重叠的项会被忽略并在状态栏提示，其余仍恢复；不会因一条失效记录丢掉全部根目录。状态文件损坏/版本不支持时状态栏明确说明，本次从空列表开始，之后添加/移除根目录会重写该文件。
- 添加/移除后若因磁盘或权限无法写入状态文件，状态栏提示“根目录记忆保存失败”，但本次会话仍可正常使用。要“忘记”全部根目录，可在界面移除后关闭程序（也可关闭程序后手动删除 `app-state.json`）。

## 使用步骤

1. 点击“添加扫描目录…”，选择具体根目录。针对 Minecraft，选择**你自己的 `.minecraft`**（或更具体的 `backups`、版本实例目录）。已有目录时，“添加目录…”可继续添加，“管理目录”展开列表后可移除。改变根目录会清空旧结果和勾选，需要重新扫描；根目录列表会自动记住，下次打开无需重输。
2. 点击“开始扫描（只读）”。扫描进度和取消按钮只在扫描/操作进行时出现；取消前找到的候选保留并标为不完整结果，不完整结果不能用于移动。
3. 主表先看**来源整合包、名称、大小、创建时间**；点选任意一行，在右侧详情核对**完整路径、命中依据、候选类型、大小和修改时间（参考）**，需要时可“复制完整路径”。可点击表头“创建时间”“大小”或用“筛选与排序”下的排序下拉切换；搜索支持名称、整合包、路径、类型、命中依据（例如输入 `1.20.1FORGE` 或“位于备份目录”）。类型筛选、批量勾选也在“筛选与排序”折叠区。默认排除的普通归档不会出现；若想全量查看，可到规则设置开启旧全归档开关后重新扫描。
4. 点击行首选择框或按空格勾选；变蓝的 `☑` 表示已勾选，底部高亮显示已勾选数量与总大小，并提示确认前仍会复核。右侧详情随选中/方向键变化；详情过高时可滚动查看。若报告提示大小不完整、含链接等，先重新核对。
5. 点击“移到回收站…”。确认窗口列出**所有已勾选项**（含被筛选隐藏的已勾选项）、数量、合计大小。取消或关闭确认窗口不会移动任何东西；只有点击确认按钮才开始。
6. 后台逐项复核并移动。成功/失败/未处理写入“报告详情”，完成后报告自动展开；取消只在当前项由 Windows 完成后生效。失败或未处理项仍在列表中。普通无问题的扫描不会自动展开报告，底部保留“报告 · 未见访问问题 ▾”可随时点开查看。
7. 如需释放空间，请自行打开 Windows 回收站核对；确认无需还原后由你决定是否清空回收站。本程序不清空回收站，也不执行永久删除。

## 大小、创建时间与修改时间的口径

- **文件夹创建时间**：取该文件夹目录项自身的 Windows 创建时间（`st_birthtime`，旧 Python 回退 Windows 创建时间语义），按本机当前时区显示到秒。不是内部某个文件的时间，也不取“最新内容”时间；大小汇总不改这个口径。
- **修改时间（参考）**：目录项自身的 `st_mtime`。文件夹通常只反映直接子项增删改名，内部深层改动不一定更新它；归档显示文件自身修改时间。它不用于默认排序。
- **未知**：系统未提供、读取失败或值无效时显示“未知”，不编造，也不拿其他时间冒充。未知创建时间在升序/降序中都排最后。
- **文件夹大小**：递归累加普通文件字节数，不跟随链接或重解析点，不把目标计入。部分内容读不到/消失时保留已确认部分并标“不完整”，显示“至少 …”，合计显示“≥ …”并注明几项不完整。它不是磁盘实际分配空间。
- **归档大小**：文件自身大小，按 1024 进制显示 KB/MB/GB…；不是解压后大小。

## 移到回收站的安全边界

全部满足才显示确认并尝试移动：

- 当前结果来自**完整且未取消**的扫描；勾选项精确存在于当前扫描结果，且是扫描根目录内部的后代，不是根目录本身。
- 所在卷是本机固定磁盘；不处理网络盘、U 盘。
- 不属于受保护宽泛/系统位置：盘符根目录、UNC 共享根、Windows 整棵子树、Program Files/Program Files (x86) 子树、用户主目录本身及上级/直接用户配置目录、回收站、`System Volume Information`、`Windows.old` 等。用户主目录下具体 `.minecraft` 路径可以正常操作。
- 候选大小完整、不含链接/重解析点，并具文件身份。用户必须点击确认；Esc/关闭等于取消。不存在跳过确认的入口。

每次实际移动前再次只读复核路径、身份、类型、时间和内容：路径消失、无权限、路径链出现链接、类型或文件身份改变、创建/修改时间改变、归档大小改变、文件夹重新汇总大小改变、出现新链接/新文件/不可读/不支持条目，都会阻止该项并继续其他项。取消发生在复核期间，该项不会开始移动。

回收站后端：

- 用 Windows Shell `IFileOperation`，设置 `FOFX_RECYCLEONDELETE`、`FOF_ALLOWUNDO`、静默/无错误 UI 标志；进度回调 `PreDeleteItem` 检查 `TSF_DELETE_RECYCLE_IF_POSSIBLE (0x80)`，缺失则中止，**没有永久删除后备路径**。
- 成功判定要求 Shell 操作成功、未中止、收到可回收标志且原路径消失。回收站设置/空间/占用/系统策略导致未完成时报告失败，不说成功。
- 取消只在项与项之间生效；已交给 Windows 的当前项会完成，其余不开始。移动中关闭主窗口只请求取消并等待，不强行终止进程。
- 只有确认成功的项才从列表和勾选移除，失败/未处理保留。报告写明完整路径、结果和原因；若 Windows 返回回收站位置也会显示。
- 确认窗口中“永久删除（本版禁用…）”始终禁用且未勾选；本版没有永久删除功能。**移到回收站不会立即释放空间**，清空回收站后空间才可能释放。

## 规则文件

规则为 UTF-8 JSON，当前版本 3；旧的 v1/v2 文件可读取，缺少的新字段使用默认值。升级旧 v2 配置时会自动移除 v1.1.0 误写入默认排除列表的 `versions`；v3 配置显式写回 `versions` 则会保留。只保存规则，不保存扫描根目录。示例（扩展名等列表可自行精简）：

```json
{
  "version": 3,
  "folder_patterns": ["backup-*", "backup_*", "*-backups", "备份 *"],
  "archive_extensions": [".zip", ".7z", ".tar.zst", ".tar.gz", ".tar.bz2", ".tar.xz", ".sbk", ".tar"],
  "archive_name_patterns": ["*backup*", "*back-up*", "*备份*", "*備份*"],
  "backup_container_names": ["backup", "backups", "simplebackups", "bkups", "备份"],
  "excluded_directory_names": ["mods", "resourcepacks", "shaderpacks", "datapacks", "libraries", "assets", "screenshots", "logs", "crash-reports", ".git", "cache", ".cache"],
  "include_all_archives": false
}
```

界面编辑保存时会完整重写规则文件；`--config` 指向的规则文件用于演示/测试。文件损坏或非法值时状态栏提示并临时用默认规则，不悄悄覆盖原文件。保存并应用规则后会清空旧结果与勾选，需要重新扫描。

## 打包 exe

仅打包时需要 PyInstaller；成品运行不需要联网或安装 Python。本次使用并验证 PyInstaller `6.22.3`（见 [requirements-build.txt](requirements-build.txt)）。在工作区根目录的 PowerShell 中：

```powershell
# 1. 只把打包工具装进工作区 .tools\packages，不改系统 Python。
py -m pip install --upgrade --target .tools\packages -r requirements-build.txt

# 2. 让基础 Python 从工作区包目录加载 PyInstaller，再用提交的 spec 构建。
$env:PYTHONPATH = (Resolve-Path .tools\packages).Path
py -X utf8 -m PyInstaller --noconfirm --clean mc-backup-cleaner.spec
```

也可用脚本执行第 2 步（脚本自行设置 `PYTHONPATH`，不修改系统环境变量）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_exe.ps1
```

- 仅第 1 步需联网下载 PyInstaller；`.tools/`、`build/`、`dist/` 都被 Git 忽略。脚本与中文源码兼容 Windows PowerShell 5.1（脚本自身用 ASCII 消息）。
- 本次环境里 `venv` 的 Tk 运行时找不到 Tcl 库，PyInstaller 会警告 `tkinter installation is broken`；所以验证过的是 **`--target .tools\packages` + 可正常启动 Tk 的基础 Python**。若你的 venv 中 `python -c "import tkinter; tkinter.Tk()"` 正常，可自行改用 venv 安装同一依赖并运行同一 spec（该路径未在本环境验证）。
- [mc-backup-cleaner.spec](mc-backup-cleaner.spec) 通过 [run_mc_backup_cleaner.py](run_mc_backup_cleaner.py) 构建单文件无控制台 `MCBackupCleaner.exe`，嵌入 [assets/app.ico](assets/app.ico) 与 [packaging/version_info.txt](packaging/version_info.txt) 的版本资源（1.3.0）。未做安装器、自动更新或代码签名。
- 本次构建产物为 `dist\MCBackupCleaner.exe`（11,650,033 字节，未签名）。构建后普通用户启动核验：`--version` 退出码 0；主窗口标题为“MC 备份清理器 v1.3.0”、进程响应并正常关闭；在当前进程移除 Python `PATH` 后启动成功，退出后临时解包目录为空；未添加根目录的纯启动不创建状态文件。测试时把 `TEMP`/`TMP` 指向工作区 `.test-tmp\runtime-temp`，因为自动化环境的继承临时目录不允许 PyInstaller 建解包子目录。未在另一台无 Python 的干净机器验证；未在 exe 内自动点选界面或对真实目录执行删除。新界面在 1240×840 及最小 1200×720 下用假 `.minecraft` 做截图目视检查，并覆盖初始、展开目录、展开筛选、筛选无结果、选中详情、报告、规则窗口与删除确认状态。

## 测试

自动化测试只使用工作区 `.test-tmp` 或 `demo-data` 下运行时生成的假数据（假 `.minecraft`、小字节占位文件、名称匹配的目录和目录联接），临时目录由测试清理。用户授权的只读样例核验在下方单独记录。

```powershell
py -X utf8 -m unittest discover -s tests -v
```

默认套件共 108 项：107 项纯逻辑、故障注入、真实 Tk 控件、界面主题对比度、假数据生成和打包元数据测试通过；1 项原生回收站集成测试默认跳过。覆盖：

- 规则对象：容器与普通备份文件夹的区别、排除目录、备份词/日期命名、复合扩展名优先、可选全归档开关、v1 配置兼容、v2 配置的 `versions` 排除自动迁移、v3 显式排除保留、v3 文件往返与非法配置拒绝、规则编辑字段解析；
- 扫描：只认已知备份位置/备份词/日期命名、普通模组/资源包/下载 ZIP 被排除且不进入排除目录、`include_all_archives` 明确开启后才恢复全量、`versions\<实例名>\backups` 的版本隔离布局（含 7 MiB 假样例的完整大小与位置依据、来源整合包等于 `1.20.1FORGE`）、直接选择实例目录/其 backups 目录仍识别来源、无 versions 路径不猜测、各主流模组默认布局（FTB Backups 2、Simple 新旧、Advanced、Bkups、Textile）逐项列出、Simple 链目录整组不拆、Bkups 回收区不列、目录格式备份、自定义容器/排除/名称规则、未知时间、递归大小、中文和空格路径、目录联接不跟随、权限/消失路径报告、扫描取消与线程响应；
- 列表与根目录记忆：来源整合包列和“未归属版本”回退、按整合包/命中依据筛选、默认创建时间新到旧、大小/创建时间排序、文本/类型筛选、保留勾选、勾选合计与不完整标记、真实点击和空格、规则窗口新字段保存；根目录立即写入 `app-state.json`、重启恢复但不自动扫描、恢复后可直接扫描、移除根目录后记忆清空、损坏状态/失效根目录提示并跳过、状态保存失败本次会话仍可用；
- 界面重设计：初始页只显示空状态与添加目录主按钮；扫描范围折叠/展开与按钮文字/样式切换；主表可见列仅为来源整合包、名称、大小、创建时间；选中后详情显示路径/依据/类型/修改时间并可复制路径；排序后保持同一查看项、筛选隐藏时清空详情且保留勾选；扫描中/零候选/取消/筛选无匹配空状态及清除筛选；高级筛选默认收起、启用类型筛选后标签提示；进度与取消只在忙时出现；勾选后合计高亮且删除按钮可用；报告默认收起、问题/删除后自动展开并可手动开关；规则窗口修正 `versions` 提示；确认窗口防误操作；柔和配色正文/按钮对比度达到 WCAG AA。
- 删除：白名单只取当前完整扫描的勾选项；拒绝未扫描路径、失败/取消结果、根本身/根外/受保护/被篡改/不完整/含链接项；模拟后端只移动勾选项、失败继续、取消前不调用、取消只完成当前项；扫描后归档增长/替换、文件夹新增文件/新联接/消失都在调用后端前拒绝；确认窗口取消不删除、确认后移出列表并报告、后台响应、关闭请求取消；
- 打包/演示：版本元数据 1.3.0、spec 单文件/窗口/图标/版本资源、构建脚本与依赖、demo 假 `.minecraft` 的 12 项预期候选（含版本隔离备份及其来源整合包 `1.20.1FORGE`）与普通归档排除。

此外，在获得用户明确授权后，仅出于检索验证目的对真实 `.minecraft` 中位于 `versions\<实例名>\backups\2026-12-19_19-31-54.zip` 的样例做过只读扫描：v1.1.0 默认规则 0 项候选（`versions` 被整棵跳过）；v1.1.1 默认规则结果为 1 项候选、正是该样例、0 个问题，类型 ZIP、大小 7,120,672 字节且完整，命中依据为 `位于备份目录 'backups' 内（按位置）`；v1.2.0 同一只读扫描中该候选的**来源整合包识别为 `1.20.1FORGE`**。没有移动、删除或改写该样例及任何真实备份，真实用户路径不写入仓库。

### 可选：原生回收站集成测试

[tests/test_recycle_integration.py](tests/test_recycle_integration.py) 默认跳过。需在**普通、可访问当前用户回收站的交互式会话**运行，不能在禁止写回收站的低完整性沙箱中运行：

```powershell
$env:MC_BACKUP_CLEANER_RECYCLE_INTEGRATION = "1"
py -X utf8 -m unittest tests.test_recycle_integration -v
Remove-Item Env:MC_BACKUP_CLEANER_RECYCLE_INTEGRATION
```

该测试只操作工作区新建的唯一假目录（假 ZIP、假备份文件夹、未勾选假 7z），通过原生后端移入 Windows 回收站，核对原路径消失、未勾选保留，在当前用户自己的回收站按测试唯一路径定位、验证内容后还原，并清理对应元数据。**v1.0.0 里程碑时在 Windows 11 普通用户会话实际运行 1 项通过，并核对无残留；之后的 v1.1.x、v1.2.0、v1.3.0 只改候选识别、配置迁移、界面/主题、本地根目录记忆和文档，回收站/删除模块未改，本阶段没有再次运行原生回收站实测。** 未验证回收站禁用、配额不足/文件过大、文件被占用、网络/可移动磁盘、其他 Windows 版本/地区。

## 常见问题

- **为什么普通 ZIP 不再出现？** 默认只认已知备份容器、文件名含备份词或日期/时间、或匹配备份名称的文件夹。要全量查看归档，到规则设置勾选旧的全归档开关，并在报告/依据列确认每项是按“已开启列出所有归档文件”入选。
- **备份位置不在默认列表怎么办？** 若该目录是存放多个备份的容器，在规则设置把它的目录名加入“已知备份存储目录名”，程序会扫描内部；若只是想把某个普通文件夹整体作为一项，才把名称/通配符加入文件夹规则。自定义路径/名称不在默认表内会漏报，不要为查看普通压缩包而长期开启全归档。
- **移到回收站后空间马上释放吗？** 不会，通常清空回收站后才释放，本工具不清空。
- **失败或取消后项目还在吗？** 取消时已交给 Windows 的当前项完成；其余不开始。失败/未处理仍列出并保持勾选，实际以回收站和报告为准。
- **会写日志或联网吗？** 不联网、不需要 API key。规则只在点击保存时写规则文件；添加/移除根目录时自动写本地 `app-state.json`；普通扫描不写文件；移到回收站只调用系统 API。`app-state.json` 只保存根目录，便于下次恢复。
- **主表为什么看不到完整路径、命中依据和修改时间了？** v1.3.0 起主表聚焦来源整合包、名称、大小和创建时间；点选任意候选后，在右侧详情面板查看完整路径、命中依据、候选类型、修改时间和“复制完整路径”。需要更多高度时可滚动详情；筛选/排序面板和报告可按需展开。

## 许可证

本项目原创源码与文档采用 [MIT License](LICENSE)，版权归 KUAHFO 所有（2026）。你可以使用、复制、修改、合并、发布、分发、再许可和销售本软件的副本，但分发副本或重要部分时应保留版权声明和许可声明。软件按“原样”提供，不附带任何明示或暗示的担保，详见许可证全文。

Release 中的打包 exe 还包含 Python、Tcl/Tk、PyInstaller 等第三方组件，这些组件遵循各自许可证；本项目的 MIT 许可不改变第三方组件的许可条款。

## 项目结构

- [mc_backup_cleaner/rules.py](mc_backup_cleaner/rules.py)：默认严格规则、v3 规则文件读写、旧版本迁移兼容。
- [mc_backup_cleaner/state.py](mc_backup_cleaner/state.py)：只保存扫描根目录的本地状态文件，原子读写与校验。
- [mc_backup_cleaner/ui_theme.py](mc_backup_cleaner/ui_theme.py)：柔和色板、字体/控件样式、WCAG 对比度辅助和纯 Tk 的轻圆角卡片表面。
- [mc_backup_cleaner/scanner.py](mc_backup_cleaner/scanner.py)：只读扫描上下文、容器/日期/备份词判定、来源整合包路径识别、大小汇总、取消和问题报告。
- [mc_backup_cleaner/safety.py](mc_backup_cleaner/safety.py)：受保护路径、无链接路径链与扫描根校验。
- [mc_backup_cleaner/view.py](mc_backup_cleaner/view.py)：排序、筛选（含来源整合包、命中依据）、勾选和显示格式化。
- [mc_backup_cleaner/deletion.py](mc_backup_cleaner/deletion.py)：白名单计划、移动前复核、批处理和取消。
- [mc_backup_cleaner/recycle_bin.py](mc_backup_cleaner/recycle_bin.py)：仅回收站的 Windows `IFileOperation` 后端。
- [mc_backup_cleaner/app.py](mc_backup_cleaner/app.py)：Tkinter 界面、紧凑主表与可滚动详情面板、按需展开的筛选/报告、根目录记忆的加载/保存、分页规则窗口、确认窗口和后台队列。
- [scripts/create_demo_data.py](scripts/create_demo_data.py)、[scripts/build_exe.ps1](scripts/build_exe.ps1)、[mc-backup-cleaner.spec](mc-backup-cleaner.spec)：工作区假 `.minecraft` 生成器、打包脚本与配置。
- [tests/](tests/)：自动化测试，临时文件在 `.test-tmp/`。
