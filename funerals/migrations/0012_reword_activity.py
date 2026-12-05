"""Rewords history written before amounts became suggestions.

Production keeps its activity log, so the panel still showed lines such as "Elena Ruiz queda sin
parte asignada." or "Rodrigo Ruiz pagó $2,500.00 ($500.00 de más)." This rewrites those lines in
the words the app uses now. Only the wording changes: amounts, dates and who did it stay as they were.
"""

import re

from django.db import migrations

REWRITES = [
    (re.compile(r"^(?P<name>.+) queda sin parte asignada\.$"), "A {name} ya no se le sugiere un monto."),
    (re.compile(r"^(?P<name>.+) vuelve a tener parte asignada\.$"), "A {name} se le vuelve a sugerir un monto."),
    # Paying more than one's share was flagged "de más"; now only money above the total is returned.
    (re.compile(r"^(?P<name>.+) pagó (?P<amount>\$[\d,]+\.\d{2})(?: \(\$[\d,]+\.\d{2} de más\))?\.$"), "{name} cooperó con {amount}."),
    (re.compile(r"^Se volvió a dividir en partes iguales\.$"), "Se volvió a sugerir lo mismo a todos."),
    (re.compile(r"^Se ajustaron los montos por persona\.$"), "Se ajustó lo sugerido a cada quien."),
]


def reword(message: str) -> str:
    for pattern, template in REWRITES:
        match = pattern.match(message)
        if match:
            return template.format(**match.groupdict())[:255]
    return message


def forwards(apps, schema_editor):
    Activity = apps.get_model("funerals", "Activity")
    for activity in Activity.objects.filter(message__regex=r"(parte asignada|pagó \$|partes iguales|montos por persona)").iterator():
        new = reword(activity.message)
        if new != activity.message:
            activity.message = new
            activity.save(update_fields=["message"])


class Migration(migrations.Migration):
    dependencies = [("funerals", "0011_demo_guests")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
