import os
import re
import time
from pathlib import Path
import pymupdf
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    raise ValueError("Chưa tìm thấy GEMINI_API_KEY trong file .env")

client = genai.Client(api_key=API_KEY)

# Gom 4 trang / 1 request để giảm 75% số lần gọi API
BATCH_SIZE = 4

# Mở rộng danh sách model dự phòng từ danh sách API key của bạn
ACTIVE_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-3.1-pro-preview",
]
current_model_idx = 0

BATCH_OCR_PROMPT = """
Bạn là hệ thống OCR chuyên xử lý văn bản quy chế giáo dục tiếng Việt.
Dưới đây là nhiều trang ảnh liên tiếp của cùng một tài liệu. Hãy trích xuất TOÀN BỘ nội dung chữ của TỪNG TRANG sang định dạng Markdown sạch:
1. Bắt buộc mở đầu mỗi trang bằng đúng thẻ đánh dấu: <!-- TRANG X --> (với X là số trang tương ứng được ghi ngay phía trên mỗi ảnh).
2. Giữ nguyên văn từng chữ, con số, mã hiệu; không tóm tắt, không tự ý bỏ sót hay thêm nội dung.
3. Dùng tiêu đề Markdown (#, ##, ###) cho các phần như Chương, Mục, Điều.
4. Nếu có bảng biểu, hãy kẻ lại đầy đủ bằng bảng Markdown.
5. Bỏ qua các chi tiết trang trí không cần thiết như logo, con dấu đỏ chèn lên chữ, số trang ở góc giấy.
Chỉ trả về nội dung Markdown thuần, không thêm lời giải thích mở đầu hay kết thúc.
"""


def ocr_batch(contents: list, page_nums: list[int]) -> str:
    """Gửi 1 nhóm ảnh lên Gemini API, tự xoay vòng model và đợi 65s nếu tất cả đều bận."""
    global current_model_idx
    pages_label = f"trang {page_nums[0]}-{page_nums[-1]}" if len(page_nums) > 1 else f"trang {page_nums[0]}"

    for round_idx in range(3):
        tried = 0
        while tried < len(ACTIVE_MODELS):
            if not ACTIVE_MODELS:
                raise RuntimeError("Không còn model nào khả dụng trong danh sách.")

            current_model_idx %= len(ACTIVE_MODELS)
            model_name = ACTIVE_MODELS[current_model_idx]

            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(temperature=0.0),
                )
                text = (response.text or "").strip()
                print(f"    -> OK ({model_name})")
                return text

            except Exception as e:
                err_msg = str(e)
                if any(code in err_msg for code in ("401", "403")):
                    raise RuntimeError(f"Lỗi API Key / quyền truy cập: {err_msg}") from e

                if "404" in err_msg:
                    print(f"  [x] {model_name} không khả dụng (404), loại khỏi danh sách.")
                    ACTIVE_MODELS.pop(current_model_idx)
                    continue

                short_err = (
                    "503 Quá tải"
                    if "503" in err_msg
                    else ("429 Rate limit" if "429" in err_msg else err_msg[:80])
                )
                print(f"  [!] {model_name} báo {short_err} -> đổi model khác...")
                current_model_idx = (current_model_idx + 1) % len(ACTIVE_MODELS)
                tried += 1
                time.sleep(1.5)

        if round_idx < 2:
            print(f"  [*] Tất cả model đều bận ở {pages_label}, đợi 65s để reset giới hạn phút...")
            time.sleep(65)

    raise RuntimeError(f"Không thể OCR {pages_label} sau khi thử toàn bộ model.")


def split_batch_output(raw_text: str, page_nums: list[int]) -> dict[int, str]:
    """Tách kết quả OCR theo thẻ <!-- TRANG X --> để lưu cache từng trang."""
    pattern = re.compile(r"<!--\s*TRANG\s*(\d+)\s*-->")
    matches = list(pattern.finditer(raw_text))
    parsed = {}

    for i, m in enumerate(matches):
        p_num = int(m.group(1))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_text)
        parsed[p_num] = raw_text[start:end].strip()

    if all(p in parsed and parsed[p] for p in page_nums):
        return parsed

    # Fallback an toàn: giữ toàn bộ nội dung nếu model thiếu thẻ phân trang
    fallback = {page_nums[0]: raw_text.strip()}
    for p in page_nums[1:]:
        fallback[p] = ""
    return fallback


def convert_scanned_pdf_to_md(pdf_path: Path, output_path: Path):
    doc = pymupdf.open(pdf_path)
    total_pages = len(doc)
    print(f"Bắt đầu OCR file: {pdf_path.name} ({total_pages} trang)...")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cache_dir = output_path.parent / ".cache" / pdf_path.stem
    cache_dir.mkdir(parents=True, exist_ok=True)

    # Tìm các trang chưa có trong cache
    missing_indices = [
        idx for idx in range(total_pages)
        if not (cache_dir / f"page_{idx + 1:03d}.md").exists()
    ]
    cached_count = total_pages - len(missing_indices)
    if cached_count > 0:
        print(f"  [Cache] Đã có sẵn {cached_count}/{total_pages} trang, chỉ OCR phần còn lại...")

    try:
        for i in range(0, len(missing_indices), BATCH_SIZE):
            batch_indices = missing_indices[i : i + BATCH_SIZE]
            page_nums = [idx + 1 for idx in batch_indices]
            print(f"  Đang đọc nhóm trang {page_nums} / {total_pages}...")

            contents = [BATCH_OCR_PROMPT]
            for idx in batch_indices:
                page_num = idx + 1
                pix = doc[idx].get_pixmap(matrix=pymupdf.Matrix(2, 2))
                img_bytes = pix.tobytes("png")
                contents.append(f"--- ẢNH TRANG {page_num} ---")
                contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/png"))

            raw_batch_md = ocr_batch(contents, page_nums)
            split_pages = split_batch_output(raw_batch_md, page_nums)

            for p_num, p_text in split_pages.items():
                (cache_dir / f"page_{p_num:03d}.md").write_text(p_text, encoding="utf-8")

            # Nghỉ 5s giữa các nhóm để tránh đụng rate limit
            time.sleep(5)
    finally:
        doc.close()

    # Ghép toàn bộ các trang từ cache thành file Markdown hoàn chỉnh
    all_pages_md = []
    for idx in range(total_pages):
        page_num = idx + 1
        page_text = (cache_dir / f"page_{page_num:03d}.md").read_text(encoding="utf-8").strip()
        if page_text:
            all_pages_md.append(f"<!-- TRANG {page_num} -->\n\n{page_text}")

    output_path.write_text("\n\n---\n\n".join(all_pages_md), encoding="utf-8")
    print(f"[OK] Hoàn tất OCR: {output_path}\n")


def main():
    raw_dir = Path("data/raw/quy_che")
    out_dir = Path("data/processed/quy_che")

    pdf_files = list(raw_dir.glob("*.pdf"))
    if not pdf_files:
        print("Không tìm thấy file .pdf nào trong data/raw/quy_che")
        return

    for pdf_path in pdf_files:
        out_path = out_dir / f"{pdf_path.stem}.md"
        if out_path.exists():
            print(f"[Bỏ qua] Đã có sẵn: {out_path.name}")
            continue
        convert_scanned_pdf_to_md(pdf_path, out_path)


if __name__ == "__main__":
    main()