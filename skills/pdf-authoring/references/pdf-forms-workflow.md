# 双路径 PDF 表单填写规范（Track 4）

严禁不探测表单结构就盲目叠加文字。所有填表任务按以下两步分流：

## Step 1：探测表单类型

```bash
python3 scripts/pdf_forms.py inspect form.pdf --json form-info.json
```

- 若 `isFillable == true` → 走 **Path A（原生 AcroForm）**
- 若 `isFillable == false` → 走 **Path B（静态坐标校验 + FreeText 注释）**

## Path A：原生可填 AcroForm

整理 `values.json`（键为 `inspect` 返回的字段名，复选框使用 `states` 中的准确状态值如 `/Yes`），运行：

```bash
python3 scripts/pdf_forms.py fill-acroform form.pdf values.json -o filled.pdf
pdftoppm -png -r 150 filled.pdf qa-filled/page
```

随后目检导出 PNG 确认文字未截断、勾选框准确命中。

## Path B：静态非交互 PDF 表单

1. 先将原 PDF 转为高分辨率 PNG：`pdftoppm -png -r 150 form.pdf form-pages/page`。
2. 基于图片像素坐标编写 `fields.json`（包含 `pages: [{page_number, image_width, image_height}]` 与 `form_fields: [{page_number, description, label_bounding_box, entry_bounding_box, entry_text: {text, font_size}}]`）。
3. **强制前置校验（不通过禁止落笔）**：
   ```bash
   python3 scripts/pdf_forms.py check-bboxes fields.json
   python3 scripts/pdf_forms.py validate-image form-pages/page-1.png fields.json --page 1 -o validation-1.png
   ```
4. 查看 `validation-1.png`：确认**红框（填写区）精准落在空白下划线/方框内**且不压住**蓝框（字段标签）**。
5. 确认无误后执行写入并二次转图目检：
   ```bash
   python3 scripts/pdf_forms.py fill-annotations form.pdf fields.json -o filled.pdf
   ```
