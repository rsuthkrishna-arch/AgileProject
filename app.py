import os
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

DATABASE_PATH = os.environ.get("AGILE_DB_PATH", "agile_tracker.db")
ALLOWED_PROJECT_STATUSES = {"Active", "On Hold", "Completed", "Done"}
ALLOWED_STORY_STATUSES = {"Backlog", "In Progress", "In Review", "Done"}
ALLOWED_TASK_STATUSES = {"Todo", "In Progress", "Blocked", "Done", "Won't Do", "Duplicate"}
STORY_COMPLETION_TASK_STATUSES = {"Done", "Won't Do", "Duplicate"}
ALLOWED_PRIORITIES = {"Low", "Medium", "High", "Critical"}
ALLOWED_COMMENT_ENTITIES = {"project", "story", "task"}

executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agile-worker")
jobs_lock = threading.Lock()
jobs_store: dict[str, dict] = {}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_story_points(raw_value) -> int:
    """Accept story points as a normal integer sequence (1, 2, 3, 4, 5, ...)."""
    if isinstance(raw_value, bool) or raw_value is None:
        raise ValueError("story_points must be a positive integer (1, 2, 3, 4, ...)")
    if isinstance(raw_value, int):
        points = raw_value
    elif isinstance(raw_value, str) and raw_value.strip().isdigit():
        points = int(raw_value.strip())
    else:
        raise ValueError("story_points must be a positive integer (1, 2, 3, 4, ...)")

    if points < 1:
        raise ValueError(f"Invalid story_points ({points}). Must be >= 1.")
    return points


def can_mark_story_done(conn: sqlite3.Connection, story_id: int) -> tuple[bool, list[str]]:
    tasks = conn.execute("SELECT id, title, status FROM tasks WHERE story_id = ?", (story_id,)).fetchall()
    blocking = [
        f"Task #{t['id']} ({t['title']}) is {t['status']}"
        for t in tasks
        if t["status"] not in STORY_COMPLETION_TASK_STATUSES
    ]
    return (len(blocking) == 0, blocking)


def can_mark_project_done(conn: sqlite3.Connection, project_id: int) -> tuple[bool, list[str]]:
    stories = conn.execute(
        "SELECT id, title, status FROM user_stories WHERE project_id = ?", (project_id,)
    ).fetchall()
    blocking = [
        f"Story #{s['id']} ({s['title']}) is {s['status']}"
        for s in stories
        if s["status"] != "Done"
    ]
    return (len(blocking) == 0, blocking)


_db_ready = False
_db_lock = threading.Lock()


def ensure_db_initialized() -> None:
    global _db_ready
    if _db_ready:
        return
    with _db_lock:
        if _db_ready:
            return
        db_dir = os.path.dirname(os.path.abspath(DATABASE_PATH))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        init_db()
        _db_ready = True


def get_db_connection() -> sqlite3.Connection:
    db_dir = os.path.dirname(os.path.abspath(DATABASE_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    db_dir = os.path.dirname(os.path.abspath(DATABASE_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    with sqlite3.connect(DATABASE_PATH, timeout=10.0) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                owner TEXT NOT NULL DEFAULT 'Team Lead',
                status TEXT NOT NULL DEFAULT 'Active',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_stories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Backlog',
                priority TEXT NOT NULL DEFAULT 'Medium',
                story_points INTEGER NOT NULL DEFAULT 3,
                assignee TEXT NOT NULL DEFAULT 'Unassigned',
                position INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Todo',
                priority TEXT NOT NULL DEFAULT 'Medium',
                assignee TEXT NOT NULL DEFAULT 'Unassigned',
                position INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (story_id) REFERENCES user_stories(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_type TEXT NOT NULL CHECK(entity_type IN ('project', 'story', 'task')),
                entity_id INTEGER NOT NULL,
                author TEXT NOT NULL DEFAULT 'Team Member',
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_stories_project ON user_stories(project_id, position);
            CREATE INDEX IF NOT EXISTS idx_tasks_story ON tasks(story_id, position);
            CREATE INDEX IF NOT EXISTS idx_comments_entity ON comments(entity_type, entity_id, id);
            """
        )
        count = conn.execute("SELECT COUNT(*) AS cnt FROM projects").fetchone()["cnt"]
        if count == 0:
            now = utc_now()
            cur = conn.execute(
                "INSERT INTO projects (name, description, owner, status, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    "Core Platform v1",
                    "Internal agile workspace for small product & engineering team.",
                    "Aarav",
                    "Active",
                    now,
                ),
            )
            project_id = cur.lastrowid

            s1 = conn.execute(
                """INSERT INTO user_stories
                   (project_id, title, description, status, priority, story_points, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project_id,
                    "As a team member, I can organize stories and tasks hierarchically",
                    "Supports Project -> User Story -> Task hierarchy across dedicated views.",
                    "In Progress",
                    "High",
                    5,
                    "Meera",
                    0,
                    now,
                ),
            ).lastrowid

            s2 = conn.execute(
                """INSERT INTO user_stories
                   (project_id, title, description, status, priority, story_points, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project_id,
                    "As a lead, I can generate sprint burndown reports",
                    "Runs in background with retry handling and renders a burndown line chart.",
                    "Backlog",
                    "Medium",
                    3,
                    "Rohan",
                    1,
                    now,
                ),
            ).lastrowid

            t1 = conn.execute(
                """INSERT INTO tasks
                   (story_id, title, description, status, priority, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (s1, "Design SQLite schema with foreign keys", "Cascade deletes across hierarchy.", "Done", "High", "Meera", 0, now),
            ).lastrowid

            conn.executemany(
                """INSERT INTO tasks
                   (story_id, title, description, status, priority, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (s1, "Build REST endpoints for stories & tasks", "Validate statuses and priorities.", "In Progress", "High", "Aarav", 1, now),
                    (s2, "Implement retry loop in background worker", "Handle transient failures up to 3 attempts.", "Todo", "Medium", "Rohan", 0, now),
                ],
            )

            conn.executemany(
                """INSERT INTO comments (entity_type, entity_id, author, body, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                [
                    ("project", project_id, "Aarav", "Sprint 1 scope locked with Core Platform v1 deliverables.", now),
                    ("story", s1, "Meera", "Hierarchy navigation and task status rules verified across views.", now),
                    ("task", t1, "Meera", "Foreign keys and cascade constraints tested on SQLite.", now),
                ],
            )
        conn.commit()


def run_report_job(job_id: str, project_id: int | None, simulate_failure: bool = False) -> None:
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        with jobs_lock:
            jobs_store[job_id]["status"] = "retrying" if attempt > 1 else "running"
            jobs_store[job_id]["attempts"] = attempt
            jobs_store[job_id]["updated_at"] = utc_now()

        try:
            time.sleep(1.0)
            if simulate_failure and attempt < max_attempts:
                raise RuntimeError("Transient burndown aggregator timeout")

            with get_db_connection() as conn:
                if project_id is not None:
                    projects = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchall()
                    if not projects:
                        raise ValueError(f"Project {project_id} not found")
                else:
                    projects = conn.execute("SELECT * FROM projects ORDER BY id ASC").fetchall()

                report_sections = []
                total_points_all = 0
                completed_points_all = 0
                story_timeline = []

                for p in projects:
                    stories = conn.execute(
                        "SELECT * FROM user_stories WHERE project_id = ? ORDER BY position ASC, id ASC",
                        (p["id"],),
                    ).fetchall()
                    story_summaries = []
                    total_tasks = 0
                    done_tasks = 0
                    proj_total_pts = 0
                    proj_done_pts = 0

                    for s in stories:
                        tasks = conn.execute(
                            "SELECT * FROM tasks WHERE story_id = ? ORDER BY position ASC, id ASC",
                            (s["id"],),
                        ).fetchall()
                        s_done = sum(1 for t in tasks if t["status"] in STORY_COMPLETION_TASK_STATUSES)
                        total_tasks += len(tasks)
                        done_tasks += s_done
                        pts = int(s["story_points"] or 0)
                        proj_total_pts += pts
                        if s["status"] == "Done":
                            proj_done_pts += pts
                        elif len(tasks) > 0:
                            proj_done_pts += round(pts * (s_done / len(tasks)), 1)

                        story_timeline.append({
                            "label": f"S#{s['id']}",
                            "title": s["title"],
                            "points": pts,
                            "completed_points": pts if s["status"] == "Done" else (round(pts * (s_done / len(tasks)), 1) if len(tasks) else 0),
                            "status": s["status"],
                        })

                        story_summaries.append(
                            {
                                "id": s["id"],
                                "title": s["title"],
                                "status": s["status"],
                                "priority": s["priority"],
                                "story_points": s["story_points"],
                                "assignee": s["assignee"],
                                "tasks_done": s_done,
                                "tasks_total": len(tasks),
                            }
                        )

                    total_points_all += proj_total_pts
                    completed_points_all += proj_done_pts

                    report_sections.append(
                        {
                            "project_id": p["id"],
                            "project_name": p["name"],
                            "project_status": p["status"],
                            "owner": p["owner"],
                            "story_count": len(stories),
                            "task_count": total_tasks,
                            "tasks_completed": done_tasks,
                            "total_story_points": proj_total_pts,
                            "completed_story_points": round(proj_done_pts, 1),
                            "remaining_story_points": round(max(0.0, proj_total_pts - proj_done_pts), 1),
                            "completion_pct": round((done_tasks / total_tasks) * 100, 1) if total_tasks else 0.0,
                            "stories": story_summaries,
                        }
                    )

                steps = max(len(story_timeline), 1)
                labels = ["Sprint Start"] + [item["label"] for item in story_timeline]
                ideal_series = []
                actual_series = []
                cumulative_burned = 0.0
                for idx in range(steps + 1):
                    ideal_val = round(total_points_all * (1 - idx / steps), 1)
                    ideal_series.append(max(0.0, ideal_val))
                    if idx == 0:
                        actual_series.append(round(float(total_points_all), 1))
                    elif idx - 1 < len(story_timeline):
                        cumulative_burned += story_timeline[idx - 1]["completed_points"]
                        actual_series.append(round(max(0.0, total_points_all - cumulative_burned), 1))
                    else:
                        actual_series.append(round(max(0.0, total_points_all - completed_points_all), 1))

            with jobs_lock:
                jobs_store[job_id]["status"] = "completed"
                jobs_store[job_id]["result"] = {
                    "generated_at": utc_now(),
                    "total_story_points": total_points_all,
                    "remaining_story_points": round(max(0.0, total_points_all - completed_points_all), 1),
                    "burndown": {
                        "labels": labels,
                        "ideal": ideal_series,
                        "actual": actual_series,
                    },
                    "projects": report_sections,
                }
                jobs_store[job_id]["updated_at"] = utc_now()
            return

        except Exception as exc:
            with jobs_lock:
                jobs_store[job_id]["last_error"] = str(exc)
                jobs_store[job_id]["updated_at"] = utc_now()
            if attempt == max_attempts:
                with jobs_lock:
                    jobs_store[job_id]["status"] = "failed"
                return
            time.sleep(0.5 * attempt)


def parse_json_body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Request body must be valid JSON")
    return data


def entity_exists(conn: sqlite3.Connection, entity_type: str, entity_id: int) -> bool:
    table_map = {
        "project": "projects",
        "story": "user_stories",
        "task": "tasks",
    }
    table = table_map.get(entity_type)
    if not table:
        return False
    row = conn.execute(f"SELECT id FROM {table} WHERE id = ?", (entity_id,)).fetchone()
    return row is not None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/projects/<int:project_id>")
def project_detail_page(project_id: int):
    return render_template("project_detail.html", project_id=project_id)


@app.route("/stories/<int:story_id>")
def story_detail_page(story_id: int):
    return render_template("story_detail.html", story_id=story_id)


@app.route("/tasks/<int:task_id>")
def task_detail_page(task_id: int):
    return render_template("task_detail.html", task_id=task_id)


@app.before_request
def _ensure_db_before_request():
    if request.path.startswith("/api/"):
        ensure_db_initialized()


@app.errorhandler(Exception)
def handle_api_exception(exc):
    if request.path.startswith("/api/"):
        from werkzeug.exceptions import HTTPException
        if isinstance(exc, HTTPException):
            return jsonify({"error": exc.description}), exc.code
        return jsonify({"error": f"Internal server error: {exc}"}), 500
    raise exc


@app.route("/api/health", methods=["GET"])
def health():
    ensure_db_initialized()
    return jsonify({"status": "ok", "timestamp": utc_now()})


@app.route("/api/comments", methods=["GET"])
def list_comments():
    entity_type = (request.args.get("entity_type") or "").strip().lower()
    raw_entity_id = (request.args.get("entity_id") or "").strip()
    if entity_type not in ALLOWED_COMMENT_ENTITIES or not raw_entity_id.isdigit():
        return jsonify({"error": "Valid entity_type (project, story, task) and numeric entity_id are required"}), 400
    entity_id = int(raw_entity_id)

    with get_db_connection() as conn:
        if not entity_exists(conn, entity_type, entity_id):
            return jsonify({"error": f"{entity_type.capitalize()} not found"}), 404
        rows = conn.execute(
            """SELECT * FROM comments
               WHERE entity_type = ? AND entity_id = ?
               ORDER BY id DESC""",
            (entity_type, entity_id),
        ).fetchall()
    return jsonify({"comments": [dict(r) for r in rows]})


@app.route("/api/comments", methods=["POST"])
def create_comment():
    try:
        data = parse_json_body()
        entity_type = (data.get("entity_type") or "").strip().lower()
        raw_entity_id = data.get("entity_id")
        body = (data.get("body") or "").strip()
        author = (data.get("author") or "Team Member").strip() or "Team Member"

        if entity_type not in ALLOWED_COMMENT_ENTITIES:
            return jsonify({"error": "entity_type must be one of: project, story, task"}), 400
        if isinstance(raw_entity_id, bool) or raw_entity_id is None:
            return jsonify({"error": "Valid entity_id is required"}), 400
        try:
            entity_id = int(raw_entity_id)
        except (ValueError, TypeError):
            return jsonify({"error": "Valid entity_id is required"}), 400
        if entity_id < 1:
            return jsonify({"error": "Valid entity_id is required"}), 400
        if not body:
            return jsonify({"error": "Comment text is required"}), 400

        with get_db_connection() as conn:
            if not entity_exists(conn, entity_type, entity_id):
                return jsonify({"error": f"Parent {entity_type} not found"}), 404
            cur = conn.execute(
                """INSERT INTO comments (entity_type, entity_id, author, body, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (entity_type, entity_id, author, body, utc_now()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM comments WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify({"comment": dict(row)}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/comments/<int:comment_id>", methods=["DELETE"])
def delete_comment(comment_id: int):
    with get_db_connection() as conn:
        cur = conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "Comment not found"}), 404
    return jsonify({"deleted": True, "id": comment_id})


@app.route("/api/projects", methods=["GET"])
def list_projects():
    with get_db_connection() as conn:
        rows = conn.execute(
            """SELECT p.*,
                      (SELECT COUNT(*) FROM user_stories s WHERE s.project_id = p.id) AS story_count,
                      (SELECT COUNT(*) FROM tasks t
                       JOIN user_stories s ON t.story_id = s.id
                       WHERE s.project_id = p.id) AS task_count
               FROM projects p
               ORDER BY p.id ASC"""
        ).fetchall()
    return jsonify({"projects": [dict(r) for r in rows]})


@app.route("/api/projects", methods=["POST"])
def create_project():
    try:
        data = parse_json_body()
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "Project name is required"}), 400
        description = (data.get("description") or "").strip()
        owner = (data.get("owner") or "Team Lead").strip()
        status = (data.get("status") or "Active").strip()
        if status not in ALLOWED_PROJECT_STATUSES:
            return jsonify({"error": f"Invalid project status. Allowed: {sorted(ALLOWED_PROJECT_STATUSES)}"}), 400

        with get_db_connection() as conn:
            cur = conn.execute(
                """INSERT INTO projects (name, description, owner, status, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (name, description, owner, status, utc_now()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify({"project": dict(row)}), 201
    except sqlite3.IntegrityError:
        return jsonify({"error": "A project with this name already exists"}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/projects/<int:project_id>", methods=["PATCH"])
def update_project(project_id: int):
    try:
        data = parse_json_body()
        with get_db_connection() as conn:
            existing = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Project not found"}), 404

            name = data["name"].strip() if "name" in data else existing["name"]
            if not name:
                return jsonify({"error": "Project name cannot be empty"}), 400
            description = data["description"].strip() if "description" in data else existing["description"]
            owner = data["owner"].strip() if "owner" in data else existing["owner"]
            status = data["status"].strip() if "status" in data else existing["status"]

            if status not in ALLOWED_PROJECT_STATUSES:
                return jsonify({"error": f"Invalid project status. Allowed: {sorted(ALLOWED_PROJECT_STATUSES)}"}), 400

            if status == "Done":
                ok, blocking = can_mark_project_done(conn, project_id)
                if not ok:
                    return jsonify({
                        "error": "Project status can only be set to Done when all stories are Done",
                        "blocking_stories": blocking,
                    }), 400

            conn.execute(
                """UPDATE projects
                   SET name = ?, description = ?, owner = ?, status = ?
                   WHERE id = ?""",
                (name, description, owner, status, project_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return jsonify({"project": dict(updated)})
    except sqlite3.IntegrityError:
        return jsonify({"error": "Project name already in use"}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/projects/<int:project_id>", methods=["DELETE"])
def delete_project(project_id: int):
    with get_db_connection() as conn:
        existing = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not existing:
            return jsonify({"error": "Project not found"}), 404

        story_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM user_stories WHERE project_id = ?", (project_id,)
        ).fetchone()["cnt"]
        if story_count > 0:
            return jsonify({
                "error": f"Cannot delete project while it has {story_count} user stor{'y' if story_count == 1 else 'ies'}. Delete all stories first."
            }), 400

        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.execute("DELETE FROM comments WHERE entity_type = 'project' AND entity_id = ?", (project_id,))
        conn.commit()
    return jsonify({"deleted": True, "id": project_id})


@app.route("/api/stories", methods=["GET"])
def list_all_stories():
    status_filter = (request.args.get("status") or "").strip()
    project_id = (request.args.get("project_id") or "").strip()
    with get_db_connection() as conn:
        query = """
            SELECT s.*, p.name AS project_name,
                   (SELECT COUNT(*) FROM tasks t WHERE t.story_id = s.id) AS task_count
            FROM user_stories s
            JOIN projects p ON s.project_id = p.id
            WHERE 1=1
        """
        params: list = []
        if status_filter:
            query += " AND s.status = ?"
            params.append(status_filter)
        if project_id and project_id.isdigit():
            query += " AND s.project_id = ?"
            params.append(int(project_id))
        query += " ORDER BY s.project_id ASC, s.position ASC, s.id ASC"
        rows = conn.execute(query, params).fetchall()
    return jsonify({"stories": [dict(r) for r in rows]})


@app.route("/api/tasks", methods=["GET"])
def list_all_tasks():
    status_filter = (request.args.get("status") or "").strip()
    assignee_filter = (request.args.get("assignee") or "").strip()
    project_id = (request.args.get("project_id") or "").strip()
    with get_db_connection() as conn:
        query = """
            SELECT t.*, s.title AS story_title, s.project_id, p.name AS project_name
            FROM tasks t
            JOIN user_stories s ON t.story_id = s.id
            JOIN projects p ON s.project_id = p.id
            WHERE 1=1
        """
        params: list = []
        if status_filter:
            query += " AND t.status = ?"
            params.append(status_filter)
        if assignee_filter:
            query += " AND LOWER(t.assignee) LIKE ?"
            params.append(f"%{assignee_filter.lower()}%")
        if project_id and project_id.isdigit():
            query += " AND s.project_id = ?"
            params.append(int(project_id))
        query += " ORDER BY s.project_id ASC, t.story_id ASC, t.position ASC, t.id ASC"
        rows = conn.execute(query, params).fetchall()
    return jsonify({"tasks": [dict(r) for r in rows]})


@app.route("/api/projects/<int:project_id>/stories", methods=["GET"])
def list_project_stories(project_id: int):
    status_filter = request.args.get("status")
    with get_db_connection() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            return jsonify({"error": "Project not found"}), 404

        if status_filter:
            stories = conn.execute(
                """SELECT s.*,
                          (SELECT COUNT(*) FROM tasks t WHERE t.story_id = s.id) AS task_count
                   FROM user_stories s
                   WHERE s.project_id = ? AND s.status = ?
                   ORDER BY s.position ASC, s.id ASC""",
                (project_id, status_filter),
            ).fetchall()
        else:
            stories = conn.execute(
                """SELECT s.*,
                          (SELECT COUNT(*) FROM tasks t WHERE t.story_id = s.id) AS task_count
                   FROM user_stories s
                   WHERE s.project_id = ?
                   ORDER BY s.position ASC, s.id ASC""",
                (project_id,),
            ).fetchall()

    return jsonify({"project": dict(proj), "stories": [dict(s) for s in stories]})


@app.route("/api/stories", methods=["POST"])
def create_story():
    try:
        data = parse_json_body()
        project_id = data.get("project_id")
        title = (data.get("title") or "").strip()
        if not project_id or not title:
            return jsonify({"error": "project_id and title are required"}), 400

        status = data.get("status", "Backlog")
        priority = data.get("priority", "Medium")
        if status not in ALLOWED_STORY_STATUSES:
            return jsonify({"error": f"Invalid story status. Allowed: {sorted(ALLOWED_STORY_STATUSES)}"}), 400
        if priority not in ALLOWED_PRIORITIES:
            return jsonify({"error": f"Invalid priority. Allowed: {sorted(ALLOWED_PRIORITIES)}"}), 400

        raw_points = data.get("story_points", 1)
        story_points = parse_story_points(raw_points)

        description = (data.get("description") or "").strip()
        assignee = (data.get("assignee") or "Unassigned").strip()

        with get_db_connection() as conn:
            proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj:
                return jsonify({"error": "Parent project not found"}), 404

            max_pos = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS mp FROM user_stories WHERE project_id = ?",
                (project_id,),
            ).fetchone()["mp"]

            cur = conn.execute(
                """INSERT INTO user_stories
                   (project_id, title, description, status, priority, story_points, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (project_id, title, description, status, priority, story_points, assignee, max_pos + 1, utc_now()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM user_stories WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify({"story": dict(row)}), 201
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/stories/<int:story_id>", methods=["GET"])
def get_story_detail(story_id: int):
    with get_db_connection() as conn:
        story = conn.execute("SELECT * FROM user_stories WHERE id = ?", (story_id,)).fetchone()
        if not story:
            return jsonify({"error": "User story not found"}), 404
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (story["project_id"],)).fetchone()
        tasks = conn.execute(
            "SELECT * FROM tasks WHERE story_id = ? ORDER BY position ASC, id ASC", (story_id,)
        ).fetchall()
    return jsonify({
        "story": dict(story),
        "project": dict(project) if project else None,
        "tasks": [dict(t) for t in tasks],
    })


@app.route("/api/stories/<int:story_id>", methods=["PATCH"])
def update_story(story_id: int):
    try:
        data = parse_json_body()
        with get_db_connection() as conn:
            existing = conn.execute("SELECT * FROM user_stories WHERE id = ?", (story_id,)).fetchone()
            if not existing:
                return jsonify({"error": "User story not found"}), 404

            title = data["title"].strip() if "title" in data else existing["title"]
            if not title:
                return jsonify({"error": "Title cannot be empty"}), 400
            description = data["description"].strip() if "description" in data else existing["description"]
            status = data["status"] if "status" in data else existing["status"]
            priority = data["priority"] if "priority" in data else existing["priority"]
            assignee = data["assignee"].strip() if "assignee" in data else existing["assignee"]
            story_points = (
                parse_story_points(data["story_points"])
                if "story_points" in data
                else existing["story_points"]
            )
            position = int(data["position"]) if "position" in data else existing["position"]

            if status not in ALLOWED_STORY_STATUSES:
                return jsonify({"error": f"Invalid story status. Allowed: {sorted(ALLOWED_STORY_STATUSES)}"}), 400
            if priority not in ALLOWED_PRIORITIES:
                return jsonify({"error": f"Invalid priority. Allowed: {sorted(ALLOWED_PRIORITIES)}"}), 400

            if status == "Done":
                ok, blocking = can_mark_story_done(conn, story_id)
                if not ok:
                    return jsonify({
                        "error": "Story status can only be Done when all tasks are Done, Won't Do, or Duplicate",
                        "blocking_tasks": blocking,
                    }), 400

            conn.execute(
                """UPDATE user_stories
                   SET title = ?, description = ?, status = ?, priority = ?,
                       story_points = ?, assignee = ?, position = ?
                   WHERE id = ?""",
                (title, description, status, priority, story_points, assignee, position, story_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM user_stories WHERE id = ?", (story_id,)).fetchone()
        return jsonify({"story": dict(updated)})
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/stories/<int:story_id>", methods=["DELETE"])
def delete_story(story_id: int):
    with get_db_connection() as conn:
        existing = conn.execute("SELECT id FROM user_stories WHERE id = ?", (story_id,)).fetchone()
        if not existing:
            return jsonify({"error": "User story not found"}), 404

        task_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM tasks WHERE story_id = ?", (story_id,)
        ).fetchone()["cnt"]
        if task_count > 0:
            return jsonify({
                "error": f"Cannot delete story while it has {task_count} task{'s' if task_count != 1 else ''}. Delete all tasks first."
            }), 400

        conn.execute("DELETE FROM user_stories WHERE id = ?", (story_id,))
        conn.execute("DELETE FROM comments WHERE entity_type = 'story' AND entity_id = ?", (story_id,))
        conn.commit()
    return jsonify({"deleted": True, "id": story_id})


@app.route("/api/tasks", methods=["POST"])
def create_task():
    try:
        data = parse_json_body()
        story_id = data.get("story_id")
        title = (data.get("title") or "").strip()
        if not story_id or not title:
            return jsonify({"error": "story_id and title are required"}), 400

        status = data.get("status", "Todo")
        priority = data.get("priority", "Medium")
        if status not in ALLOWED_TASK_STATUSES:
            return jsonify({"error": f"Invalid task status. Allowed: {sorted(ALLOWED_TASK_STATUSES)}"}), 400
        if priority not in ALLOWED_PRIORITIES:
            return jsonify({"error": f"Invalid priority. Allowed: {sorted(ALLOWED_PRIORITIES)}"}), 400

        description = (data.get("description") or "").strip()
        assignee = (data.get("assignee") or "Unassigned").strip()

        with get_db_connection() as conn:
            story = conn.execute("SELECT id FROM user_stories WHERE id = ?", (story_id,)).fetchone()
            if not story:
                return jsonify({"error": "Parent user story not found"}), 404

            max_pos = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS mp FROM tasks WHERE story_id = ?",
                (story_id,),
            ).fetchone()["mp"]

            cur = conn.execute(
                """INSERT INTO tasks
                   (story_id, title, description, status, priority, assignee, position, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (story_id, title, description, status, priority, assignee, max_pos + 1, utc_now()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify({"task": dict(row)}), 201
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
def get_task_detail(task_id: int):
    with get_db_connection() as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            return jsonify({"error": "Task not found"}), 404
        story = conn.execute("SELECT * FROM user_stories WHERE id = ?", (task["story_id"],)).fetchone()
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (story["project_id"],)).fetchone() if story else None
    return jsonify({
        "task": dict(task),
        "story": dict(story) if story else None,
        "project": dict(project) if project else None,
    })


@app.route("/api/tasks/<int:task_id>", methods=["PATCH"])
def update_task(task_id: int):
    try:
        data = parse_json_body()
        with get_db_connection() as conn:
            existing = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not existing:
                return jsonify({"error": "Task not found"}), 404

            title = data["title"].strip() if "title" in data else existing["title"]
            if not title:
                return jsonify({"error": "Title cannot be empty"}), 400
            description = data["description"].strip() if "description" in data else existing["description"]
            status = data["status"] if "status" in data else existing["status"]
            priority = data["priority"] if "priority" in data else existing["priority"]
            assignee = data["assignee"].strip() if "assignee" in data else existing["assignee"]
            position = int(data["position"]) if "position" in data else existing["position"]
            story_id = int(data["story_id"]) if "story_id" in data else existing["story_id"]

            if status not in ALLOWED_TASK_STATUSES:
                return jsonify({"error": f"Invalid task status. Allowed: {sorted(ALLOWED_TASK_STATUSES)}"}), 400
            if priority not in ALLOWED_PRIORITIES:
                return jsonify({"error": f"Invalid priority. Allowed: {sorted(ALLOWED_PRIORITIES)}"}), 400

            conn.execute(
                """UPDATE tasks
                   SET story_id = ?, title = ?, description = ?, status = ?,
                       priority = ?, assignee = ?, position = ?
                   WHERE id = ?""",
                (story_id, title, description, status, priority, assignee, position, task_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return jsonify({"task": dict(updated)})
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
def delete_task(task_id: int):
    with get_db_connection() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        conn.execute("DELETE FROM comments WHERE entity_type = 'task' AND entity_id = ?", (task_id,))
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "Task not found"}), 404
    return jsonify({"deleted": True, "id": task_id})


@app.route("/api/reports/generate", methods=["POST"])
def trigger_report_generation():
    try:
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be valid JSON"}), 400

        project_id = data.get("project_id")
        if project_id is not None and str(project_id).strip() != "":
            project_id = int(project_id)
        else:
            project_id = None
        simulate_failure = bool(data.get("simulate_failure", False))

        job_id = str(uuid.uuid4())
        now = utc_now()
        job_record = {
            "job_id": job_id,
            "type": "burndown_chart_report",
            "status": "queued",
            "attempts": 0,
            "max_attempts": 3,
            "last_error": None,
            "result": None,
            "created_at": now,
            "updated_at": now,
        }
        with jobs_lock:
            jobs_store[job_id] = job_record

        executor.submit(run_report_job, job_id, project_id, simulate_failure)
        return jsonify({"job": job_record}), 202
    except (ValueError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/reports/jobs/<job_id>", methods=["GET"])
def get_report_job(job_id: str):
    with jobs_lock:
        job = jobs_store.get(job_id)
        if not job:
            return jsonify({"error": "Job not found"}), 404
        return jsonify({"job": dict(job)})


ensure_db_initialized()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
