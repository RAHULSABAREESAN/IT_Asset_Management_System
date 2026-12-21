# Industrial IT Asset & Departmental Support Management System

Flask + Bootstrap 5 + Chart.js, with **Supabase (PostgreSQL)** as the database.

## Features
- Role-based login (admin / support / user), hashed passwords, CSRF protection
- Departments, employees, hardware assets, software inventory, maintenance (search, add, edit, delete)
- Support tickets: auto ticket numbers, Open -> In Progress -> Resolved -> Closed, assignment, remarks, full history, requester closes ticket after fix
- Dashboard: KPIs, 5 charts, recent tickets, upcoming maintenance, oldest equipment
- Printable departmental reports (Save as PDF) and CSV export of assets
- Dark mode, mobile-friendly sidebar

## Setup
1. Create a project at supabase.com. Open **Project Settings -> Database -> Connection string**, choose **Session pooler**, copy the URI.
2. `cp .env.example .env` and paste the URI (with your DB password) into `DATABASE_URL`; set a long random `SECRET_KEY`.
3. `python -m venv venv` then activate it (`venv\Scripts\activate` on Windows).
4. `pip install -r requirements.txt`
5. `python seed.py` - creates all tables in Supabase and loads sample data.
6. `python app.py` - open http://127.0.0.1:5000

Demo logins: `admin/admin123`, `support/support123`, `user/user123`. **Change them before any real use.**

Department logins (password: `dept123`):
- `administration`
- `cane`
- `manufacturing`
- `cogeneration`
- `distillery`
- `engineering`
- `accounts`

## Notes
- The app connects straight to Supabase Postgres, so keep `.env` private (never commit it). Row Level Security is enabled on every table with no public policies, so Supabase's public API keys cannot read your data.
- Production: `gunicorn app:app`; run behind HTTPS and set `SESSION_COOKIE_SECURE=True`.

## Project layout
`app.py` routes and logic | `schema.sql` tables | `seed.py` demo data | `templates/` pages
