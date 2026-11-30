from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from backend.config import MYSQL_CONNECT_ARGS, Settings
from backend.models import Base

config = context.config
if config.config_file_name and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)
settings = Settings()

if context.is_offline_mode():
    context.configure(url=settings.url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(
        settings.url, poolclass=pool.NullPool, connect_args=MYSQL_CONNECT_ARGS, hide_parameters=True
    )
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
