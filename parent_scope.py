"""Shared access checks for child-specific parent pages."""
from flask import abort, request
from flask_login import current_user


def linked_children(User, ParentLink):
    if current_user.role != "parent":
        abort(403)
    return (User.query.join(ParentLink, ParentLink.learner_id == User.id)
            .filter(ParentLink.parent_id == current_user.id, User.role == "learner",
                    User.active.is_(True), User.approved.is_(True))
            .order_by(User.full_name, User.id).all())


def selected_child(User, ParentLink, *, default=False):
    """An explicit ID is never silently replaced with another child's records."""
    raw = request.args.get("child")
    if current_user.role != "parent":
        if raw is not None:
            abort(403)
        return [], None
    children = linked_children(User, ParentLink)
    if raw is None or raw == "":
        return children, children[0] if default and children else None
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or not 1 <= int(raw) <= 2147483647:
        abort(400, description="Choose a valid linked learner.")
    child = next((u for u in children if u.id == int(raw)), None)
    if child is None:
        abort(403)
    return children, child
