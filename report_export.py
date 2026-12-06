from pathlib import Path

import config


def report_to_pdf_bytes(report_text: str) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    font = next((path for path in (
        config.PDF_FONT_PATH,
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ) if path and path.is_file()), None)
    if font is None:
        try:
            report_text.encode("latin-1")
        except UnicodeEncodeError as exc:
            raise RuntimeError("找不到支持报告字符的 PDF 字体") from exc
        pdf.set_font("Helvetica", size=11)
    else:
        pdf.add_font("Report", fname=str(font))
        pdf.set_font("Report", size=11)
    for line in report_text.splitlines():
        pdf.multi_cell(0, 6, line, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())
