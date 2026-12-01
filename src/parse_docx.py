import os
from pathlib import Path
from docx import Document
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl
from docx.table import Table
from docx.text.paragraph import Paragraph


def iter_block_items(parent):
    """Duyệt đúng thứ tự các đoạn văn và bảng biểu trong file Word."""
    for child in parent.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def table_to_markdown(table: Table) -> str:
    """Chuyển bảng Word sang Markdown, xử lý ô gộp để không bị lệch cột."""
    parsed_rows = []
    for row in table.rows:
        cells_text = []
        prev_tc = None
        for cell in row.cells:
            # Nếu ô này là phần gộp ngang của ô trước đó -> để trống để giữ đúng cột
            if cell._tc == prev_tc:
                cells_text.append("")
            else:
                clean_text = " ".join(cell.text.split()).replace("|", "/")
                cells_text.append(clean_text)
                prev_tc = cell._tc

        if any(cells_text):  # Bỏ qua các dòng trống hoàn toàn
            parsed_rows.append(cells_text)

    if not parsed_rows:
        return ""

    max_cols = max(len(r) for r in parsed_rows)
    md_lines = []
    for i, r in enumerate(parsed_rows):
        # Đảm bảo mọi dòng đều có cùng số cột
        r = r + [""] * (max_cols - len(r))
        md_lines.append("| " + " | ".join(r) + " |")
        if i == 0:
            md_lines.append("| " + " | ".join(["---"] * max_cols) + " |")

    return "\n".join(md_lines)


def convert_docx_to_md(input_path: Path, output_path: Path):
    doc = Document(input_path)
    blocks = []

    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = " ".join(block.text.split())
            if text:
                blocks.append(text)
        elif isinstance(block, Table):
            md_table = table_to_markdown(block)
            if md_table:
                blocks.append(md_table)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n\n".join(blocks), encoding="utf-8")
    print(f"[OK] Đã chuyển đổi: {input_path.name} -> {output_path}")


def main():
    raw_dir = Path("data/raw/ctdt")
    out_dir = Path("data/processed/ctdt")

    docx_files = list(raw_dir.glob("*.docx"))
    if not docx_files:
        print("Không tìm thấy file .docx nào trong data/raw/ctdt")
        return

    for file_path in docx_files:
        if file_path.name.startswith("~$"):  # Bỏ qua file tạm của Word
            continue
        out_path = out_dir / f"{file_path.stem}.md"
        convert_docx_to_md(file_path, out_path)


if __name__ == "__main__":
    main()