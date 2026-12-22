"""Format-specific extractors. Each returns a RawRfq."""

from .documents import extract_excel, extract_image, extract_pdf
from .email_text import extract_email

EXTRACTORS = {
    ".txt": extract_email, ".eml": extract_email,
    ".pdf": extract_pdf,
    ".xlsx": extract_excel, ".xlsm": extract_excel,
    ".png": extract_image, ".jpg": extract_image, ".jpeg": extract_image,
}
