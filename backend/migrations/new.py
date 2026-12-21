"""Create a migration from the difference between the models and the migrations so far.

Usage: python -m backend.migrations.new "what changed"
"""

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

from backend.database import create_db_engine

config = Config()
config.set_main_option("script_location", str(Path(__file__).parent))
with create_db_engine("sqlite://").connect() as connection:
    config.attributes["connection"] = connection
    command.upgrade(config, "head")
    command.revision(config, message=sys.argv[1], autogenerate=True)
