"""School-defined grading bands. Disabled until explicitly approved by admin."""
import json
import re
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

DEFAULT_BANDS=[{"minimum":80,"label":"A"},{"minimum":70,"label":"B"},{"minimum":60,"label":"C"},{"minimum":50,"label":"D"},{"minimum":0,"label":"E"}]

def validate_bands(bands):
    if not isinstance(bands,list) or len(bands)!=5:
        raise ValueError("Enter all five grade bands.")
    previous=101
    labels=set()
    for row in bands:
        minimum=row["minimum"];label=row["label"]
        if not isinstance(minimum,int) or not 0<=minimum<previous or not re.fullmatch(r"[A-Za-z0-9+\-]{1,8}",label) or label.upper() in labels:
            raise ValueError("Use unique short grade labels and five strictly descending percentages from 100 to 0.")
        previous=minimum;labels.add(label.upper())
    if previous!=0:
        raise ValueError("The last grade must start at zero.")
    return bands

def grade_for(percent,bands):
    if percent is None or not bands:return None
    return next((row["label"] for row in bands if percent>=row["minimum"]),None)

def install_report_grades(app,db,roles_required):
    m=app.extensions["ageb_models"]
    class ReportGradeSettings(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        enabled=db.Column(db.Boolean,nullable=False,default=False)
        bands_json=db.Column(db.Text,nullable=False)
    m["ReportGradeSettings"]=ReportGradeSettings
    def current():
        row=db.session.get(ReportGradeSettings,1)
        if row is None or not row.enabled:return None
        try:return validate_bands(json.loads(row.bands_json))
        except (ValueError,TypeError,KeyError):return None
    app.extensions["ageb_report_grades"]=current
    @app.route("/admin/report-grades",methods=["GET","POST"])
    @roles_required("admin")
    def report_grades():
        row=db.session.get(ReportGradeSettings,1)
        if request.method=="POST":
            action=request.form.get("action")
            if action=="disable":
                if row:row.enabled=False
                db.session.add(m["Audit"](actor_id=current_user.id,action="Disabled internal report grades"))
                db.session.commit()
                flash("Reports will show released percentages only.","success")
                return redirect(url_for("report_grades"))
            if action!="enable" or request.form.get("confirm")!="yes":abort(400,description="Confirm this is the school's own internal grading scale.")
            try:
                bands=validate_bands([{"minimum":int(request.form.get(f"min{i}","")),"label":request.form.get(f"label{i}","").strip()} for i in range(5)])
            except (ValueError,TypeError,KeyError):
                abort(400,description="Enter unique grade labels, descending integer boundaries, and zero as the final minimum.")
            if not row:
                row=ReportGradeSettings(id=1,bands_json="[]",enabled=False);db.session.add(row)
            row.bands_json=json.dumps(bands);row.enabled=True
            db.session.add(m["Audit"](actor_id=current_user.id,action="Enabled/updated internal report grades: "+", ".join(f'{v["label"]}>={v["minimum"]}' for v in bands)))
            db.session.commit();flash("Internal grading scale saved. Date-filtered report cards now calculate grades from released marks.","success")
            return redirect(url_for("report_grades"))
        try:bands=validate_bands(json.loads(row.bands_json)) if row else DEFAULT_BANDS
        except (ValueError,TypeError,KeyError):bands=DEFAULT_BANDS
        return render_template("report_grades.html",bands=bands,enabled=bool(row and row.enabled))
