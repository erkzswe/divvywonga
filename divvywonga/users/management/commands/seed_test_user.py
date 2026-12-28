from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the local development superuser 'test' if it does not exist."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            self.stdout.write("Skipping dev-only test user seed (DEBUG is False).")
            return

        User = get_user_model()
        if User.objects.filter(username="test").exists():
            self.stdout.write("Dev-only test user 'test' already exists.")
            return

        User.objects.create_superuser(
            username="test",
            email="test@test.com",
            password="test",
        )
        self.stdout.write(self.style.SUCCESS("Created dev-only superuser 'test'."))
