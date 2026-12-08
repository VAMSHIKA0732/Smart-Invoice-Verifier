PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 1,
    supplier_name TEXT,
    supplier_name_normalized TEXT NOT NULL DEFAULT '',
    supplier_tax_id TEXT,
    supplier_address TEXT,
    invoice_number TEXT,
    invoice_number_normalized TEXT NOT NULL DEFAULT '',
    po_number TEXT,
    invoice_date TEXT,
    due_date TEXT,
    currency TEXT,
    subtotal REAL,
    tax_amount REAL,
    discount_amount REAL,
    total_amount REAL,
    extraction_method TEXT NOT NULL DEFAULT 'unknown',
    raw_text TEXT NOT NULL DEFAULT '',
    ai_raw_json TEXT,
    ocr_confidence REAL,
    field_warnings_json TEXT NOT NULL DEFAULT '[]',
    extraction_notes_json TEXT NOT NULL DEFAULT '[]',
    page_image_paths_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'PENDING',
    reviewer_notes TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_line_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    line_index INTEGER NOT NULL,
    description TEXT,
    quantity REAL,
    unit_price REAL,
    tax_rate REAL,
    line_total REAL
);

CREATE TABLE IF NOT EXISTS validation_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    rule_code TEXT NOT NULL,
    severity TEXT NOT NULL,
    passed INTEGER NOT NULL,
    field_name TEXT,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS duplicate_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    matched_invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    match_type TEXT NOT NULL,
    similarity_score REAL NOT NULL,
    match_reason TEXT NOT NULL,
    resolution_status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL,
    CHECK (invoice_id != matched_invoice_id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

-- Enforce append-only immutability on audit_logs at the database level
CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only and cannot be updated');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only and cannot be deleted');
END;

CREATE INDEX IF NOT EXISTS idx_invoices_file_hash ON invoices(file_hash);
CREATE INDEX IF NOT EXISTS idx_invoices_supplier_inv ON invoices(supplier_name_normalized, invoice_number_normalized);
CREATE INDEX IF NOT EXISTS idx_invoices_status ON invoices(status);
CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(invoice_date);
CREATE INDEX IF NOT EXISTS idx_audit_logs_invoice ON audit_logs(invoice_id, created_at);
