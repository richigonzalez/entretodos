"""Forgets the phones judges typed on the jury's shared links before v1.3.0.

Those links are shared by every judge, so a kept number let the next judge send a real
CoDi charge to the previous one. From v1.3.0 a number on the jury service is used once.
"""

from django.db import migrations


def forget(apps, schema_editor):
    Contributor = apps.get_model("funerals", "Contributor")
    Contributor.objects.filter(service__payments_only=True).update(phone_enc="", phone_last4="")


class Migration(migrations.Migration):
    dependencies = [("funerals", "0006_demo_clock")]

    operations = [migrations.RunPython(forget, migrations.RunPython.noop)]
