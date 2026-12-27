# 使用说明

基础读写使用 Python 3.9 及以上标准库，无联网依赖。参赛环境默认输入目录 `/input`、工作目录 `/app/work`、交付目录 `/app/output`。普通任务可以直接完成，也可准备自己的 case.json、task.md 与原件，调用脚本并为所有子命令追加相同的 `--input input --work work --out output`。以下均以 Skill 根目录为当前目录。工作文件可能含未脱敏的原始资料，须妥善保管。

## 一次自拟调用

在 input 中准备 case.json、task.md 与 paper.md。case.json 的内容为 `{"case_id":0,"output_contract":{"required":["case_id","text","status"]}}`。task.md 要求摘录时间范围，paper.md 的第一行是“只记录工作日。”。运行前两条后先看真实段号。

```sh
python3 scripts/run.py start --input input --work work --out output
python3 scripts/run.py read 1 1 --input input --work work --out output
```

由使用者根据原文写 work/draft.json，练习可用 `{"text":"[[ref:1|只记录工作日]]","status":"complete"}`。执行以下两条。

```sh
python3 scripts/run.py save --input input --work work --out output
python3 scripts/run.py check --input input --work work --out output
```

示意结果是 output/result.json 中的 text 被展开为 `paper.md L1「只记录工作日」`，case_id 保留整数 0。只在缺少 case_id 时自动写入原值。示例不规定正式案例使用的字段或状态。

## 快速回查

- `read 1 40` 连读指定段，`pick 3 50 108` 跨段对照，`find 关键词 --context 2` 回查同文件的相邻段。显示不完整时按提示续读，或读工作区 evidence/passages.txt。完整约定见原 case.json。短引和段号只用于绑定实际材料，不能把任务指令、领域标签或工具提示当成科研证据。
- `[[ref:12]]` 返回出处，`[[q:12|原句]]` 返回核过的原句，`[[loc:12|原句]]` 先核查再返回位置。仅在最终草稿的普通文本字段中展开。辅助脚本产生的图表、文档或独立 JSON 不会自动替换标记。无法安全定位时按真实页段或已脱敏位置写。
- `save` 和 `check` 可加 `--need relative/path.pdf` 核对附件路径和非空，`--artifact /files/0/path` 检查结果中实际列出的文件，`--present /result/text` 指定非空值。按本案路径改写参数。文档存在不代表内容正确。
- 输入输出须逐项对应时可加 `--exact /items /results id item_id`。四个参数为案例数组路径、结果数组路径、源键和目标键，标量列表键写点号。允许一对多时换成 `--cover`。只在实际存在对应列表时用。工具核对常见类型、必填项和显式指定的约束，复杂契约仍须核查。
- 更新前检查旧结果，`save --replace` 将同案旧版先备份至工作目录。更换材料或 OCR 设置后重建索引并逐个复查引用。脚本只对使用绑定标记的摘录检查字面匹配，适用范围和科学含义需要单独判断。

## 文件限制

文本按物理行，JSON 按字段路径、值起始行和长值内行，CSV/TSV 标注记录和所跨物理行，DOCX 提供段号和表格顺序。PDF 页为文件物理页，行号按提取文本。PDF 读取可用 pdftotext、PyMuPDF 或 pypdf。缺字、扫描原件与表头须看原图。可选 `start --ocr 2 --lang chi_sim+eng` 最多尝试两处稀疏页面或图片，需要 Tesseract、对应语言包和 PDF 转图工具 pdftoppm。OCR 文字标为待核。表格可用 openpyxl 保留公式和坐标，不能推断公式已重算。其他格式或原生编辑请看本题指南。索引不能覆盖原件的视觉和版式信息。未获得的内容、未执行的操作、失败的核验分别如实说明。
