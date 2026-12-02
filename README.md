# KPIT AgileWorkFlow — Small Team Agile Project Management Tool

**KPIT AgileWorkFlow** is a multi-page full-stack agile project management application designed for small engineering and product teams (3–10 members). It is built with **Python (Flask)**, **SQLite**, and **HTML/CSS/JavaScript**, structured around a clear **Project → User Story → Task** hierarchy with **sequential integer story points** (`1, 2, 3, 4, ...`), **workflow completion guards**, **background burndown reporting**, and **comments tracking** across individual project, story, and task pages.

---

## Setup Instructions

### 1. Prerequisites
- **Python 3.10+** (Python 3.11+ recommended)
- `pip` and `venv` (standard library)

### 2. Create a Virtual Environment & Install Dependencies
```bash
git clone <your-repository-url>
cd <your-repository-directory>

python -m venv .venv
source .venv/bin/activate        # On Windows (Command Prompt): .venv\Scripts\activate.bat
                                # On Windows (PowerShell): .venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables (Optional)
```bash
export AGILE_DB_PATH="agile_tracker.db"   # Defaults to agile_tracker.db in the working directory
```


### Deploying on Render
- **Start Command:** `gunicorn app:app`
- **Persistent Disk (Recommended):** SQLite on Render's default ephemeral filesystem resets on redeploys/restarts. Attach a Render Disk (e.g., mounted at `/var/data`) and set `AGILE_DB_PATH=/var/data/agile_tracker.db`.

### 4. Run the Application
```bash
python app.py
```

Open **`http://127.0.0.1:5000`** in your browser. On first startup, `init_db()` automatically creates the SQLite schema and seeds a sample workspace (`Core Platform v1`) with stories, tasks, and comments if the `projects` table is empty.

---

## Project Overview & Architecture Notes

### Multi-Page Hierarchy & Navigation
- **`/` (`templates/index.html`) — Home & Projects Dashboard:**
  - Lists projects with **Project ID**, **Project Name**, **Status**, **Description**, **Stories** count, **Tasks** count, and **Delete** action.
  - Project ID and Project Name links open `/projects/<project_id>` in a new tab (`target="_blank"`).
  - Top-right filter bar provides **AllProjects**, **AllStoriesStatus** (`Backlog`, `In Progress`, `In Review`, `Done`), **AllTasksStatus** (`Todo`, `In Progress`, `Blocked`, `Done`, `Won't Do`, `Duplicate`), and a live **Filter Assignee** search input.
  - **Burndown Chart** panel triggers an asynchronous background report job (`POST /api/reports/generate`), polls job status (`GET /api/reports/jobs/<job_id>`), and renders an **Ideal vs. Actual Remaining Story Points** line chart on an HTML5 `<canvas>`.
- **`/projects/<project_id>` (`templates/project_detail.html`) — Project Detail Page:**
  - Displays project metadata, supports editing project **Name**, **Owner**, **Status** (`Active`, `On Hold`, `Completed`, `Done`), and **Description**, and enforces that a project can transition to `Done` only when all of its user stories are `Done`.
  - Allows creating new user stories with sequential integer story points (`1, 2, 3, 4, ...`), changing story status, or deleting stories that have `0` tasks.
  - Provides **Project Comments** tracking (add, view, and delete comments scoped to `entity_type='project'`).
- **`/stories/<story_id>` (`templates/story_detail.html`) — Story Detail Page:**
  - Displays breadcrumb navigation back to the parent project and allows editing story **Title**, **Assignee**, **Story Points**, **Priority**, **Status**, and **Description**.
  - Enforces that a user story can be set to `Done` only when all associated tasks are in `Done`, `Won't Do`, or `Duplicate`.
  - Supports adding tasks, updating task statuses inline, deleting tasks, or navigating to `/tasks/<task_id>`.
  - Provides **Story Comments** tracking (add, view, and delete comments scoped to `entity_type='story'`).
- **`/tasks/<task_id>` (`templates/task_detail.html`) — Task Detail Page:**
  - Displays full task context (parent project and user story) and allows editing task **Title**, **Assignee**, **Priority**, **Status**, and **Description**, or deleting the task.
  - Provides **Task Comments** tracking (add, view, and delete comments scoped to `entity_type='task'`).

### Backend & Concurrency Model (`app.py`)
- **Flask Web & JSON API Layer:** Serves Jinja2 HTML templates for the four routes and exposes REST endpoints under `/api/*`.
- **SQLite Persistence:** Uses `sqlite3` with `PRAGMA foreign_keys = ON` and `timeout=10.0`, returning `sqlite3.Row` objects serialized into JSON dictionaries.
- **Background Worker & Retry Loop:** Uses a `ThreadPoolExecutor(max_workers=2)` with a thread-safe `jobs_store` dictionary protected by `jobs_lock`. Report jobs support transient failure simulation (`simulate_failure=true`) with up to 3 attempts and exponential-style backoff (`0.5 * attempt` seconds).

---

## API Documentation

### Health & Projects
| Method | Endpoint | Description | Request / Query Params | Success Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Service health check | None | `200 OK` (`status`, `timestamp`) |
| `GET` | `/api/projects` | List all projects with story & task counts | None | `200 OK` (`{"projects": [...]}`) |
| `POST` | `/api/projects` | Create a new project | JSON: `name` (required), `description`, `owner`, `status` | `201 Created` (`{"project": {...}}`) |
| `PATCH` | `/api/projects/<project_id>` | Update project fields; blocks `Done` if stories aren't `Done` | JSON: `name`, `description`, `owner`, `status` | `200 OK` (`{"project": {...}}`) or `400`/`409` |
| `DELETE` | `/api/projects/<project_id>` | Delete project if it has `0` stories; removes project comments | Path: `project_id` | `200 OK` (`{"deleted": true, "id": ...}`) or `400` |

### User Stories & Tasks
| Method | Endpoint | Description | Request / Query Params | Success Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/stories` | List stories across projects | Query: `status`, `project_id` | `200 OK` (`{"stories": [...]}`) |
| `GET` | `/api/projects/<project_id>/stories` | List stories for a specific project | Query: `status` | `200 OK` (`{"project": {...}, "stories": [...]}`) |
| `POST` | `/api/stories` | Create a user story with sequential integer `story_points >= 1` | JSON: `project_id` (required), `title` (required), `description`, `status`, `priority`, `story_points`, `assignee` | `201 Created` (`{"story": {...}}`) |
| `GET` | `/api/stories/<story_id>` | Fetch story detail, parent project, and child tasks | Path: `story_id` | `200 OK` (`{"story": {...}, "project": {...}, "tasks": [...]}`) |
| `PATCH` | `/api/stories/<story_id>` | Update story; blocks `Done` unless tasks are `Done`, `Won't Do`, or `Duplicate` | JSON: `title`, `description`, `status`, `priority`, `story_points`, `assignee`, `position` | `200 OK` (`{"story": {...}}`) or `400` |
| `DELETE` | `/api/stories/<story_id>` | Delete story if it has `0` tasks; removes story comments | Path: `story_id` | `200 OK` (`{"deleted": true, "id": ...}`) or `400` |
| `GET` | `/api/tasks` | List tasks across stories/projects | Query: `status`, `assignee`, `project_id` | `200 OK` (`{"tasks": [...]}`) |
| `POST` | `/api/tasks` | Create a task under a user story | JSON: `story_id` (required), `title` (required), `description`, `status`, `priority`, `assignee` | `201 Created` (`{"task": {...}}`) |
| `GET` | `/api/tasks/<task_id>` | Fetch task detail, parent story, and parent project | Path: `task_id` | `200 OK` (`{"task": {...}, "story": {...}, "project": {...}}`) |
| `PATCH` | `/api/tasks/<task_id>` | Update task details or status | JSON: `title`, `description`, `status`, `priority`, `assignee`, `position`, `story_id` | `200 OK` (`{"task": {...}}`) |
| `DELETE` | `/api/tasks/<task_id>` | Delete a task and its task comments | Path: `task_id` | `200 OK` (`{"deleted": true, "id": ...}`) |

### Comments & Burndown Reports
| Method | Endpoint | Description | Request / Query Params | Success Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/comments` | List comments for a project, story, or task (newest first) | Query: `entity_type` (`project`\|`story`\|`task`), `entity_id` (int) | `200 OK` (`{"comments": [...]}`) |
| `POST` | `/api/comments` | Add a comment to a project, story, or task | JSON: `entity_type` (required), `entity_id` (required), `body` (required), `author` | `201 Created` (`{"comment": {...}}`) |
| `DELETE` | `/api/comments/<comment_id>` | Delete a comment by ID | Path: `comment_id` | `200 OK` (`{"deleted": true, "id": ...}`) |
| `POST` | `/api/reports/generate` | Queue an async burndown report job | JSON: `project_id` (optional), `simulate_failure` (bool) | `202 Accepted` (`{"job": {...}}`) |
| `GET` | `/api/reports/jobs/<job_id>` | Poll background report job status and burndown result | Path: `job_id` | `200 OK` (`{"job": {...}}`) |

---

## Documented Database Schema

The SQLite database (`agile_tracker.db`) defines four tables and three indexes:

### 1. `projects`
- `id`: `INTEGER PRIMARY KEY AUTOINCREMENT` — Unique project identifier.
- `name`: `TEXT NOT NULL UNIQUE` — Project name.
- `description`: `TEXT NOT NULL DEFAULT ''` — Summary of project goals.
- `owner`: `TEXT NOT NULL DEFAULT 'Team Lead'` — Project owner.
- `status`: `TEXT NOT NULL DEFAULT 'Active'` — One of `Active`, `On Hold`, `Completed`, `Done`.
- `created_at`: `TEXT NOT NULL` — ISO-8601 UTC timestamp.

### 2. `user_stories`
- `id`: `INTEGER PRIMARY KEY AUTOINCREMENT` — Unique story identifier.
- `project_id`: `INTEGER NOT NULL` — Foreign key referencing `projects(id)` with `ON DELETE CASCADE`.
- `title`: `TEXT NOT NULL` — User story title.
- `description`: `TEXT NOT NULL DEFAULT ''` — Details or acceptance criteria.
- `status`: `TEXT NOT NULL DEFAULT 'Backlog'` — One of `Backlog`, `In Progress`, `In Review`, `Done`.
- `priority`: `TEXT NOT NULL DEFAULT 'Medium'` — One of `Low`, `Medium`, `High`, `Critical`.
- `story_points`: `INTEGER NOT NULL DEFAULT 3` — Positive sequential integer (`1, 2, 3, 4, ...`).
- `assignee`: `TEXT NOT NULL DEFAULT 'Unassigned'` — Assigned team member.
- `position`: `INTEGER NOT NULL DEFAULT 0` — Ordering index within the project.
- `created_at`: `TEXT NOT NULL` — ISO-8601 UTC timestamp.

### 3. `tasks`
- `id`: `INTEGER PRIMARY KEY AUTOINCREMENT` — Unique task identifier.
- `story_id`: `INTEGER NOT NULL` — Foreign key referencing `user_stories(id)` with `ON DELETE CASCADE`.
- `title`: `TEXT NOT NULL` — Task title.
- `description`: `TEXT NOT NULL DEFAULT ''` — Technical or execution notes.
- `status`: `TEXT NOT NULL DEFAULT 'Todo'` — One of `Todo`, `In Progress`, `Blocked`, `Done`, `Won't Do`, `Duplicate`.
- `priority`: `TEXT NOT NULL DEFAULT 'Medium'` — One of `Low`, `Medium`, `High`, `Critical`.
- `assignee`: `TEXT NOT NULL DEFAULT 'Unassigned'` — Assigned team member.
- `position`: `INTEGER NOT NULL DEFAULT 0` — Ordering index within the story.
- `created_at`: `TEXT NOT NULL` — ISO-8601 UTC timestamp.

### 4. `comments`
- `id`: `INTEGER PRIMARY KEY AUTOINCREMENT` — Unique comment identifier.
- `entity_type`: `TEXT NOT NULL CHECK(entity_type IN ('project', 'story', 'task'))` — Target entity category.
- `entity_id`: `INTEGER NOT NULL` — Primary key of the referenced project, story, or task.
- `author`: `TEXT NOT NULL DEFAULT 'Team Member'` — Comment author display name.
- `body`: `TEXT NOT NULL` — Comment content.
- `created_at`: `TEXT NOT NULL` — ISO-8601 UTC timestamp.

### Indexes
- `idx_stories_project` on `user_stories(project_id, position)`
- `idx_tasks_story` on `tasks(story_id, position)`
- `idx_comments_entity` on `comments(entity_type, entity_id, id)`

---

## Notes on Design Decisions and Tradeoffs

- **Dedicated Pages Per Hierarchy Level:** Separating Projects (`/`), Project Detail (`/projects/<id>`), Story Detail (`/stories/<id>`), and Task Detail (`/tasks/<id>`) keeps each view focused, supports deep-linking and browser tab workflows, and avoids cramming multi-level forms into a single screen—at the cost of full page navigations between levels.
- **Explicit Deletion & Completion Guards:** Requiring `0` stories before deleting a project, `0` tasks before deleting a story, all tasks to be `Done` / `Won't Do` / `Duplicate` before marking a story `Done`, and all stories to be `Done` before marking a project `Done` prevents orphaned or prematurely closed work items, though it adds extra clicks when cleaning up multi-level test items.
- **Sequential Integer Story Points:** Enforcing positive sequential integers (`1, 2, 3, 4, ...`) makes estimation straightforward for small teams and feeds directly into burndown calculations, while trading off custom non-numeric or fractional scales.
- **SQLite + In-Memory Job Store:** SQLite provides zero-config local persistence suitable for small teams, and an in-memory `ThreadPoolExecutor` job map keeps background burndown generation simple without external brokers—with the tradeoff that in-flight report job metadata is not persisted across process restarts and write concurrency is bounded by SQLite locking.
- **Polymorphic `comments` Table:** Using `(entity_type, entity_id)` avoids duplicating three nearly identical comment tables, at the cost of enforcing parent existence at the application layer (`entity_exists()`) rather than via a single SQL foreign key column.

---

## Notes on Security Considerations

- **Parameterized SQL Queries:** All database reads, writes, and filters use bound `?` parameters (`sqlite3`), preventing SQL injection in user inputs and query parameters.
- **XSS Mitigation in Frontend Templates:** Rendering helpers (`escapeHtml`) escape dynamic text before injecting HTML strings into the DOM, and Jinja2 auto-escapes template variables.
- **Input & State Validation:** Backend endpoints validate allowed status/priority/entity values, coerce and check numeric IDs and story points, and return structured JSON error payloads (`400`, `404`, `409`).
- **Production Hardening Gaps to Address Before Deployment:** The current setup runs with Flask's built-in development server when invoked directly (`debug=True` in `__main__`), has no authentication, authorization, or CSRF protection, and stores `author` as free-text rather than a verified user identity. Behind a reverse proxy or in production, serve via WSGI/ASGI (e.g., Gunicorn), disable debug mode, enforce authentication/RBAC, and restrict CORS/headers as needed.

---

## Brief Note on AI Usage

AI assistance was used during development to structure the multi-page Flask routes, SQLite schema and API validation logic, interactive HTML/JS views (including comments tracking and burndown chart rendering), and project documentation. All generated code and schema rules were reviewed and verified against the application's endpoints, status constraints, and UI flows.

---

## What You Would Improve or Build Next With More Time

1. **Authentication, Role-Based Access Control & Audit Trail:** Add user accounts, session/token authentication, and an immutable activity/audit log recording who changed statuses, story points, or comments and when.
2. **Rich Comments & Mentions:** Support editing existing comments, `@mentions` for team members, filtering/searching comments, and automatic cascade cleanup if a story with comments is deleted after its tasks are removed.
3. **Interactive Sprint & Board Views:** Add drag-and-drop Kanban/scrum boards, sprint cycles/milestones, WIP limits, and configurable burndown chart time series (e.g., daily snapshots rather than story-step snapshots).
4. **Automated Test Suite & CI:** Add unit and integration tests (`pytest`) covering API validation, completion/deletion guards, comment CRUD, and background job retry behavior, wired into a CI pipeline.
