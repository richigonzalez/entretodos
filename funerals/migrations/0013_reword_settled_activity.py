"""Rewords the "liquidado" lines the family can read in the history of a service.

The family's page shows the service's activity, so lines written before this change still said
"El servicio quedó liquidado." Next to the name of someone who died, the family reads it better as
"cubierto", the word the rest of their pages already use. Only the wording changes.
"""

from django.db import migrations

REWRITES = {
    "El servicio quedó liquidado.": "El servicio quedó cubierto.",
}
SUFFIXES = {
    "la anterior quedó liquidada.": "la anterior quedó cubierta.",
}


def reword(message: str) -> str:
    if message in REWRITES:
        return REWRITES[message]
    for old, new in SUFFIXES.items():
        if message.endswith(old):
            return message[: -len(old)] + new
    return message


def forwards(apps, schema_editor):
    Activity = apps.get_model("funerals", "Activity")
    for activity in Activity.objects.filter(message__contains="liquidad").iterator():
        new = reword(activity.message)
        if new != activity.message:
            activity.message = new
            activity.save(update_fields=["message"])


class Migration(migrations.Migration):
    dependencies = [("funerals", "0012_reword_activity")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
