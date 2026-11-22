from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# --- our additions ---
import sys
import os
sys.path.append(os.getcwd())  # ensures `app` package is importable

from app.config import settings
from app.database import Base
from app.models import sensor, observation, fusion
# --- end additions ---

config = context.config

# Override the ini file's placeholder URL with our real one from .env
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()

# Tables owned by the postgis_tiger_geocoder extension — never manage these
TIGER_TABLES = {
    "spatial_ref_sys", "topology", "layer", "tabblock", "tabblock20", "faces",
    "featnames", "addr", "addrfeat", "edges", "state", "state_lookup", "county",
    "county_lookup", "cousub", "countysub_lookup", "place", "place_lookup",
    "zcta5", "zip_lookup", "zip_lookup_base", "zip_lookup_all", "zip_state",
    "zip_state_loc", "tract", "bg", "direction_lookup", "secondary_unit_lookup",
    "street_type_lookup", "loader_platform", "loader_variables",
    "loader_lookuptables", "pagc_gaz", "pagc_lex", "pagc_rules",
    "geocode_settings", "geocode_settings_default",
}

def include_object(object, name, type_, reflected, compare_to):
    if type_ == "table" and name in TIGER_TABLES:
        return False
    return True
def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()