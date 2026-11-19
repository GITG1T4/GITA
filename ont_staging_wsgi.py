"""Separate entrypoint: import does not read legacy .env or start services/pollers."""
from ont_mission.staging_app import create_app
application=create_app()
