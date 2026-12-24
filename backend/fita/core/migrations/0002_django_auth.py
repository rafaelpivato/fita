"""Replace the provisional owner credential store with Django auth."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def migrate_owner(apps, schema_editor):
    Owner = apps.get_model("core", "Owner")
    User = apps.get_model("auth", "User")
    alias = schema_editor.connection.alias
    owner = Owner.objects.using(alias).filter(pk=1).first()
    if owner is not None and not User.objects.using(alias).exists():
        # The old password was already encoded with Django's password hasher.
        User.objects.using(alias).create(
            username="owner", password=owner.password_hash,
            is_staff=True, is_superuser=True, is_active=True,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(migrate_owner),
        # Provisional grants/tokens had no user identity. Invalidate them;
        # existing MCP clients must authorize again.
        migrations.DeleteModel(name="Grant"),
        migrations.DeleteModel(name="Token"),
        migrations.DeleteModel(name="Owner"),
        migrations.CreateModel(
            name="LoginThrottle",
            fields=[
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                    primary_key=True, serialize=False, to=settings.AUTH_USER_MODEL)),
                ("failures", models.PositiveSmallIntegerField(default=0)),
                ("locked_until", models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name="Grant",
            fields=[
                ("code_hash", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("challenge", models.CharField(max_length=128)),
                ("resource", models.CharField(max_length=512)),
                ("expires_at", models.DateTimeField()),
                ("auth_hash", models.CharField(max_length=64)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="Token",
            fields=[
                ("digest", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("resource", models.CharField(max_length=512)),
                ("kind", models.CharField(max_length=8)),
                ("family", models.UUIDField()),
                ("expires_at", models.DateTimeField()),
                ("auth_hash", models.CharField(max_length=64)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
