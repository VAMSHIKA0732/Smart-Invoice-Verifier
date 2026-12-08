"""Generate synthetic invoice files (PDF and scanned PNG) for testing and evaluation."""

from __future__ import annotations

import random
import shutil
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFilter


def _render_invoice_pdf(
    output_path: Path,
    supplier_name: str,
    supplier_tax_id: str | None,
    supplier_address: str,
    invoice_number: str | None,
    po_number: str | None,
    invoice_date: str | None,
    due_date: str | None,
    currency: str | None,
    line_items: list[tuple[str, float, float, float]],
    subtotal: float | None,
    tax_amount: float | None,
    discount_amount: float | None,
    total_amount: float | None,
    notes: str = "",
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)

    y = 50
    page.insert_text((50, y), "INVOICE", fontsize=22, fontname="helv")
    y += 30
    page.insert_text((50, y), f"Supplier: {supplier_name}", fontsize=12, fontname="helv")
    y += 18
    if supplier_tax_id:
        page.insert_text((50, y), f"Tax ID: {supplier_tax_id}", fontsize=10, fontname="helv")
        y += 15
    page.insert_text((50, y), f"Address: {supplier_address}", fontsize=10, fontname="helv")
    y += 28

    if invoice_number:
        page.insert_text((50, y), f"Invoice Number: {invoice_number}", fontsize=11, fontname="helv")
    else:
        page.insert_text((50, y), "Invoice Number: [NOT PROVIDED]", fontsize=11, fontname="helv")
    y += 18

    if po_number:
        page.insert_text((50, y), f"PO Number: {po_number}", fontsize=10, fontname="helv")
        y += 16

    if invoice_date:
        page.insert_text((50, y), f"Invoice Date: {invoice_date}", fontsize=10, fontname="helv")
        y += 16

    if due_date:
        page.insert_text((50, y), f"Due Date: {due_date}", fontsize=10, fontname="helv")
        y += 16

    if currency:
        page.insert_text((50, y), f"Currency: {currency}", fontsize=10, fontname="helv")
        y += 24
    else:
        y += 14

    page.insert_text((50, y), "Description                          Qty    Unit Price    Line Total", fontsize=10, fontname="cour")
    y += 14
    page.insert_text((50, y), "-" * 72, fontsize=10, fontname="cour")
    y += 16

    for desc, qty, unit_price, line_total in line_items:
        row = f"{desc[:34]:<35} {qty:>5.1f}  {unit_price:>10.2f}  {line_total:>10.2f}"
        page.insert_text((50, y), row, fontsize=10, fontname="cour")
        y += 16

    y += 18
    if subtotal is not None:
        page.insert_text((360, y), f"Subtotal:  {subtotal:>10.2f}", fontsize=11, fontname="cour")
        y += 18
    if tax_amount is not None:
        page.insert_text((360, y), f"Tax:       {tax_amount:>10.2f}", fontsize=11, fontname="cour")
        y += 18
    if discount_amount is not None:
        page.insert_text((360, y), f"Discount: -{discount_amount:>10.2f}", fontsize=11, fontname="cour")
        y += 18
    if total_amount is not None:
        page.insert_text((360, y), f"TOTAL DUE: {total_amount:>10.2f}", fontsize=12, fontname="cour")
        y += 24

    if notes:
        page.insert_text((50, y + 10), f"Notes: {notes}", fontsize=9, fontname="helv")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()


def _convert_pdf_to_scanned_pdf_and_png(source_pdf: Path, out_pdf: Path, out_png: Path) -> None:
    """Rasterize a PDF, add mild scan artifacts, and save both PNG and image-only PDF."""
    doc = pymupdf.open(str(source_pdf))
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0), alpha=False)
    doc.close()

    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    # Apply subtle rotation and light speckle noise to simulate a flatbed scan
    img = img.rotate(0.6, expand=True, fillcolor=(248, 248, 246))
    draw = ImageDraw.Draw(img)
    rng = random.Random(42)
    for _ in range(350):
        x = rng.randint(0, img.width - 1)
        y = rng.randint(0, img.height - 1)
        shade = rng.randint(180, 230)
        draw.point((x, y), fill=(shade, shade, shade))
    img = img.filter(ImageFilter.GaussianBlur(radius=0.35))
    img.save(out_png, format="PNG")

    scanned_doc = pymupdf.open()
    page = scanned_doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(out_png))
    scanned_doc.save(str(out_pdf))
    scanned_doc.close()


def generate_all_samples(samples_dir: Path) -> list[Path]:
    """Generate synthetic invoice suite covering valid, scanned, missing, math-error, and duplicate cases."""
    samples_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []

    # 1. Clean valid native PDF
    p1 = samples_dir / "01_valid_acme_cloud.pdf"
    _render_invoice_pdf(
        output_path=p1,
        supplier_name="Acme Cloud Services, Inc.",
        supplier_tax_id="US-94-3829102",
        supplier_address="500 Howard St, San Francisco, CA 94105",
        invoice_number="INV-2026-1001",
        po_number="PO-8821",
        invoice_date="2026-11-10",
        due_date="2026-12-10",
        currency="USD",
        line_items=[
            ("Managed Kubernetes Cluster", 2.0, 600.00, 1200.00),
            ("Object Storage 10TB", 1.0, 300.00, 300.00),
        ],
        subtotal=1500.00,
        tax_amount=120.00,
        discount_amount=0.00,
        total_amount=1620.00,
        notes="Net 30 payment terms.",
    )
    created.append(p1)

    # 2. Scanned PDF + Scanned PNG (image-only, requires OCR)
    temp_globex = samples_dir / "_tmp_globex.pdf"
    _render_invoice_pdf(
        output_path=temp_globex,
        supplier_name="Globex Logistics LLC",
        supplier_tax_id="US-41-9902114",
        supplier_address="210 Harbor Blvd, Seattle, WA 98101",
        invoice_number="GLX-2026-449",
        po_number="PO-9104",
        invoice_date="2026-11-14",
        due_date="2026-12-14",
        currency="USD",
        line_items=[
            ("Air Freight Express", 3.0, 250.00, 750.00),
            ("Customs Brokerage Fee", 1.0, 150.00, 150.00),
        ],
        subtotal=900.00,
        tax_amount=72.00,
        discount_amount=22.00,
        total_amount=950.00,
        notes="Scanned dispatch copy.",
    )
    p2_pdf = samples_dir / "02_scanned_globex_logistics.pdf"
    p2_png = samples_dir / "02_scanned_globex_logistics.png"
    _convert_pdf_to_scanned_pdf_and_png(temp_globex, p2_pdf, p2_png)
    temp_globex.unlink(missing_ok=True)
    created.extend([p2_pdf, p2_png])

    # 3. Missing required fields (missing invoice number and invoice date)
    p3 = samples_dir / "03_missing_fields_northwind.pdf"
    _render_invoice_pdf(
        output_path=p3,
        supplier_name="Northwind Traders Ltd.",
        supplier_tax_id=None,
        supplier_address="42 Market Lane, Austin, TX 78701",
        invoice_number=None,
        po_number=None,
        invoice_date=None,
        due_date=None,
        currency="USD",
        line_items=[
            ("Consulting Hours", 10.0, 120.00, 1200.00),
        ],
        subtotal=1200.00,
        tax_amount=0.00,
        discount_amount=0.00,
        total_amount=1200.00,
        notes="Missing invoice number and issue date.",
    )
    created.append(p3)

    # 4. Arithmetic error invoice (line total & grand total mismatch)
    p4 = samples_dir / "04_math_error_initech.pdf"
    _render_invoice_pdf(
        output_path=p4,
        supplier_name="Initech Software Corp",
        supplier_tax_id="US-77-1029384",
        supplier_address="100 Tech Way, Boston, MA 02110",
        invoice_number="INI-2026-778",
        po_number="PO-3310",
        invoice_date="2026-11-18",
        due_date="2026-12-18",
        currency="USD",
        line_items=[
            ("Enterprise Seat License", 5.0, 150.00, 800.00),  # 5*150=750, printed 800
            ("Priority Support Add-on", 1.0, 100.00, 100.00),
        ],
        subtotal=850.00,
        tax_amount=85.00,
        discount_amount=0.00,
        total_amount=999.00,  # 850 + 85 = 935, printed 999
        notes="Intentional math discrepancy for verification testing.",
    )
    created.append(p4)

    # 5. Exact binary duplicate of invoice 1
    p5 = samples_dir / "05_duplicate_exact_hash_acme.pdf"
    shutil.copyfile(p1, p5)
    created.append(p5)

    # 6. Fuzzy / near-duplicate of invoice 1 (different PDF bytes, legal suffix variation, OCR-like typo O vs 0)
    p6 = samples_dir / "06_fuzzy_duplicate_acme.pdf"
    _render_invoice_pdf(
        output_path=p6,
        supplier_name="Acme Cloud Services LLC",
        supplier_tax_id="US-94-3829102",
        supplier_address="500 Howard St, San Francisco, CA 94105",
        invoice_number="INV-2026-1O01",
        po_number="PO-8821",
        invoice_date="2026-11-11",
        due_date="2026-12-11",
        currency="USD",
        line_items=[
            ("Managed Kubernetes Cluster", 2.0, 600.00, 1200.00),
            ("Object Storage 10TB", 1.0, 300.00, 300.00),
        ],
        subtotal=1500.00,
        tax_amount=120.00,
        discount_amount=0.00,
        total_amount=1620.00,
        notes="Resubmitted copy with minor number/date variation.",
    )
    created.append(p6)

    return created


if __name__ == "__main__":
    out_dir = Path(__file__).resolve().parent.parent / "sample_invoices"
    files = generate_all_samples(out_dir)
    for f in files:
        print(f"Generated: {f}")
