from getpass import getpass
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.hashers import make_password
from django.db import transaction
from portal.models import User, SiteConfiguration

class Command(BaseCommand):
    help = "Privately initialise the shared website password and the three original accounts."

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING("Initial VISION CBSE WITH AI setup. Passwords are entered locally and are not written into source code."))
        if User.objects.filter(role="OWNER").exists():
            raise CommandError("An Owner already exists. Bootstrap has already been completed.")
        shared = getpass("Shared website-entry password (minimum 8 characters): ")
        if len(shared) < 8: raise CommandError("Shared password must be at least 8 characters.")
        confirm = getpass("Confirm shared password: ")
        if shared != confirm: raise CommandError("Passwords did not match.")
        rows = [("aman", "Aman Alam", "OWNER"), ("fatima", "Fatima Ambreen", "STUDENT"), ("sabreen", "Sabreen Jabeen", "STUDENT")]
        passwords = {}
        for username, name, role in rows:
            pw = getpass(f"Set individual portal password for {name}: ")
            if len(pw) < 8: raise CommandError(f"{name}'s password must be at least 8 characters.")
            if pw != getpass(f"Confirm password for {name}: "): raise CommandError(f"Password confirmation failed for {name}.")
            passwords[username] = pw
        with transaction.atomic():
            for username, name, role in rows:
                user = User(username=username, display_name=name, role=role, email="")
                user.set_password(passwords[username])
                user.save()
            config = SiteConfiguration.current()
            config.shared_password_hash = make_password(shared)
            config.save()
        self.stdout.write(self.style.SUCCESS("Setup complete: Aman (Owner), Fatima Ambreen (Student), and Sabreen Jabeen (Student) were created."))
        self.stdout.write("Keep all passwords private. Do not commit them to GitHub.")
