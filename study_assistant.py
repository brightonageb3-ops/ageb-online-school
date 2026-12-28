"""Private learner practice and staff-reviewed optional AI study guides.

Learner requests never leave the school. No individual practice records are saved.
Staff guides use fixed curriculum topics and the existing daily AI draft budget.
"""
from datetime import timedelta
from flask import abort, flash, render_template, request
from flask_login import current_user
from academic_planning import local_today
import stage18
from study_topics import LEVELS, TOPICS

def install_study_assistant(app, db, User, Classroom, roles_required):
    Enrollment = app.extensions["ageb_models"]["Enrollment"]

    @app.get("/learning-centre/study")
    @roles_required("admin", "teacher", "learner")
    def study_assistant():
        level = request.args.get("level", "")
        if level and level not in LEVELS:
            abort(400)
        groups = [(name, [(slug, t) for slug, t in TOPICS.items() if t["level"] == name])
                  for name in LEVELS if not level or level == name]
        rooms = Classroom.query
        if current_user.role == "learner":
            rooms = rooms.join(Enrollment, Enrollment.room_id == Classroom.id).filter(Enrollment.learner_id == current_user.id)
        elif current_user.role == "teacher":
            rooms = rooms.filter(Classroom.created_by_id == current_user.id)
        return render_template("study_assistant.html", levels=LEVELS, selected=level,
                               groups=groups, rooms=rooms.order_by(Classroom.name, Classroom.id).limit(200).all())

    @app.route("/learning-centre/study/<slug>", methods=["GET","POST"])
    @roles_required("admin", "teacher", "learner")
    def study_topic(slug):
        t = TOPICS.get(slug)
        if t is None:
            abort(404)
        results = None
        if request.method == "POST":
            results = []
            for i, question in enumerate(t["questions"]):
                raw = request.form.get(f"answer_{i}", "")
                if raw not in tuple(str(j) for j in range(len(question["options"]))):
                    abort(400, description="Choose one answer for each practice question.")
                selected = int(raw)
                results.append(dict(selected=selected, correct=selected == question["correct"]))
        return render_template("study_topic.html", topic=t, slug=slug, results=results,
                               score=sum(r["correct"] for r in results) if results is not None else None)

    @app.route("/classrooms/<int:rid>/study-guide", methods=["GET","POST"])
    @roles_required("admin","teacher")
    def study_guide(rid):
        room = db.get_or_404(Classroom, rid)
        if current_user.role != "admin" and room.created_by_id != current_user.id:
            abort(403)
        slug = request.form.get("topic") if request.method == "POST" else request.args.get("topic")
        t = TOPICS.get(slug) if slug else None
        if slug and t is None:
            abort(400, description="Choose a topic from the study assistant.")
        draft = None
        draft_kind = None
        if request.method == "POST":
            if t is None:
                abort(400, description="Choose a study topic.")
            mode = request.form.get("mode")
            if mode == "free":
                draft = t["explanation"] + "\n\nWorked example\n" + t["example"]
                draft += "\n\nPractice\n" + "\n".join(
                    f"{i+1}. {q['prompt']}\nAnswer: {q['options'][q['correct']]}. {q['reason']}"
                    for i, q in enumerate(t["questions"]))
                draft_kind = "Built-in study guide — review before publishing"
            elif mode == "ai":
                if not stage18.ai_configured() or request.form.get("confirm") != "yes":
                    abort(400, description="AI drafting requires school configuration and staff confirmation.")
                # Reuse the school-wide staff AI budget, including existing lesson-planning requests.
                if not app.extensions["ageb_rate_attempt"]("ai:school", local_today().isoformat(),
                       stage18.utc_now()+timedelta(days=2), cap=10):
                    flash("The school's daily AI draft limit has been reached. Use the built-in guide.", "warning")
                else:
                    try:
                        # The only input is from the built-in catalogue, never the learner or classroom.
                        draft = stage18.draft_from_ai(t["level"], "Simple topic explanation", t["title"])[:3000]
                        draft_kind = "AI draft — verify and edit before publishing"
                    except Exception:
                        app.logger.warning("Study guide AI request failed (details withheld).")
                        flash("The optional AI service is unavailable. Use the built-in guide.", "warning")
            else:
                abort(400)
        return render_template("study_guide.html", room=room, topics=TOPICS, levels=LEVELS,
                               selected=slug, topic=t, draft=draft, draft_kind=draft_kind,
                               ai_ready=stage18.ai_configured())
