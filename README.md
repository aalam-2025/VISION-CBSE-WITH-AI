# VISION CBSE WITH AI

A Django-based examination and learning portal. The project is designed for a private, invitation-only website with an Owner, Creator/Admin users and Student users.

> **Build status:** This is the first runnable implementation of the planned system. It has passed Python syntax compilation in the authoring workspace, but Django was not available in that workspace, so `manage.py check`, migrations and the Django test suite have **not** been executed here. Deploy to a private staging service and complete the checks in this guide before using real student records or live examinations.

## Technology

- Python 3.13
- Django 5.2 LTS
- HTML, CSS and JavaScript
- SQLite for local development and the disposable staging service
- Supabase PostgreSQL for the hosted live service
- Private Supabase S3-compatible Storage for uploaded files
- Render for running the Django application
- GitHub private repository for source control

## Included in this first implementation

- Shared website-password gate and individual user login
- One-time first-run setup for Aman Alam, Fatima Ambreen and Sabreen Jabeen
- Owner, Creator/Admin and Student roles, plus a 13-account total limit
- User creation, role change (Owner only), password reset and profile-picture management
- Dark/light mode and student accent-colour preferences
- Question Bank with class, subject, chapter and topic filters, search, sorting and duplicate warnings
- Question formats: single MCQ, multiple-correct MCQ, Assertion/Reason, very short, short, long, fill-in-the-blanks, True/False, one-word, numerical and customised questions
- PDF, DOCX, XLSX, XLS and CSV import preview
- Examination drafts, question selection, selection preview/reordering, individual timers, answer saving, attempt submission, additional attempts, close/reopen controls and version copies
- Automatic and manual marking paths, rechecking requests and published result pages
- Shared student result view and rankings
- Announcements, in-portal notifications and page-open browser-notification polling
- Manual database JSON export
- Owner settings, maintenance mode, technical-error page and responsive dashboards

## Important implementation boundaries

The following are not complete equivalents of every idea in the planning conversation. Review `IMPLEMENTATION_STATUS.md` before deployment.

- No AI model/API is connected. “AI” is part of the product name and visual identity in this first build.
- The import preview extracts supported document text and basic structures. It does not reliably extract embedded diagrams, images, equations or scanned-page OCR from every file. Those items need manual correction.
- The manual backup currently exports database records to JSON. Uploaded media files are not bundled, and a backup restore workflow (including selective restore) is not implemented yet.
- Browser notifications are polled while a portal page is open. Push notifications while the browser is closed are not implemented.
- Exam timers are server-time based and saved answers are persisted to the database, with browser-local recovery assistance. A production pilot still needs multi-browser/network interruption testing.
- The UI uses original lightweight sound effects. Background music can be uploaded by the Owner; use only audio you own or are licensed to use.
- Storage quota reporting depends on object-list permissions from the storage provider. The application blocks files above 25 MB and uses a configurable 1 GB application quota by default, but validate the provider's quota behaviour in staging.
- The current error log is for application exceptions reaching the middleware. It is not a complete infrastructure monitoring service.

## Local development (Windows PowerShell)

Install Python 3.13, then open PowerShell in the extracted project folder.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` locally:

1. Set `DJANGO_SECRET_KEY` to a long random secret. Generate one with:
   ```powershell
   python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
   ```
2. Set `DJANGO_DEBUG=True` for local development.
3. Set `INITIAL_SETUP_TOKEN` to a one-time random value. Generate one with:
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
4. Leave `DATABASE_URL` and the Supabase S3 variables blank to use local SQLite and local media storage.

Then run:

```powershell
python manage.py check
python manage.py migrate
python manage.py test
python manage.py runserver
```

Open `http://127.0.0.1:8000/initial-setup/`. Enter the one-time setup token and privately choose the shared website password plus the three individual portal passwords. The application creates:

- `aman` — Owner (Aman Alam)
- `fatima` — Student (Fatima Ambreen)
- `sabreen` — Student (Sabreen Jabeen)

After initial setup succeeds, remove `INITIAL_SETUP_TOKEN` from `.env` and restart the local server. Do not send any password or generated secret to ChatGPT or put it in GitHub.

## GitHub setup (beginner workflow)

The private repository should be named `VISION-CBSE-WITH-AI`.

1. Download and extract the project ZIP.
2. In GitHub, open the private repository.
3. Create a branch named `staging` from the default branch before uploading the project.
4. Switch to `staging`.
5. Use **Add file → Upload files** and upload the *contents* of the extracted project folder (the `manage.py`, `config`, `portal`, `render.yaml`, `requirements.txt`, etc.). Do not upload `.env`, a local database, media files or a virtual environment.
6. Commit the upload to `staging`.
7. Check that `.gitignore` is present. If the browser upload omitted hidden files, create `.gitignore` in GitHub and use the contents of the supplied `.gitignore` file.
8. Keep the repository private. Do not add database URLs, S3 keys, passwords or other secrets to repository files.

The `render.yaml` Blueprint describes two services: a staging service on branch `staging`, and a live service on branch `main`. The staging service uses temporary SQLite/local media and is for feature testing only. Its data can be lost when the free service restarts or redeploys.

## Supabase preparation for the live service

Use the existing Supabase project. The code uses Django's direct PostgreSQL connection and the S3-compatible Storage API; it does not require the Supabase Data API for its main database operations.

1. In Supabase, create a **private** Storage bucket named `visioncbse-private`.
2. Open the project's Storage S3 settings and create S3 access credentials. The dashboard labels may change over time; use the S3 endpoint, access key, secret key and region shown by your project.
3. Copy the PostgreSQL connection string from **Connect → Session pooler** (or another connection method explicitly documented for external IPv4 access). Keep SSL enabled. Do not paste it into GitHub.
4. Keep the S3 credentials private. Supabase S3 access credentials are powerful server-side credentials; they must only be stored as Render environment variables, never exposed to browser JavaScript or committed to Git.
5. The app assumes the Mumbai region by default (`ap-south-1`). Replace it with the exact region shown in the Supabase Storage connection details if different.

Automatic RLS being enabled on newly created `public` tables is useful, but the Django application connects directly to PostgreSQL. Django's server-side role checks are the primary application-level access control in this design. Do not expose database credentials to the browser.

## Render deployment

Do this only after the source code is committed to both the appropriate branches. Do not create a service manually before the code exists.

1. In Render, choose **New → Blueprint** (the wording may vary).
2. Select the private `VISION-CBSE-WITH-AI` repository and let Render read `render.yaml`.
3. Review the two services in the Blueprint: `vision-cbse-with-ai-staging` (`staging`) and `vision-cbse-with-ai-live` (`main`).
4. If the Blueprint cannot read the private repository, check that the Render GitHub App has access to this repository only.
5. Add a unique `INITIAL_SETUP_TOKEN` to each service's environment variables. Use different random tokens for staging and live.
6. For the live service, add these environment variables in Render (not in GitHub):
   - `DATABASE_URL` — Supabase PostgreSQL Session Pooler connection string, with SSL.
   - `SUPABASE_S3_ENDPOINT_URL` — exact S3 endpoint shown by Supabase.
   - `SUPABASE_S3_REGION` — exact region shown by Supabase (default in YAML: `ap-south-1`).
   - `SUPABASE_S3_ACCESS_KEY` — Supabase S3 access key.
   - `SUPABASE_S3_SECRET_KEY` — Supabase S3 secret key.
   - `SUPABASE_S3_BUCKET` — `visioncbse-private`.
7. The `DJANGO_SECRET_KEY` is generated by the Blueprint. Keep it private. `DJANGO_ALLOWED_HOSTS` is set to `.onrender.com` in the Blueprint.
8. Deploy the staging service first. Open its `/initial-setup/` URL and create test accounts with test-only passwords. Remove its `INITIAL_SETUP_TOKEN` after setup.
9. Test the staging website thoroughly using dummy users and dummy exam data.
10. Merge the tested `staging` branch into `main`. Render will automatically deploy the live service.
11. Open the live `/initial-setup/` URL and create the real initial accounts and passwords. Remove the live `INITIAL_SETUP_TOKEN` immediately after setup.

The first service boot may take time. Render's free web service can sleep after inactivity, and free instances do not provide durable local file storage. The live service therefore uses Supabase for database and uploaded file persistence.

## Secrets checklist

Never commit these to GitHub or share them in chat:

- `DJANGO_SECRET_KEY`
- `INITIAL_SETUP_TOKEN`
- `DATABASE_URL`
- Supabase S3 access key and secret key
- Shared website password
- Any user's individual portal password

Use Render's environment-variable settings for hosted secrets and a local `.env` file for local development. The `.env` file is excluded by `.gitignore`.

## Pre-live verification checklist

Before real students use the website, run the following in staging:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate --check
python manage.py test
```

Also manually verify:

- Shared password gate, individual logins, lockout and 60-minute inactivity timeout.
- Owner/Admin/Student permissions and the Owner account protection.
- User limit, profile picture change/removal and initials fallback.
- Every question type, question import preview and duplicate warnings.
- Examination start time, individual timer, close/reopen, additional attempt, answer autosave and submit.
- Marking, manual evaluation, result publication, student result visibility, rankings and PDF export.
- Rechecking requests and their notifications.
- Supabase file uploads, downloads, deletion and quota warning.
- Manual backup export and actual restore procedures (restore is not yet implemented in this build).
- A Render restart during a test attempt, to verify answer persistence and timer recovery.

Do not use this first build for a high-stakes examination until the staging checklist passes and the outstanding items in `IMPLEMENTATION_STATUS.md` are resolved.
