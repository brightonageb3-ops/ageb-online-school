"""Private library, school identity cards, announcements and parent messages."""
from io import BytesIO
from datetime import datetime, timezone
import secrets
import qrcode
from qrcode.image.svg import SvgPathImage
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from parent_scope import selected_child
from pdf_reader import reader_response
from class_routing import CLASS_NAMES
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename
from sqlalchemy.exc import IntegrityError

SCHOOL_URL = "https://ageb-online-school.onrender.com"
LIBRARY_TYPES = {
    "textbook": "Textbook",
    "notes": "Lesson notes",
    "worksheet": "Worksheet",
    "revision": "Revision guide",
    "past-paper": "Past paper",
    "reference": "Reference material",
    "other": "Other PDF",
}
LIBRARY_PAGE_SIZE = 24


def install_school_hub(app, db, User, Classroom, roles_required):
    models=app.extensions["ageb_models"]
    Enrollment, ParentLink, Audit=(models[k] for k in ("Enrollment","ParentLink","Audit"))
    everyone=("admin","teacher","learner","parent")
    staff=("admin","teacher")

    class SchoolCard(db.Model):
        __tablename__="school_card"
        user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        token=db.Column(db.String(64),nullable=False,unique=True)
        issued_at=db.Column(db.DateTime,nullable=False)
        active=db.Column(db.Boolean,nullable=False,default=True)
        owner=db.relationship(User)

    class LibraryItem(db.Model):
        __tablename__="library_item"
        id=db.Column(db.Integer,primary_key=True)
        owner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        room_id=db.Column(db.Integer,db.ForeignKey("classroom.id"),index=True)
        title=db.Column(db.String(150),nullable=False)
        category=db.Column(db.String(60),nullable=False)
        description=db.Column(db.String(500),nullable=False)
        filename=db.Column(db.String(150),nullable=False)
        pdf=db.deferred(db.Column(db.LargeBinary,nullable=False))
        archived=db.Column(db.Boolean,nullable=False,default=False)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        room=db.relationship(Classroom)

    # Additive metadata: older library PDFs remain valid without a detail row.
    class LibraryDetails(db.Model):
        __tablename__ = "library_details"
        item_id = db.Column(db.Integer, db.ForeignKey("library_item.id", ondelete="CASCADE"), primary_key=True)
        resource_type = db.Column(db.String(20), nullable=False, default="other", index=True)
        topic = db.Column(db.String(120), nullable=False, default="")

    class LibrarySaved(db.Model):
        __tablename__ = "library_saved"
        user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        item_id = db.Column(db.Integer, db.ForeignKey("library_item.id", ondelete="CASCADE"), primary_key=True)
        created = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    class Announcement(db.Model):
        __tablename__="announcement"
        id=db.Column(db.Integer,primary_key=True)
        owner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        room_id=db.Column(db.Integer,db.ForeignKey("classroom.id"),index=True)
        audience=db.Column(db.String(12),nullable=False)
        title=db.Column(db.String(150),nullable=False)
        body=db.Column(db.Text,nullable=False)
        archived=db.Column(db.Boolean,nullable=False,default=False)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        room=db.relationship(Classroom)
        author=db.relationship(User)

    class ParentConversation(db.Model):
        __tablename__="parent_conversation"
        id=db.Column(db.Integer,primary_key=True)
        parent_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        learner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
        room_id=db.Column(db.Integer,db.ForeignKey("classroom.id"),nullable=False)
        updated=db.Column(db.DateTime,nullable=False)
        __table_args__=(db.UniqueConstraint("parent_id","learner_id","room_id"),)
        parent=db.relationship(User,foreign_keys=[parent_id])
        learner=db.relationship(User,foreign_keys=[learner_id])
        room=db.relationship(Classroom)

    class ParentMessage(db.Model):
        __tablename__="parent_message"
        id=db.Column(db.Integer,primary_key=True)
        conversation_id=db.Column(db.Integer,db.ForeignKey("parent_conversation.id"),nullable=False,index=True)
        author_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        text=db.Column(db.Text,nullable=False)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        author=db.relationship(User)

    models.update(SchoolCard=SchoolCard,LibraryItem=LibraryItem,LibraryDetails=LibraryDetails,LibrarySaved=LibrarySaved,Announcement=Announcement,
                  ParentConversation=ParentConversation,ParentMessage=ParentMessage)

    def now(): return datetime.now(timezone.utc).replace(tzinfo=None)
    def log(message): db.session.add(Audit(actor_id=current_user.id,action=message))
    def value(name,maximum,required=True):
        v=request.form.get(name,"").strip()
        if len(v)>maximum or (required and not v):
            abort(400,description=f"Enter a valid {name.replace('_',' ')}.")
        return v
    def allowed_user(uid,role=None):
        u=db.get_or_404(User,uid)
        if not u.active or not u.approved or (role and u.role!=role): abort(404)
        return u
    def staff_owns(room):
        return current_user.role=="admin" or (current_user.role=="teacher" and room and room.created_by_id==current_user.id)
    def scope_rooms():
        role=current_user.role
        q=Classroom.query
        if role=="teacher":
            q=q.filter_by(created_by_id=current_user.id)
        elif role=="learner":
            q=q.join(Enrollment).filter(Enrollment.learner_id==current_user.id)
        elif role=="parent":
            q=(q.join(Enrollment).join(User,Enrollment.learner_id==User.id)
               .join(ParentLink,ParentLink.learner_id==User.id)
               .filter(ParentLink.parent_id==current_user.id,User.role=="learner",User.active.is_(True),User.approved.is_(True)))
        return q.distinct().order_by(Classroom.name).all()
    def writable_room():
        raw=request.form.get("room_id","")
        if raw in ("","school") and current_user.role=="admin": return None
        if not raw.isdigit(): abort(400,description="Select a classroom.")
        room=db.get_or_404(Classroom,int(raw))
        if not staff_owns(room): abort(403)
        return room
    def can_read_card(owner):
        if current_user.role=="admin" or current_user.id==owner.id: return True
        if owner.role!="learner": return False
        if current_user.role=="parent":
            return db.session.get(ParentLink,(current_user.id,owner.id)) is not None
        if current_user.role=="teacher":
            return bool(Enrollment.query.join(Classroom).filter(Enrollment.learner_id==owner.id,Classroom.created_by_id==current_user.id).first())
        return False
    def card_owner(uid):
        owner=allowed_user(uid)
        if not can_read_card(owner): abort(403)
        return owner
    def card_manager(uid):
        if current_user.id!=uid and current_user.role!="admin": abort(403)
    def active_card(token):
        c=SchoolCard.query.filter_by(token=token,active=True).first_or_404()
        if not c.owner.active or not c.owner.approved: abort(404)
        if not can_read_card(c.owner): abort(403)
        return c
    @app.get("/school-id")
    @roles_required(*everyone)
    def my_school_card():
        return redirect(url_for("school_card",uid=current_user.id))
    @app.get("/school-id/<int:uid>")
    @roles_required(*everyone)
    def school_card(uid):
        owner=card_owner(uid)
        card=db.session.get(SchoolCard,uid)
        manage=current_user.id==uid or current_user.role=="admin"
        return render_template("school_card.html",owner=owner,card=card if card and card.active else None,manage=manage,revoked=bool(card and not card.active))
    @app.post("/school-id/<int:uid>/issue")
    @roles_required(*everyone)
    def issue_school_card(uid):
        card_manager(uid)
        owner=allowed_user(uid)
        # Serialize issuing/revoking an identity card.
        User.query.filter_by(id=uid).with_for_update().first_or_404()
        row=db.session.get(SchoolCard,uid)
        if row is not None and not row.active and current_user.role!="admin":
            abort(403,description="The school must reissue a revoked card.")
        if row and row.active and current_user.role!="admin":
            return redirect(url_for("school_card",uid=uid))
        if row:
            row.token=secrets.token_urlsafe(32);row.issued_at=now();row.active=True
        else:
            db.session.add(SchoolCard(user_id=owner.id,token=secrets.token_urlsafe(32),issued_at=now(),active=True))
        log(f"Issued or replaced school ID for account {uid}")
        db.session.commit()
        flash("School identity card issued. Older QR codes are no longer valid.","success")
        return redirect(url_for("school_card",uid=uid))
    @app.post("/school-id/<int:uid>/revoke")
    @roles_required("admin")
    def revoke_school_card(uid):
        User.query.filter_by(id=uid).with_for_update().first_or_404()
        row=db.get_or_404(SchoolCard,uid);row.active=False
        log(f"Revoked school ID for account {uid}");db.session.commit()
        flash("Identity card revoked.","success")
        return redirect(url_for("admin_users"))
    @app.get("/school-id/qr/<token>")
    @roles_required(*everyone)
    def school_card_qr(token):
        active_card(token)
        link=SCHOOL_URL+url_for("verify_school_card",token=token)
        qr=qrcode.make(link,image_factory=SvgPathImage,box_size=8,border=4)
        output=BytesIO();qr.save(output);output.seek(0)
        return send_file(output,mimetype="image/svg+xml",max_age=0)
    @app.get("/school-id/verify/<token>")
    @roles_required(*everyone)
    def verify_school_card(token):
        card=active_card(token)
        return render_template("verify_school_card.html",card=card)

    def library_access(item):
        if item.archived: abort(404)
        if current_user.role=="admin": return
        if item.room_id is None: return
        if current_user.role=="teacher" and staff_owns(item.room): return
        if current_user.role=="learner" and db.session.get(Enrollment,(item.room_id,current_user.id)): return
        abort(403)

    def library_manager(iid, lock=False):
        q=LibraryItem.query.filter_by(id=iid)
        if lock: q=q.with_for_update()
        item=q.first_or_404()
        if not staff_owns(item.room): abort(403)
        return item

    def library_metadata():
        kind=request.form.get("resource_type", "other")
        if kind not in LIBRARY_TYPES: abort(400,description="Choose a valid resource type.")
        return kind,value("topic",120,False)

    @app.get("/library")
    @roles_required("admin","teacher","learner")
    def school_library():
        rooms=scope_rooms()
        ids=[r.id for r in rooms]
        manage=current_user.role in staff
        view=request.args.get("view","catalog")
        if view not in ("catalog","saved","archived"): abort(400)
        if view=="archived" and not manage: abort(403)
        q=LibraryItem.query.filter_by(archived=view=="archived")
        if current_user.role!="admin":
            # Teachers may read shared resources, but cannot manage school-wide archives.
            if view=="archived": q=q.filter(LibraryItem.room_id.in_(ids))
            else: q=q.filter(db.or_(LibraryItem.room_id.is_(None),LibraryItem.room_id.in_(ids)))
        if view=="saved":
            q=q.filter(LibraryItem.id.in_(db.session.query(LibrarySaved.item_id).filter_by(user_id=current_user.id)))
        # Every facet and result is derived only from the permitted rows.
        categories=[c for (c,) in q.with_entities(LibraryItem.category).distinct().order_by(LibraryItem.category).all()]
        RoomClass=models["RoomClass"]
        grades={r.room_id:r.grade for r in RoomClass.query.filter(RoomClass.room_id.in_(ids)).all()}
        class_options=[(code,label) for code,label in CLASS_NAMES.items() if code in grades.values()]
        q=q.outerjoin(LibraryDetails,LibraryDetails.item_id==LibraryItem.id).outerjoin(Classroom,Classroom.id==LibraryItem.room_id).outerjoin(RoomClass,RoomClass.room_id==LibraryItem.room_id)
        search=request.args.get("q","").strip()[:100]
        selected_room=request.args.get("room","")
        selected_category=request.args.get("category","")[:60]
        selected_type=request.args.get("type","")
        selected_class=request.args.get("grade","")
        sort=request.args.get("sort","newest")
        if selected_room=="school":
            q=q.filter(LibraryItem.room_id.is_(None))
        elif selected_room:
            if not selected_room.isascii() or not selected_room.isdigit() or len(selected_room)>10: abort(400)
            rid=int(selected_room)
            if rid not in ids: abort(403)
            q=q.filter(LibraryItem.room_id==rid)
        if selected_category: q=q.filter(LibraryItem.category==selected_category)
        if selected_type:
            if selected_type not in LIBRARY_TYPES: abort(400)
            if selected_type=="other":
                q=q.filter(db.or_(LibraryDetails.item_id.is_(None),LibraryDetails.resource_type=="other"))
            else: q=q.filter(LibraryDetails.resource_type==selected_type)
        if selected_class:
            if selected_class not in CLASS_NAMES: abort(400)
            q=q.filter(RoomClass.grade==selected_class)
        if search:
            # Treat user input as literal text, not a wildcard pattern.
            pattern="%"+search.replace("!","!!").replace("%","!%").replace("_","!_")+"%"
            q=q.filter(db.or_(*(column.ilike(pattern,escape="!") for column in
                (LibraryItem.title,LibraryItem.category,LibraryItem.description,LibraryDetails.topic,Classroom.subject,Classroom.name))))
        if sort=="title": q=q.order_by(db.func.lower(LibraryItem.title),LibraryItem.id)
        elif sort=="newest": q=q.order_by(LibraryItem.created.desc(),LibraryItem.id.desc())
        else: abort(400)
        page_raw=request.args.get("page","1")
        if not page_raw.isascii() or not page_raw.isdigit() or len(page_raw)>6 or int(page_raw)<1: abort(400)
        # Don't load the deferred PDF blob while browsing; fetch it only for download.
        page=q.options(joinedload(LibraryItem.room)).paginate(page=int(page_raw),per_page=LIBRARY_PAGE_SIZE,error_out=False)
        if page.page>max(1,page.pages): abort(404)
        item_ids=[item.id for item in page.items]
        details={d.item_id:d for d in LibraryDetails.query.filter(LibraryDetails.item_id.in_(item_ids)).all()}
        saved={r.item_id for r in LibrarySaved.query.filter(LibrarySaved.user_id==current_user.id,LibrarySaved.item_id.in_(item_ids)).all()}
        filter_args=dict(view=view,q=search,room=selected_room,category=selected_category,type=selected_type,grade=selected_class,sort=sort)
        return render_template("school_library.html",items=page.items,pagination=page,rooms=rooms,search=search,manage=manage,categories=categories,selected_room=selected_room,selected_category=selected_category,selected_type=selected_type,selected_class=selected_class,sort=sort,view=view,details=details,saved=saved,types=LIBRARY_TYPES,grades=grades,class_options=class_options,class_names=CLASS_NAMES,filter_args=filter_args)

    @app.post("/library/publish")
    @roles_required(*staff)
    def publish_library():
        room=writable_room()
        upload=request.files.get("pdf")
        if not upload or not upload.filename or request.form.get("authorised")!="yes":
            abort(400,description="Select a PDF and confirm permission to share it.")
        safe=secure_filename(upload.filename)
        data=upload.read(5*1024*1024+1)
        if not safe.lower().endswith(".pdf") or not data.startswith(b"%PDF-") or len(data)>5*1024*1024:
            abort(400,description="Upload a PDF up to 5 MB.")
        kind,topic=library_metadata()
        item=LibraryItem(owner_id=current_user.id,room_id=room.id if room else None,
                         title=value("title",150),category=value("category",60),
                         description=value("description",500,False),filename=safe[:-4][:140]+".pdf",pdf=data)
        db.session.add(item);db.session.flush()
        db.session.add(LibraryDetails(item_id=item.id,resource_type=kind,topic=topic))
        log(f"Published library item {item.id}");db.session.commit()
        flash("Library material published.","success")
        return redirect(url_for("school_library"))

    @app.get("/library/<int:iid>/download")
    @roles_required("admin","teacher","learner")
    def library_download(iid):
        row=db.get_or_404(LibraryItem,iid);library_access(row)
        response=send_file(BytesIO(row.pdf),mimetype="application/pdf",as_attachment=True,download_name=row.filename,max_age=0)
        response.headers["Cache-Control"]="private, no-store"
        return response

    @app.get("/library/<int:iid>/read")
    @roles_required("admin","teacher","learner")
    def library_read(iid):
        row=db.get_or_404(LibraryItem,iid);library_access(row)
        return reader_response(row.title, row.pdf, url_for("school_library"),
                               url_for("library_download",iid=iid),url_for("library_inline",iid=iid),
                               url_for("library_read",iid=iid))

    @app.get("/library/<int:iid>/original")
    @roles_required("admin","teacher","learner")
    def library_inline(iid):
        row=db.get_or_404(LibraryItem,iid);library_access(row)
        return send_file(BytesIO(row.pdf),mimetype="application/pdf",as_attachment=False,
                         download_name=row.filename,max_age=0)

    @app.route("/library/<int:iid>/edit",methods=["GET","POST"])
    @roles_required(*staff)
    def edit_library(iid):
        item=library_manager(iid,lock=request.method=="POST")
        detail=db.session.get(LibraryDetails,iid)
        if request.method=="POST":
            kind,topic=library_metadata()
            item.title=value("title",150)
            item.category=value("category",60)
            item.description=value("description",500,False)
            # Do not let editing widen the original classroom audience or replace the file.
            if detail is None:
                detail=LibraryDetails(item_id=iid);db.session.add(detail)
            detail.resource_type,detail.topic=kind,topic
            log(f"Edited library item {iid}");db.session.commit()
            flash("Resource details updated. PDF and audience are unchanged.","success")
            return redirect(url_for("school_library",view="archived" if item.archived else "catalog"))
        return render_template("library_edit.html",item=item,detail=detail,types=LIBRARY_TYPES)

    @app.post("/library/<int:iid>/archive")
    @roles_required(*staff)
    def archive_library(iid):
        row=library_manager(iid,lock=True)
        if not row.archived:
            row.archived=True;log(f"Archived library item {iid}");db.session.commit()
        flash("Material archived; learners can no longer download it.","success")
        return redirect(url_for("school_library"))

    @app.post("/library/<int:iid>/restore")
    @roles_required(*staff)
    def restore_library(iid):
        row=library_manager(iid,lock=True)
        if request.form.get("confirm")!="yes": abort(400,description="Confirm permission to publish again.")
        if row.archived:
            row.archived=False;log(f"Restored library item {iid}");db.session.commit()
        flash("Resource restored to its original audience.","success")
        return redirect(url_for("school_library",view="archived"))

    @app.post("/library/<int:iid>/save")
    @roles_required("admin","teacher","learner")
    def save_library(iid):
        row=LibraryItem.query.filter_by(id=iid).with_for_update().first_or_404()
        library_access(row)
        action=request.form.get("action")
        if action not in ("save","remove"): abort(400)
        existing=db.session.get(LibrarySaved,(current_user.id,iid))
        if action=="save" and existing is None:
            db.session.add(LibrarySaved(user_id=current_user.id,item_id=iid))
        elif action=="remove" and existing is not None:
            db.session.delete(existing)
        try: db.session.commit()
        except IntegrityError:
            db.session.rollback()
            abort(400,description="Your reading list changed. Refresh and try again.")
        flash("Saved to your reading list." if action=="save" else "Removed from your reading list.","success")
        return redirect(url_for("school_library",view="saved" if request.form.get("view")=="saved" else "catalog"))

    def post_visible(row,ids):
        if row.archived: return False
        if current_user.role=="admin": return True
        if row.room_id is not None and row.room_id not in ids: return False
        if current_user.role=="teacher" and row.room_id is not None: return True
        return row.audience in ("all",current_user.role)
    @app.get("/announcements")
    @roles_required(*everyone)
    def announcements():
        children, child = selected_child(User, ParentLink)
        rooms = (Classroom.query.join(Enrollment).filter(Enrollment.learner_id == child.id)
                 .order_by(Classroom.name).all() if child else scope_rooms())
        ids=[r.id for r in rooms]
        q=Announcement.query.filter_by(archived=False)
        if current_user.role!="admin":
            q=q.filter(db.or_(Announcement.room_id.is_(None),Announcement.room_id.in_(ids)))
            if current_user.role=="teacher":
                q=q.filter(db.or_(Announcement.room_id.is_not(None),Announcement.audience.in_(("all","teacher"))))
            else: q=q.filter(Announcement.audience.in_(("all",current_user.role)))
        rows=[r for r in q.order_by(Announcement.created.desc(),Announcement.id.desc()).limit(200).all() if post_visible(r,ids)]
        return render_template("announcements.html",rows=rows,rooms=rooms,manage=current_user.role in staff, children=children, child=child)
    @app.post("/announcements/publish")
    @roles_required(*staff)
    def publish_announcement():
        room=writable_room();audience=request.form.get("audience","")
        allowed=("all","learner","parent","teacher") if current_user.role=="admin" else ("all","learner","parent")
        if audience not in allowed: abort(400,description="Choose a valid audience.")
        db.session.add(Announcement(owner_id=current_user.id,room_id=room.id if room else None,
                                   audience=audience,title=value("title",150),body=value("body",4000)))
        log("Published school announcement");db.session.commit()
        flash("Announcement published to the selected audience.","success")
        return redirect(url_for("announcements"))
    @app.post("/announcements/<int:iid>/archive")
    @roles_required(*staff)
    def archive_announcement(iid):
        row=db.get_or_404(Announcement,iid)
        if not staff_owns(row.room): abort(403)
        row.archived=True;log(f"Archived announcement {iid}");db.session.commit()
        return redirect(url_for("announcements"))

    def context_valid(parent,learner,room):
        return bool(parent and learner and room and parent.active and parent.approved and parent.role=="parent"
                    and learner.active and learner.approved and learner.role=="learner"
                    and db.session.get(ParentLink,(parent.id,learner.id))
                    and db.session.get(Enrollment,(room.id,learner.id)))
    def can_read_thread(thread):
        if current_user.role=="admin": return True
        if not context_valid(thread.parent,thread.learner,thread.room): return False
        return (current_user.role=="parent" and thread.parent_id==current_user.id) or (
            current_user.role=="teacher" and thread.room.created_by_id==current_user.id)
    def choices(uid=None):
        q=(db.session.query(ParentLink,Enrollment,Classroom)
            .join(Enrollment,Enrollment.learner_id==ParentLink.learner_id)
            .join(Classroom,Classroom.id==Enrollment.room_id))
        if current_user.role=="parent": q=q.filter(ParentLink.parent_id==current_user.id)
        elif current_user.role=="teacher": q=q.filter(Classroom.created_by_id==current_user.id)
        if uid is not None: q=q.filter(ParentLink.learner_id==uid)
        return [(link,room) for link,enrol,room in q.order_by(Classroom.name).all()
                if context_valid(link.parent,link.learner,room)]
    @app.get("/parent-messages")
    @roles_required("admin","teacher","parent")
    def parent_messages():
        children, child = selected_child(User, ParentLink)
        q=ParentConversation.query
        if current_user.role=="parent": q=q.filter_by(parent_id=current_user.id)
        elif current_user.role=="teacher": q=q.join(Classroom).filter(Classroom.created_by_id==current_user.id)
        if child: q=q.filter(ParentConversation.learner_id==child.id)
        rows=[t for t in q.order_by(ParentConversation.updated.desc()).all() if can_read_thread(t)]
        return render_template("parent_messages.html",rows=rows,choices=choices(child.id if child else None),
                               children=children,child=child)
    @app.post("/parent-messages/start")
    @roles_required("admin","teacher","parent")
    def start_parent_message():
        try:
            pid,uid,rid=map(int,request.form.get("context","").split(":"))
        except ValueError: abort(400,description="Choose an approved parent and classroom.")
        parent=allowed_user(pid,"parent");learner=allowed_user(uid,"learner");room=db.get_or_404(Classroom,rid)
        if current_user.role=="parent":
            if pid!=current_user.id: abort(403)
        elif not staff_owns(room): abort(403)
        if not context_valid(parent,learner,room): abort(403)
        message=value("body",3000)
        # Lock the parent record to prevent duplicate conversations.
        User.query.filter_by(id=pid).with_for_update().first_or_404()
        t=ParentConversation.query.filter_by(parent_id=pid,learner_id=uid,room_id=rid).first()
        if t is None:
            t=ParentConversation(parent_id=pid,learner_id=uid,room_id=rid,updated=now());db.session.add(t);db.session.flush()
        t.updated=now()
        db.session.add(ParentMessage(conversation_id=t.id,author_id=current_user.id,text=message))
        db.session.commit()
        flash("Message sent to the school conversation.","success")
        return redirect(url_for("parent_thread",tid=t.id))
    @app.route("/parent-messages/<int:tid>",methods=["GET","POST"])
    @roles_required("admin","teacher","parent")
    def parent_thread(tid):
        thread=db.get_or_404(ParentConversation,tid)
        if not can_read_thread(thread): abort(403)
        may_reply=context_valid(thread.parent,thread.learner,thread.room)
        if request.method=="POST":
            if not may_reply: abort(403)
            db.session.add(ParentMessage(conversation_id=tid,author_id=current_user.id,text=value("body",3000)))
            thread.updated=now();db.session.commit()
            return redirect(url_for("parent_thread",tid=tid))
        rows=ParentMessage.query.filter_by(conversation_id=tid).order_by(ParentMessage.created,ParentMessage.id).all()
        return render_template("parent_thread.html",thread=thread,rows=rows,may_reply=may_reply)
