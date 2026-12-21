from alembic import context
from sqlalchemy import DateTime, Integer

from backend.models import Base, Cents, UtcDateTime


def render_item(kind, item, autogen_context):
    """Write plain column types, so old migrations never depend on current app code."""
    if kind == "type" and isinstance(item, Cents):
        return "sa.Integer()"
    if kind == "type" and isinstance(item, UtcDateTime):
        return "sa.DateTime()"
    return False


def compare_type(context, inspected, metadata, inspected_type, metadata_type):
    if isinstance(metadata_type, Cents):
        return not isinstance(inspected_type, Integer)
    if isinstance(metadata_type, UtcDateTime):
        return not isinstance(inspected_type, DateTime)
    return None


context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=Base.metadata,
    render_as_batch=True,  # SQLite cannot alter columns in place
    render_item=render_item,
    compare_type=compare_type,
)
with context.begin_transaction():
    context.run_migrations()
