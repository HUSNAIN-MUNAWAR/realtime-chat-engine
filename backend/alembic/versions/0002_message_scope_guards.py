"""Add an explicit room-scoped idempotency invariant.

The existing sender/key constraint is retained as a database backstop for
cross-room reuse.  The application now checks the requested room first so a
collision is returned as a validation error instead of an accidental replay.
"""

from alembic import op


revision = "0002_message_scope_guards"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_sender_room_client_message",
        "messages",
        ["sender_id", "room_id", "client_message_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_sender_room_client_message", "messages", type_="unique")
