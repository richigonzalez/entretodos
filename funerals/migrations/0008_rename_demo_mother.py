"""Renames the demo's late mother in databases that keep their demo data (production).

Her children and grandchildren are Treviño and her sister and nephew are Garza, so in Mexico
she is «Rosa María Garza de Treviño». Production never reseeds (SEED_DEMO=0), so the seed's new
name only reaches it through this migration. Real services are never touched.
"""

from django.db import migrations

OLD, NEW = "Rosa María Treviño Garza", "Rosa María Garza de Treviño"


def rename(apps, schema_editor):
    FuneralService = apps.get_model("funerals", "FuneralService")
    FuneralService.objects.filter(family_token="demo-familia", deceased_name=OLD).update(deceased_name=NEW)


def restore(apps, schema_editor):
    FuneralService = apps.get_model("funerals", "FuneralService")
    FuneralService.objects.filter(family_token="demo-familia", deceased_name=NEW).update(deceased_name=OLD)


class Migration(migrations.Migration):
    dependencies = [("funerals", "0007_forget_jury_phones")]

    operations = [migrations.RunPython(rename, restore)]
