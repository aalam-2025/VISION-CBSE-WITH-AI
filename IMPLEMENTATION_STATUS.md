# Implementation status

This document separates code that exists in the first build from items that are partial or still need work. “Implemented” means code paths and UI were added; it does not mean the full end-to-end behaviour has already passed a live deployment test.

## Implemented in the first build

- [x] Django project, settings, WSGI/ASGI, environment-based configuration
- [x] Custom User model with Owner, Creator/Admin and Student roles
- [x] One-time setup flow for the three original accounts
- [x] Shared password gate and per-user password authentication
- [x] Ten-failure / fifteen-minute throttling
- [x] Sixty-minute idle session timeout
- [x] No public registration
- [x] Additional-account limit (10 additional, 13 total)
- [x] Owner-protected role changes and shared website settings
- [x] User password reset by Creator/Admin (Owner account protected)
- [x] Profile picture upload/removal and initials fallback
- [x] Student light/dark theme and accent colour settings
- [x] Shared Question Bank, class/subject/chapter/topic filters, text search, sorting and duplicate warnings
- [x] Manual question selection and automatic filtered selection with a review/reorder step
- [x] Question Bank edits copied into draft questions are kept separate once a draft copy exists; published/attempted exam versions are locked
- [x] Delete from Question Bank does not delete exam copies
- [x] File import preview for PDF, DOCX, XLSX, XLS and CSV
- [x] Exam create/edit, assignments, start time, independent duration, shuffle options, close/reopen, additional attempts and new version copies
- [x] Student exam instructions, timed attempts, answer submission and per-answer saving endpoints
- [x] Automatic marking for selected objective question types and manual evaluation for descriptive questions
- [x] Multi-correct scoring with configured partial-credit/deduction values and score clamping
- [x] Result grading, publication, shared result view, rankings and PDF/XLSX export paths
- [x] Student rechecking requests and Creator/Admin review workflow
- [x] Announcements targeted to audience or selected users
- [x] In-portal notifications and polling-based browser notification prompt
- [x] Owner maintenance controls and technical-error page
- [x] Manual database JSON export
- [x] Responsive layout, dark/light themes, sidebar/topbar and animated UI effects
- [x] Render Blueprint with staging and live service definitions

## Partial or not implemented yet

- [ ] **No live Django validation in the authoring workspace.** Python syntax compilation passed, but Django wasn't installed because the environment could not reach the package index. Run the verification commands in README after installing dependencies or on a staging deployment.
- [ ] **Manual backup restore is not implemented.** The current button exports selected database models as JSON. It does not include media files and does not yet provide full or selective restore. Do not rely on it as a disaster-recovery mechanism yet.
- [ ] **Scanned PDF OCR is not implemented.** Text-based PDF extraction is supported; scanned page content requires manual entry/correction.
- [ ] **Embedded image/diagram/math extraction is incomplete.** The preview does not guarantee preservation of embedded DOCX/XLSX/PDF images, complex equations or original page layout. Manually verify imported material.
- [ ] **Browser push when closed is not implemented.** The current browser-notification mechanism checks for new notifications while a portal page is open. A service worker / Web Push provider would be needed for closed-browser push.
- [ ] **Automatic background music and autoplay may be blocked by browsers.** The user must interact with the page to start audio in modern browsers.
- [ ] **AI features are not connected.** The product name is “WITH AI”, but no AI API or model-based question generation / marking is included in this first build.
- [ ] **Absent / Not Attempted tracking is not a complete attendance workflow.** It needs a dedicated exam-student status model and UI to support full attendance accounting.
- [ ] **Selective backup restore and uploaded-file manifest/restore are outstanding.**
- [ ] **Production-grade multi-process concurrency, storage quotas, and timer recovery must be load-tested.** Free-tier sleep/restart and quota behaviour vary by provider.
- [ ] **Accessibility and reduced-motion alternatives were not added because the selected design explicitly requested the same animations for everyone.** The exam interface still needs usability review on low-power phones.
- [ ] **No independent security audit or penetration test has been performed.**

## Do not treat as production-ready yet

Before using real student data or conducting a high-stakes exam, fix the outstanding items above, install dependencies, run Django system checks/migrations/tests, complete the staging test matrix in README, and verify the free hosting constraints. Keep all secrets in environment variables and keep the Supabase bucket private.
