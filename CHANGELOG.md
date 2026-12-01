# Changelog

本文件记录 dsh-mech-workbench 的版本变更。格式遵循 Keep a Changelog，
版本号遵循语义化版本（SemVer）。

## [0.4.0] - 2026-12-01

读图链路从「一段转写文本」升级为「图 + 位置证据 + 检查项」。起因是一次真实失效：
翻拍的平面应力题图，弱视觉模型把斜面上的 50 同时归给 `sigma_y` 与 `tau_xy`，还给出
`confidence: 1.0`、`low_confidence: []`，工具原样拼进 summary，没有任何报警。

### 新增

- **`mech_read_problem` 的 `must_confirm`**：summary 首行固定为「必须核对（N 项）」，
  按 high → warn → info 排序并置顶；`must_confirm` 非空时工具描述明确要求不得直接引用
  `quantities`。
- **弱模型审计模式 `task=audit`**（`second_reader: "audit"`，新默认）：只出 `flags`
  （重复值、只有符号、缺箭头、角度歧义），**不出 `given`**；审计失败降级为空 `flags`，
  不阻断主流程。
- **`scripts/audit.py`**：确定性规则审计，纯 Python、无模型。重复值归属、空置信、
  缺证据、缺单位、角度未定、OCR 数字双向差集；所有规则带 `severity`，只提示不阻断。
- **`scripts/reproject.py`**：把 bbox 画回主图生成「证据图」（`annotation_path`），
  绿=高置信、黄=角度/低置信、橙=无箭头、红=规则报可疑；多张图内联进同一次结果。
- **`scripts/ocr_whitelist.py`**（可选）：tesseract / pytesseract 的 word 级数字白名单，
  缺失时 `skipped: true` 并说明。
- **`task=ocr_local`**：给弱模型的最小任务（只读一块区域的文字），用于低置信区域二次确认。
- **`preprocess.py` 返回 `transform`**：源图/主图尺寸、缩放、累计旋转、是否透视校正，
  说明 bbox 以返回给主模型的 `main` 图为坐标系。
- 新增参数：`audit_provider`、`ocr`（`auto`/`on`/`off`）、`annotation`、`questions`；
  `second_reader` 支持 `off`/`audit`/`transcribe`（`true`→`transcribe`、`false`→`off` 兼容旧写法）。
- 自测：`test/verify_v04.py`、`test/verify_vision_degrade.py`、`test/verify_index_v04.mjs`，
  已并入 `test/run_all.py`。

### 变更

- `mech_read_problem` 返回结构升级到 v2（`schema_version: 2`）：`audit`、`ocr`、`rules`、
  `must_confirm`、`annotation_path`、`transform`、`extraImages`；旧字段全部保留。
- `second_reader` 默认由 `true` 改为 `"audit"`：弱模型从「第二答题者」变成「举手的审计员」。
- 重复值规则排除同词根符号（`R_A`/`R_B`、`sigma_x`/`sigma_y`）—— 同一物理量的不同分量
  同值不是归属错误，否则干净题图会被误报为 high。

### 回滚

把调用改成 `second_reader: "transcribe"` + `annotation: false` 即回到 0.3.x 的读图行为。

## [0.3.0] - 2026-10-25

### 新增

- **图例排版可配置**（`viz_figure` / `mech_diagram` 都走同一套 `figure.py`）：
  面板支持 `legend_ncol`（列数）、`legend_size`（字号）、`legend_loc`、`legend_framealpha`，
  也支持对象写法 `legend: {"ncol": 2, "size": 9, "loc": "upper left"}`。
  原来字号写死 8、列数写死 1，六个系列就排成竖着一长条盖住曲线，
  而且这些字段传进来会被**静默忽略**（不报错、也不生效）。
- **`inset` 局部放大窗系列**：`{"kind": "inset", "box": [x0,x1,y0,y1], "at": [l,b,w,h], "series": [...]}`。
  父图用虚线框标出放大的区域，另开一小块坐标系画同源系列；
  原来只能靠 `grid 1x2` 拼两个不同 `xlim` 的子图，代价是整个版式被占掉一半。
- **Pillow 后端有图例了**：原来一条都不画，多系列图只能靠猜颜色，`unsupported` 里也不提。
  现在按 `legend_ncol` 排两列，位置由 `legend_loc` 决定（九宫格映射）。
- **数学排版（mathtext）写进工具说明**：所有文字（标题、轴名、图例、文字标注、表格）
  都支持 `$...$` 公式，例如 `$\frac{\sin x}{x}$`、`$\sigma_1$`、`$\sum_{n=1}^{\infty}a_nx^n$`；
  中文写在公式外面。引擎一直支持，但工具描述里一个字都没提，模型自然想不到用。
- **`math_fontset`**：`dejavusans`（默认）/ `dejavuserif` / `cm` / `stix` / `stixsans`，
  `cm` 与 `stix` 是论文里常见的衬线数学字形。
- **`font_family` / `font_fallback`**：可覆盖默认字体链；默认链末尾固定带 `DejaVu Sans` 兜底。
- **`latex`（真 LaTeX）**：`true` 需要本机装好 `latex` + `dvipng`，缺就明确报错而不是静默降级；
  `"auto"` 装了就用、没装则回退 mathtext 并在 warnings 里说明；
  `usetex` 排不了中文，所以 spec 里出现中文会被拒绝并提示改用 mathtext。

### 修复

- **缺字形（豆腐块）的真正根因**：原来只设 `rcParams["font.sans-serif"]`，而 `font.family`
  仍是 `["sans-serif"]`；matplotlib ≥3.6 的逐字形回退要求 `font.family` 给出一串具体字族，
  因此 `⇒`(U+21D2)、`σ₁`(U+2081) 这类字符在中文标题里会画成空心方框。
  现在 `font.family` 直接设成具体字体链，缺字逐字形回退到 `DejaVu Sans`，不必再改字。
- **缺字形不再静默**：字体里没有的字会被画成空心方框，而返回值的 `warnings` 原来是空的
  ——matplotlib 只把这件事写进 stderr。现在两个后端都会在 `warnings` 里报
  「字体缺字形：₁U+2081 …」，并提示改用 ASCII 或 mathtext。
- **去掉没有粗体的字族**（如 SimHei 与 Microsoft YaHei 同时命中时）：`fontweight="bold"`
  会触发 `findfont: Failed to find font weight bold` 并把字重悄悄退回常规体；现在只保留
  链里能顶上的字族，同时保留「链里只有它一个中文字族」时不动它的保护。
- **`style` 接受对象写法**：`{"style": {"linestyle": "--", "color": "#c62828"}}` 原来直接崩
  `ValueError: Unrecognized linestyle: {...}`；字符串写法行为不变。
- **`note` 上限两后端统一为 4 条**：原来 matplotlib 4、Pillow 3，同一份 spec 换后端会少一条说明；
  超出的部分现在会在 `warnings` 里如实说明。
- **脚注不再压刻度标签**：`note` 占的高度会从绘图区里让出来（约束布局的 `rect`），
  原来它钉在 `y=0.012`，最后一两行会和 x 轴刻度标签叠在一起。
- **矢量输出不再白写**：`out` 写成 `.svg` / `.pdf` 时文件已经生成，却因为用 PIL 回读尺寸
  抛 `UnidentifiedImageError` 判整次调用失败；现在只对位图回读像素尺寸。
- **Pillow 后端写矢量格式给出人话错误**：原来抛 `ValueError: unknown file extension: .svg`，
  现在是「Pillow 后端只能输出位图…矢量输出需要 matplotlib」。
- **Pillow 后端**：数学排版相关设置被忽略时如实说明，不再无声无息。
- **相对路径按会话工作目录解析**：Desktop 里进程的 cwd 是空的 launch-root，不是会话
  工作目录，原来相对的 `out` / `image` 会写到应用数据目录、事后找不到。现在优先取宿主的
  `workingDirectory` 服务，读不到才退回进程 cwd；`mech_read_problem`、
  `mech_verify_reading`、`mech_diagram`、`mech_card` 的相对路径都基于它解析，
  显式 `workspace` 参数仍然最优先。

## [0.2.1] - 2026-10-23

### 修复

- **Python 解释器改为从进程位置推断**，不再写死某台机器上的安装路径。
  桌面版的 `<安装目录>/DSH Desktop.exe` 与 `<安装目录>/resources/` 结构固定，
  因此换盘符、换安装目录、或他人安装到默认位置都能自动找到随 DSH 附带的解释器；
  找不到时仍按环境变量、系统 `py` / `python3` / `python` 依次降级。
- 这一项决定插件能否在别人机器上直接跑起来，是上架插件市场前的必要修复。

### 新增

- `assets/icon.png`（512×512）与 `assets/icon-180.png`（180×180）：
  由 `icon.svg` 还原的位图图标，供插件市场卡片使用（市场只接受位图）。

## [0.2.0] - 2026-10-21

### 初始开源版本

- 9 个工具：
  - `mech_read_problem`（题图预处理 17 种算子 + 可选独立视觉二次转写）
  - `mech_verify_reading`（转写渲染成图与原图并排，做读题自检）
  - `mech_analyze`（静定反力、N/Q/M/T、截面几何、应力、8 项独立校核）
  - `mech_diagram`（力学标准图，`panels` 多图共享 x 轴）
  - `solve_math`（通用求解：solve/evaluate/diff/integrate/dsolve/matrix/optimize/fit/table…）
  - `viz_figure`（通用出图引擎，19 种系列 + 直角/对数/极坐标/三维 + 多子图）
  - `viz_check`（独立视觉评审：乱码/压图/越界/裁切/自洽性）
  - `viz_annotate`（原图讲解式标注）
  - `mech_card`（题目卡片 save/get/list/append）
- 4 个随包技能：`engineering-problem-solving`、`problem-image-reading`、
  `engineering-visualization`、`engineering-mechanics`
- 随包 Python 依赖：sympy 1.14.0 + mpmath 1.4.1（`.pylibs`，无 npm 依赖、无构建步骤）
- 安装方式：DSH 创造模式会话内 `plugin_manager` `action: install_bundle`，指向本包目录