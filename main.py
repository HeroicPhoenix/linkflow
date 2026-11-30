"""Development entry; production uses backend.app:create_app --factory."""

from backend.app import create_app

app = create_app()
