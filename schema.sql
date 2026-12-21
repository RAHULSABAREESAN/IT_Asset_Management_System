-- Run in Supabase SQL Editor, or let `python seed.py` run it for you.
CREATE TABLE IF NOT EXISTS departments (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  location TEXT
);
CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin','support','user')),
  department_id INT REFERENCES departments(id) ON DELETE SET NULL,
  email TEXT,
  phone TEXT
);
CREATE TABLE IF NOT EXISTS hardware_assets (
  id SERIAL PRIMARY KEY,
  asset_tag TEXT NOT NULL UNIQUE,
  type TEXT NOT NULL,
  make_model TEXT,
  serial_no TEXT,
  purchase_date DATE,
  warranty_until DATE,
  location TEXT,
  department_id INT REFERENCES departments(id) ON DELETE SET NULL,
  assigned_user_id INT REFERENCES users(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active','In Stock','Under Repair','Retired'))
);
CREATE TABLE IF NOT EXISTS software_inventory (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  version TEXT,
  license_details TEXT,
  license_expiry DATE,
  asset_id INT REFERENCES hardware_assets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS tickets (
  id SERIAL PRIMARY KEY,
  ticket_no TEXT UNIQUE,
  requester_id INT REFERENCES users(id) ON DELETE SET NULL,
  department_id INT REFERENCES departments(id) ON DELETE SET NULL,
  asset_id INT REFERENCES hardware_assets(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  description TEXT,
  priority TEXT NOT NULL DEFAULT 'Medium' CHECK (priority IN ('Low','Medium','High','Critical')),
  status TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','In Progress','Resolved','Closed')),
  assigned_to INT REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ticket_history (
  id SERIAL PRIMARY KEY,
  ticket_id INT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  remark TEXT,
  changed_by INT REFERENCES users(id) ON DELETE SET NULL,
  changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS maintenance (
  id SERIAL PRIMARY KEY,
  asset_id INT NOT NULL REFERENCES hardware_assets(id) ON DELETE CASCADE,
  maint_type TEXT NOT NULL DEFAULT 'Preventive' CHECK (maint_type IN ('Preventive','Repair')),
  maint_date DATE NOT NULL,
  work_done TEXT,
  technician TEXT,
  next_due DATE
);
CREATE TABLE IF NOT EXISTS shift_reports (
  id SERIAL PRIMARY KEY,
  department_id INT NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
  report_date DATE NOT NULL,
  shift TEXT NOT NULL CHECK (shift IN ('First Shift','Second Shift','Third Shift')),
  file_name TEXT NOT NULL,
  mime_type TEXT,
  file_data BYTEA NOT NULL,
  notes TEXT,
  submitted_by INT REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(department_id, report_date, shift)
);

CREATE INDEX IF NOT EXISTS idx_assets_dept ON hardware_assets(department_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_maint_due ON maintenance(next_due);

-- Security: the app connects directly as the Postgres role (bypasses RLS).
-- Enabling RLS with no policies blocks anyone using Supabase's public API keys.
ALTER TABLE departments ENABLE ROW LEVEL SECURITY;
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE hardware_assets ENABLE ROW LEVEL SECURITY;
ALTER TABLE software_inventory ENABLE ROW LEVEL SECURITY;
ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
ALTER TABLE ticket_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE maintenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE shift_reports ENABLE ROW LEVEL SECURITY;
