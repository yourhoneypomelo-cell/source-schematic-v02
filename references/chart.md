# 从真实数据出图，或保留原稿定点改图

先读任务、原始数据、原稿和输出契约。查清每个变量的来源、量纲、系列顺序、统计含义、样本量、正文引用、允许修改的范围和目标尺寸。只用案例给出的证据。分清材料缺失、无法判断和执行失败。当前工具只负责图与复核资料，仍须依实际契约填写 `result.json` 和 `case_id`，并把要求的文件交到 `/app/output`。

## 最短调用

以下均为自拟示例。将两个文件放在 `/app/work`。实际执行时换成原表及其真实列名、单位与说明。

`measure.csv`

```csv
sample,mean,sd
A,2.1,0.3
B,3.2,0.2
```

`chart.json`

```json
{"data":"measure.csv","kind":"bar","x":"sample","y":"mean","ylabel":"Mass","yunit":"mg","error":"sd","error_type":"SD","note":"Error bars show SD","size_mm":[140,95],"dpi":300}
```

```sh
python3 /skills/weekly-skill/scripts/chart.py /app/work/chart.json /app/work/figure
```

示例输出 `figure.svg`、`figure.png`、`figure.pdf`、`figure.map.csv`、`figure.spec.json` 和 `figure.audit.json`。前缀可省略，默认 `/app/work/figure`。配置内路径相对 JSON 所在目录。重跑会更新同前缀产物，修订时建议另取前缀。失败退出后不要使用旧版本冒充本次产物。

## 按材料选择最少配置

- **读取数据。** `data` 支持 CSV、TSV 和 XLSX/XLSM。可设 `sheet`、`header`（从 1 起）、`delimiter`、`encoding`。多工作表必须选表。行号含表头，CSV 按逻辑记录计数。按需用 `"rows":[2,4,5]` 选行及排序、`"where":{"condition":"A"}` 精确筛选。只读已有 Excel 缓存值，核对公式结果、百分比原值、隐藏行和日期。空白、合并表头、删失值及单位换算先核实。若另制整洁表，保留原文件、来源行列、换算与可重跑步骤。
- **映射。** 默认 `bar`。长表用 `"x":"time","y":"response","group":"treatment"`。宽表用 `"x":"time","ylabel":"Response","series":[{"y":"A","name":"Control","error":"A_sd"},{"y":"B","name":"Test","error":"B_sd"}],"error_type":"SD"`。两种分组方式择一。多系列须同量纲。分类和分组默认按首次出现排列，`order` 指定全部分类字符串。折线按原行序连接。用 `line`、`scatter` 画数值 x，若为类别设 `"categorical":true`。需要时用 `xscale`、`yscale` 设 `log`，用 `xlim`、`ylim` 指定覆盖全部点和误差的递增范围。柱图保留零基线。
- **误差与标注。** `error` 指对称误差长度列，或 `["minus","plus"]` 两个非负长度列。上下界须先按给定定义转换为长度，保留公式。必须声明 `error_type`。用 `n` 和 `label` 分别指向样本量和已有标记列，`note` 或单独图注解释误差、显著性含义与出处。禁止猜样本量、补做统计或新增显著性。字段名、样式和单位标签不会自动换算原值。
- **其他图。** 长表热图用 `"kind":"heatmap","x":"day","y":"sample","value":"signal","valueunit":"a.u.","cmap":"viridis"`。缺格留空。跨图比较时统一 `vmin`、`vmax`。扇区图用 `"kind":"pie","x":"category","y":"count"`，先核实分母和互斥性。需要箱线图、复杂机制图或特殊原生格式时按原材料另写可复跑绘图代码，保留节点与关系的来源。自制分组 SVG 也可用下述 `svg` 模式原样导出。
- **版式。** 整图设 `size_mm`、`dpi`、`transparent`、`font_size`（pt）、`font` 或 `font_file`、`suptitle`、`note`。面板设 `title`、`xlabel`、`ylabel`、`xunit`、`yunit`、`rotation`、`palette`（颜色数组）、`legend`（布尔值）、`legend_loc`、`legend_anchor`、`show_values`、`format`（如 `.2f`）、`line_width`、`marker_size`。多面板共用顶层参数，子项覆盖，例如 `"cols":2,"panels":[{"kind":"line","title":"A"},{"kind":"scatter","title":"B"}]`。多图对照时指定一致的色序和轴域。默认选覆盖文字的本机字体，缺字时指定实际可用的中英文字体，并核实收件端也有该字体。

## 已有 SVG 定点编辑

保留原件，先查源文档的 ID、文本和局部坐标。下列命令省略 `--labels` 会列出全部元素，长输出可重定向到工作目录。

```sh
python3 /skills/weekly-skill/scripts/chart.py --inspect /input/source.svg --labels
```

仍按最短调用运行，改用下面形式的配置和新输出前缀。示例假设原件确有对应的元素和单位。

```json
{"svg":"/input/source.svg","dpi":300,"edits":[{"id":"unit","expect":{"text":"Mass"},"text":"Mass (mg)"},{"id":"curve","style":{"stroke":"#0072B2"},"set":{"opacity":"1"}}]}
```

- 每条用原件中的 `id`、唯一纯文本 `match` 或检查列出的零基 `index` 之一定位。建议用 `expect` 核对旧属性字符串或文字，顶层 `sha256` 锁定原件版本。含子元素的文本改具体 `tspan`。内联样式用 `style`，普通属性用 `set`。在已核准的非自闭合 `g`、`svg` 或 `defs` 内可用 `append` 添加受信任的 SVG 片段。相同元素的改动合并。无 `edits` 时保留原文件字节。改图模式的定位和差异在 `.audit.json` 的 `changes`，无独立 `.map.csv`。
- 要从源表改已有图元，在上述配置同时设 `"data":"measure.csv"`，示例修改项为 `{"id":"barA","bind":{"row":2,"column":"mean","target":"bar_y","domain":[0,4],"range":[260,60]}}` 及 `{"id":"labelA","bind":{"row":2,"column":"mean","format":".1f","suffix":" mg"}}`。按原轴两个已知刻度标定，`domain` 是数据值，`range` 是对应元素局部 SVG 坐标，示例 2.1 对应 y=155、高=105。只支持线性轴。矩形柱用 `bar_y` 或 `bar_x`，基线 `baseline` 默认 0。其他可绑定 `cx`、`cy`、`x`、`y` 或默认 `text`。核对父组变换，联动更新误差线、关联标签和图例。路径柱、非线性轴、复杂嵌套需单独计算并验证。
- 仅处理受信任的本地 UTF-8 SVG。拒绝脚本、外部资源和重复 ID。按字节替换目标区间，保留其余内容。继承样式、引用、字体、滤镜和蒙版仍可能产生视觉连带变化。逐项比对原稿与改稿，检查保留元素的位置、色值与关系，不能仅凭未改字节数宣称视觉一致。

## 验收与依赖

1. 图表的 `.map.csv` 按面板、系列、行号列出 SVG 元素 ID、原字段、实际值、单位、色值、误差端点和序号。对应来源文件、工作表、筛选行、版本哈希在 `.audit.json` 的 `sources`。由源行反查 ID，再从 SVG 反查原行。脚本从导出的 SVG 回读柱端、点、热图格中心和误差线端点，按绘图坐标变换核对，容差 0.01 pt。扇区核对绘图对象的角度和 SVG 填色。独立对照原表复算极值、正负号、比例、单位、图例和标注，检查缺组及原表未用行。
2. 打开 PNG、PDF 和 SVG，按目标版面检查可编辑文字、乱码、图例顺序、重叠、裁切、箭头方向、字号、图片像素、透明度和嵌字。图表按面板分 SVG 图层。导出默认 RGB 系列，不保证 CMYK 或 ICC。保源编辑保留原画幅，以 CSS 96 px/in 为基准渲染。中英文长标注可按实际语义换行、增宽或调整图例。自动检查仅为几何与格式辅助，`rendered` 不等于科学审校完成，`needs_review` 须逐条处理 `warnings`。
3. 配置可写 `case_id`、`provenance`（图元到原始文件、页码、字段或证据位置）、`manual_checks`（实际完成的检查与待确认事项）。`.spec.json` 保存可重跑的绝对路径配置，搬移时按来源哈希重新定位。保留脚本版本、来源、实际改动和未解决问题。若缺依赖或渲染失败，保留已完成的安全副本和日志，并据实标注部分交付。
4. Python 3.9+，使用环境已有依赖。绘图需 Matplotlib 3.6+、NumPy、Pillow，Excel 另需 openpyxl 3+。改 SVG 需 Pillow，按 Inkscape CLI 1+、CairoSVG 2.7+（含系统 Cairo）、PyMuPDF 1.22+ 顺序尝试，也可指定 `renderer` 为 `inkscape`、`cairosvg` 或 `fitz`。PDF 深查需 PyMuPDF。允许安装且确实缺少时按需执行 `python3 -m pip install 'matplotlib>=3.6' numpy Pillow 'openpyxl>=3' 'CairoSVG>=2.7' 'PyMuPDF>=1.22'`。工具不自动安装、不调用在线服务。
