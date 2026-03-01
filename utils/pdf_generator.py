"""
pdf_generator.py
Generates a PDF from an HTML string using xhtml2pdf (pisa).

Why xhtml2pdf?
- Works on PythonAnywhere FREE tier (no external binaries needed)
- Pure Python — install with: pip install xhtml2pdf
- weasyprint requires system libraries not available on free tier
- pdfkit requires wkhtmltopdf binary which cannot be installed on free tier
"""

from io import BytesIO

try:
    from xhtml2pdf import pisa
    PISA_AVAILABLE = True
except ImportError:
    PISA_AVAILABLE = False


def generate_pdf(html_string: str) -> BytesIO | None:
    """
    Convert an HTML string to a PDF and return it as a BytesIO object.
    Returns None if PDF generation fails.
    """
    if not PISA_AVAILABLE:
        print("ERROR: xhtml2pdf is not installed. Run: pip install xhtml2pdf")
        return None

    result_buffer = BytesIO()

    pisa_status = pisa.CreatePDF(
        src=html_string,
        dest=result_buffer,
        encoding='utf-8'
    )

    if pisa_status.err:
        print(f"ERROR: PDF generation failed with error code {pisa_status.err}")
        return None

    result_buffer.seek(0)
    return result_buffer