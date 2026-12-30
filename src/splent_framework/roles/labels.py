from flask_babel import gettext as _


def role_label(name: str) -> str:
    """What a page calls the role ``name``, in the language of the reader.

    A product calls it otherwise, or names one of its own, with the English
    in its [tool.splent.wording]: ``"Coordinator"``, or ``"Head of area"``
    for ``head_of_area``.
    """
    known = {
        "admin": _("Administrator"),
        "staff": _("Staff"),
        "member": _("Member"),
        "lead": _("Lead"),
        "secretary": _("Secretary"),
        "coordinator": _("Coordinator"),
        "president": _("President"),
        "teacher": _("Teacher"),
        "student": _("Student"),
    }
    return known.get(name) or _(name.replace("_", " ").capitalize())
