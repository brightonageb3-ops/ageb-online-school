"""Private profile photos and registered school badges.

Only bounded, re-encoded raster pixels are persisted. No names, filenames,
EXIF metadata or public learner image URLs are returned.
"""
from io import BytesIO
from datetime import datetime, timezone
import re

from flask import Response, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text


MAX_INPUT = 6 * 1024 * 1024
MAX_STORED = 64 * 1024
MAX_PIXELS = 20_000_000
TOTAL_IMAGE_BUDGET = 48 * 1024 * 1024


def read_image_upload(*names, logo=False):
    uploads = [f for n in names for f in request.files.getlist(n) if f and f.filename]
    if not uploads:
        return None
    if len(uploads) != 1:
        abort(400, description="Choose either an existing image or a new camera photo, not both.")
    raw = uploads[0].stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        abort(400, description="Choose a photo or logo of 6 MB or less.")
    try:
        with Image.open(BytesIO(raw)) as source:
            if (source.format not in ("JPEG", "PNG", "WEBP") or
                    not (0 < source.width <= 8192 and 0 < source.height <= 8192)
                    or source.width * source.height > MAX_PIXELS
                    or getattr(source, "n_frames", 1) != 1):
                raise ValueError("Unsupported image")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            # Rebuild from pixels; discard all source metadata and ancillary chunks.
            mode = "RGBA" if logo and ("A" in oriented.getbands() or "transparency" in oriented.info) else "RGB"
            pixels = oriented.convert(mode)
            pixels.info.clear()
            pixels.thumbnail((640, 640) if logo else (384, 384), Image.Resampling.LANCZOS)
            for quality in (85, 72, 58, 45):
                output = BytesIO()
                pixels.save(output, format="WEBP", quality=quality, method=3)
                if len(output.getvalue()) <= MAX_STORED:
                    return output.getvalue()
            pixels.thumbnail((256, 256), Image.Resampling.LANCZOS)
            output = BytesIO()
            pixels.save(output, format="WEBP", quality=55, method=3)
            if len(output.getvalue()) <= MAX_STORED:
                return output.getvalue()
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        pass
    abort(400, description="Upload a single valid JPEG, PNG or WebP image (up to 6 MB and 20 megapixels).")


def install_profile_images(app, db, User, roles_required):
    m = app.extensions["ageb_models"]
    School, Member, SchoolProfile = (m[k] for k in ("PartnerSchool", "PartnerMember", "Stage24SchoolProfile"))
    all_roles = ("admin", "teacher", "learner", "parent", "partner")

    class ProfilePhoto(db.Model):
        __tablename__ = "account_profile_photo"
        user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        image = db.deferred(db.Column(db.LargeBinary, nullable=False))

    m["ProfilePhoto"] = ProfilePhoto

    def reserve(size, old_size=0):
        if size <= old_size:
            return
        # Serialize growing uploads on PostgreSQL and count bytes without
        # loading binary blobs. This is a free-tier storage budget, not a login limit.
        if db.engine.dialect.name == "postgresql":
            db.session.execute(text("SELECT pg_advisory_xact_lock(20261231, 2401)"))
        total = sum(db.session.query(db.func.coalesce(db.func.sum(db.func.length(column)), 0)).scalar()
                    for column in (ProfilePhoto.image, SchoolProfile.logo))
        if total - old_size + size > TOTAL_IMAGE_BUDGET:
            abort(400, description="The school image storage allowance is full. You may continue registration without a photo or logo and add it later.")

    def set_photo(uid, image):
        if image is None:
            return
        row = db.session.get(ProfilePhoto, uid)
        reserve(len(image), len(row.image) if row else 0)
        if row is None:
            db.session.add(ProfilePhoto(user_id=uid, image=image))
        else:
            row.image = image

    def read_photo():
        image = read_image_upload("profile_photo", "profile_camera")
        if image is not None and request.form.get("photo_permission") != "yes":
            abort(400, description="Confirm permission to use this photo, including guardian permission for a minor.")
        return image

    def set_logo(profile, image):
        if image is not None:
            reserve(len(image), len(profile.logo) if profile.logo else 0)
        profile.logo = image

    def set_school_logo(school, image, remove=False):
        if image is None and not remove:
            return
        profile = db.session.get(SchoolProfile, school.id)
        if profile is None:
            if image is None:
                return
            slug = (re.sub(r"[^a-z0-9]+", "-", school.name.lower()).strip("-")[:65] or "school") + "-" + str(school.id)
            profile = SchoolProfile(school_id=school.id, slug=slug, about="", programmes="", country="Uganda",
                                    curriculum="", languages="", preferred_currency="UGX", state="draft")
            db.session.add(profile)
        set_logo(profile, image)
        # Never make a newly uploaded logo public without a review.
        # A published school's full profile returns to review, consistent with Stage 24.
        if profile.state == "published":
            profile.state = "review"
        profile.updated = datetime.now(timezone.utc).replace(tzinfo=None)

    def member_for_current():
        if current_user.role != "partner":
            return None
        member = db.session.get(Member, current_user.id, populate_existing=True)
        if not member or not member.active or member.school.status != "approved":
            abort(403)
        return member

    def can_see_logo(sid, edit=False, lock=False):
        if current_user.role != "admin":
            member = member_for_current()
            if not member or member.school_id != sid or (edit and member.role != "coordinator"):
                abort(403)
        query = School.query.filter_by(id=sid)
        school = (query.populate_existing().with_for_update() if lock else query).first_or_404()
        if current_user.role != "admin":
            member = member_for_current()
            if school.status != "approved" or member.school_id != sid or (edit and member.role != "coordinator"):
                abort(403)
        return school

    def image_response(image):
        if not image:
            abort(404)
        return Response(image, mimetype="image/webp", headers={
            "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, noimageindex",
            "Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff"})

    def has_photo():
        if not current_user.is_authenticated:
            return False
        if not hasattr(g, "ageb_has_profile_photo"):
            # A template may be rendering a 400 response from another form.
            # Never flush that route's partially validated pending changes.
            with db.session.no_autoflush:
                g.ageb_has_profile_photo = bool(db.session.query(ProfilePhoto.user_id).filter_by(user_id=current_user.id).first())
        return g.ageb_has_profile_photo

    def has_logo(sid):
        with db.session.no_autoflush:
            return bool(db.session.query(SchoolProfile.school_id).filter(
                SchoolProfile.school_id == sid, SchoolProfile.logo.is_not(None)).first())

    @app.context_processor
    def inject_profile_images():
        return dict(has_profile_photo=has_photo, has_school_logo=has_logo)

    @app.route("/account/profile-photo", methods=["GET", "POST"])
    @roles_required(*all_roles)
    def partner_profile_photo():
        member_for_current()
        if request.method == "POST":
            # Lock the owning account: replacement and deletion are atomic.
            User.query.filter_by(id=current_user.id).with_for_update().first_or_404()
            action = request.form.get("action")
            if action == "save":
                image = read_photo()
                if image is None:
                    abort(400, description="Choose a photo first.")
                set_photo(current_user.id, image)
                flash("Your profile photo was saved.", "success")
            elif action == "remove":
                row = db.session.get(ProfilePhoto, current_user.id)
                if row:
                    db.session.delete(row)
                flash("Your profile photo was removed.", "success")
            else:
                abort(400)
            db.session.commit()
            return redirect(url_for("partner_profile_photo"))
        return render_template("profile_photo.html")

    @app.get("/account/profile-photo/image")
    @roles_required(*all_roles)
    def partner_profile_photo_image():
        member_for_current()
        row = db.session.get(ProfilePhoto, current_user.id)
        return image_response(row.image if row else None)

    @app.route("/partners/schools/<int:sid>/logo-settings", methods=["GET", "POST"])
    @roles_required("admin", "partner")
    def partner_school_logo_settings(sid):
        school = can_see_logo(sid, edit=True, lock=request.method == "POST")
        if request.method == "POST":
            if request.form.get("logo_permission") != "yes":
                abort(400, description="Confirm you are authorized to change this school logo.")
            action = request.form.get("action")
            if action == "save":
                image = read_image_upload("logo", logo=True)
                if image is None:
                    abort(400, description="Choose a school logo first.")
                set_school_logo(school, image)
            elif action == "remove":
                set_school_logo(school, None, remove=True)
            else:
                abort(400)
            db.session.commit()
            flash("School logo updated. Public display requires AGEB review.", "success")
            return redirect(url_for("partner_school_logo_settings", sid=sid))
        return render_template("school_logo_settings.html", school=school)

    @app.get("/partners/schools/<int:sid>/logo-image")
    @roles_required("admin", "partner")
    def partner_school_logo_image(sid):
        can_see_logo(sid)
        profile = db.session.get(SchoolProfile, sid)
        return image_response(profile.logo if profile else None)

    app.extensions.update(ageb_read_profile_photo=read_photo, ageb_set_profile_photo=set_photo,
                          ageb_set_school_logo=set_school_logo, ageb_set_profile_logo=set_logo)
