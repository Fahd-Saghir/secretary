"""message types and field owner

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04

custom_field_def gains owner_id and a (scope, owner_id, key) unique constraint
in place of the old (scope, key) one. SQLite cannot drop an unnamed
constraint, so that table is rebuilt.
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "message_type",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("body_mode", sa.String(length=20), nullable=False),
        sa.Column("tracked_as_invoice", sa.Boolean(), nullable=False),
        sa.Column("amount_field_key", sa.String(length=50), nullable=False),
        sa.Column("due_date_field_key", sa.String(length=50), nullable=False),
        sa.Column("default_cc", sa.Text(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "message_template",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_type_id", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=10), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("template_file", sa.String(length=500), nullable=False),
        sa.Column("subject_template", sa.Text(), nullable=False),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["message_type_id"], ["message_type.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_type_id", "language"),
    )

    # Rebuild custom_field_def with owner_id and the new unique constraint.
    op.create_table(
        "custom_field_def_new",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=30), nullable=False),
        sa.Column("owner_id", sa.Integer(), server_default="0", nullable=False),
        sa.Column("key", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("field_type", sa.String(length=20), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("default", sa.String(length=500), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "owner_id", "key"),
    )
    op.execute(
        "INSERT INTO custom_field_def_new (id, scope, owner_id, key, label, "
        'field_type, required, "default", options, position) '
        'SELECT id, scope, 0, key, label, field_type, required, "default", '
        "options, position FROM custom_field_def"
    )
    op.drop_table("custom_field_def")
    op.rename_table("custom_field_def_new", "custom_field_def")


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore a backup.")
