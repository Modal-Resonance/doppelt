from pathlib import Path
from typing import get_args

import pytest

from doppelt.models.config import (
    DEFAULT_DOPPELT_URL,
    Action,
    Config,
    DeleteRowAction,
    HashColumnConfig,
    MaskColumnConfig,
    Policy,
    SoftDeleteMark,
    SoftDeleteRowAction,
    TransformColumnsAction,
    WebhookChannelConfig,
)
from doppelt.models.key_source import EnvKeySource
from doppelt.models.mask import NullMask


def _write(tmp_path: Path, contents: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(contents)
    return path


def _transform_columns_action(config: Config) -> TransformColumnsAction:
    """The action of the first policy in `config`, which must transform columns."""
    action = config.policies[0].action
    assert isinstance(action, TransformColumnsAction)
    return action


def test_loads_minimal_valid_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    config = Config.load(path)
    assert len(config.policies) == 1
    assert config.policies[0].action == DeleteRowAction(delete_row=True)
    assert config.doppelt.connection.url == DEFAULT_DOPPELT_URL


def test_resolves_named_connection_reference(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        connections:
          - id: primary_db
            url: "sqlite:///:memory:"
        policies:
          - table: user_events
            connection: primary_db
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    config = Config.load(path)
    assert config.policies[0].connection.url == "sqlite:///:memory:"


def test_rejects_unknown_connection_reference(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection: does_not_exist
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    with pytest.raises(ValueError, match="which isn't declared in `connections`"):
        Config.load(path)


def test_rejects_duplicate_connection_ids(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        connections:
          - id: primary_db
            url: "sqlite:///:memory:"
          - id: primary_db
            url: "sqlite:///:memory:"
        policies:
          - table: user_events
            connection: primary_db
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    with pytest.raises(ValueError, match="duplicate id in `connections`"):
        Config.load(path)


def test_rejects_connection_declaration_without_id(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        connections:
          - url: "sqlite:///:memory:"
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    with pytest.raises(ValueError, match="every entry in `connections` must have an `id`"):
        Config.load(path)


def test_rejects_policy_with_no_action(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: false
        """,
    )
    with pytest.raises(ValueError, match="must set either"):
        Config.load(path)


def test_loads_soft_delete_row_config(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "30 days after created_at"
            soft_delete_row:
              column: "deleted_at"
              value: "2099-12-31 00:00:00"
        """,
    )
    config = Config.load(path)
    assert config.policies[0].action == SoftDeleteRowAction(
        soft_delete_row=SoftDeleteMark(column="deleted_at", value="2099-12-31 00:00:00")
    )


def test_soft_delete_row_value_preserves_native_yaml_type(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "30 days after created_at"
            soft_delete_row:
              column: "is_active"
              value: false
        """,
    )
    config = Config.load(path)
    action = config.policies[0].action
    assert isinstance(action, SoftDeleteRowAction)
    assert action.soft_delete_row.value is False


def test_rejects_delete_row_and_soft_delete_row_together(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            soft_delete_row:
              column: "deleted_at"
              value: "2099-12-31 00:00:00"
        """,
    )
    with pytest.raises(ValueError, match="cannot set both"):
        Config.load(path)


def test_rejects_columns_and_soft_delete_row_together(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
            soft_delete_row:
              column: "deleted_at"
              value: "2099-12-31 00:00:00"
        """,
    )
    with pytest.raises(ValueError, match="cannot set both"):
        Config.load(path)


def test_rejects_delete_row_and_columns_together(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )
    with pytest.raises(ValueError, match="cannot set both"):
        Config.load(path)


def test_accepts_columns_without_delete_row(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )
    config = Config.load(path)
    assert list(_transform_columns_action(config).columns) == ["email"]


def test_rejects_columns_without_primary_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )
    with pytest.raises(ValueError, match="primary_key.*required"):
        Config.load(path)


def test_loads_mask_columns_without_primary_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              notes:
                strategy: mask
                mask: null
              status:
                strategy: mask
                mask: "literal:REMOVED"
              age:
                strategy: mask
                mask: empty
        """,
    )
    config = Config.load(path)
    assert config.policies[0].primary_key is None
    notes_config = _transform_columns_action(config).columns["notes"]
    assert isinstance(notes_config, MaskColumnConfig)
    assert notes_config.mask == NullMask()


def test_parses_hash_strategy(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: hash
                hmac_key: "env:DOPPELT_HMAC_KEY"
        """,
    )
    column_config = _transform_columns_action(Config.load(path)).columns["email"]
    assert column_config == HashColumnConfig(
        strategy="hash", hmac_key=EnvKeySource("DOPPELT_HMAC_KEY")
    )
    assert str(column_config) == "strategy: hash"


def test_rejects_hash_strategy_without_hmac_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: hash
        """,
    )
    with pytest.raises(ValueError, match=r"hmac_key\n  Field required"):
        Config.load(path)


def test_rejects_hash_mask(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: mask
                mask: hash
        """,
    )
    with pytest.raises(ValueError, match="use `strategy: hash` with an `hmac_key`"):
        Config.load(path)


def test_rejects_hash_strategy_without_primary_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              email:
                strategy: hash
                hmac_key: "env:DOPPELT_HMAC_KEY"
        """,
    )
    with pytest.raises(ValueError, match=r"primary_key.*required") as excinfo:
        Config.load(path)
    message = str(excinfo.value)
    assert "`email` (`strategy: hash`)" in message
    assert "change these columns' mask strategy" not in message


def test_rejects_partial_mask_without_primary_key(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              full_name:
                strategy: mask
                mask: "partial:0:4:*"
        """,
    )
    with pytest.raises(ValueError, match=r"primary_key.*required"):
        Config.load(path)


def test_missing_primary_key_error_lists_all_offending_columns(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              email:
                strategy: hash
                hmac_key: "env:DOPPELT_HMAC_KEY"
              full_name:
                strategy: mask
                mask: "partial:0:4:*"
              notes:
                strategy: mask
                mask: null
        """,
    )
    with pytest.raises(ValueError) as excinfo:
        Config.load(path)
    message = str(excinfo.value)
    assert "`email` (`strategy: hash`)" in message
    assert "`full_name` (`mask: partial:0:4:*`)" in message
    assert "notes" not in message  # `mask: null` doesn't need primary_key, so it's not offending


def test_missing_primary_key_error_does_not_suggest_strategy_change_when_encrypt_is_involved(
    tmp_path: Path,
) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
              notes:
                strategy: mask
                mask: "partial:0:4:*"
        """,
    )
    with pytest.raises(ValueError) as excinfo:
        Config.load(path)
    message = str(excinfo.value)
    assert "`email` (`strategy: encrypt`)" in message
    assert "`notes` (`mask: partial:0:4:*`)" in message
    assert "change these columns' mask strategy" not in message


def test_allows_mixing_encrypt_and_mask_in_one_policy(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
              notes:
                strategy: mask
                mask: null
        """,
    )
    config = Config.load(path)
    assert _transform_columns_action(config).columns["email"].strategy == "encrypt"
    assert _transform_columns_action(config).columns["notes"].strategy == "mask"


def test_rejects_invalid_mask_syntax(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              notes:
                strategy: mask
                mask: scramble
        """,
    )
    with pytest.raises(ValueError, match="invalid mask strategy"):
        Config.load(path)


def test_rejects_mask_missing_on_mask_strategy(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              notes:
                strategy: mask
        """,
    )
    with pytest.raises(ValueError, match=r"mask\n  Field required"):
        Config.load(path)


def test_rejects_encryption_key_missing_on_encrypt_strategy(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_profiles
            connection:
              url: "sqlite:///:memory:"
            retention: "180 days after updated_at"
            columns:
              email:
                strategy: encrypt
        """,
    )
    with pytest.raises(ValueError, match=r"encryption_key\n  Field required"):
        Config.load(path)


def test_rejects_invalid_retention_grammar(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days created_at"
            delete_row: true
        """,
    )
    with pytest.raises(ValueError):
        Config.load(path)


def test_rejects_separate_connection_credentials(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "postgresql://localhost:5432/db"
              user: "doppelt_user"
              password: "s3cr3t"
            retention: "90 days after created_at"
            delete_row: true
        """,
    )
    with pytest.raises(ValueError, match=r"connection\.user\n  Extra inputs are not permitted"):
        Config.load(path)


def test_rejects_non_mapping_top_level(tmp_path: Path) -> None:
    path = _write(tmp_path, "- just\n- a\n- list\n")
    with pytest.raises(ValueError, match="top-level config must be a mapping"):
        Config.load(path)


def test_rejects_invalid_yaml(tmp_path: Path) -> None:
    path = _write(tmp_path, "policies: [\n")
    with pytest.raises(ValueError, match="invalid YAML"):
        Config.load(path)


def test_rejects_missing_policies(tmp_path: Path) -> None:
    path = _write(tmp_path, "connections: []\n")
    with pytest.raises(ValueError):
        Config.load(path)


def test_accepts_notification_only_policy_with_no_action(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: audit_log
            connection:
              url: "sqlite:///:memory:"
            retention: "7 years after created_at"
            notification:
              channel:
                type: stdout
        """,
    )
    config = Config.load(path)
    assert config.policies[0].action is None
    assert config.policies[0].notification is not None


def test_policy_action_accepts_every_table_action() -> None:
    # `Policy.action` lists the actions by hand, so that the union stays readable and a type
    # checker can follow it. This test catches a new `Action` subclass missing from it.
    def table_actions_in(annotation: object) -> set[type]:
        if isinstance(annotation, type) and issubclass(annotation, Action):
            return {annotation}
        return {action for arg in get_args(annotation) for action in table_actions_in(arg)}

    assert table_actions_in(Policy.model_fields["action"].annotation) == set(
        Action.__subclasses__()
    )


def test_rejects_non_boolean_delete_row(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: "false"
        """,
    )
    with pytest.raises(ValueError, match=r"delete_row\n  Input should be True"):
        Config.load(path)


def test_rejects_policy_with_no_action_and_no_notification(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: audit_log
            connection:
              url: "sqlite:///:memory:"
            retention: "7 years after created_at"
        """,
    )
    with pytest.raises(ValueError, match="must set either"):
        Config.load(path)


def test_resolves_named_channel_reference(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        channels:
          - id: ops-webhook
            type: webhook
            url: "https://hooks.example.com/notify"
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel: ops-webhook
        """,
    )
    config = Config.load(path)
    notification_config = config.policies[0].notification
    assert notification_config is not None
    assert notification_config.channel == WebhookChannelConfig(
        type="webhook", url="https://hooks.example.com/notify", id="ops-webhook"
    )


def test_rejects_unknown_channel_reference(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel: does-not-exist
        """,
    )
    with pytest.raises(ValueError, match="which isn't declared in `channels`"):
        Config.load(path)


def test_rejects_duplicate_channel_ids(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        channels:
          - id: ops
            type: stdout
          - id: ops
            type: stdout
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel: ops
        """,
    )
    with pytest.raises(ValueError, match="duplicate id in `channels`"):
        Config.load(path)


def test_rejects_channel_declaration_without_id(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        channels:
          - type: stdout
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel:
                type: stdout
        """,
    )
    with pytest.raises(ValueError, match="every entry in `channels` must have an `id`"):
        Config.load(path)


def test_rejects_webhook_channel_without_url(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel:
                type: webhook
        """,
    )
    with pytest.raises(ValueError, match=r"url\n  Field required"):
        Config.load(path)


def test_rejects_unrecognized_channel_type(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel:
                type: carrier_pigeon
        """,
    )
    with pytest.raises(ValueError):
        Config.load(path)


def test_rejects_invalid_notification_when_grammar(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: user_sessions
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel:
                type: stdout
              when: "1 fortnight before"
        """,
    )
    with pytest.raises(ValueError):
        Config.load(path)


def _write_encrypt_policy(tmp_path: Path, primary_key_yaml: str) -> Path:
    return _write(
        tmp_path,
        f"""
        policies:
          - table: user_events
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            primary_key: {primary_key_yaml}
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )


def test_loads_single_column_primary_key(tmp_path: Path) -> None:
    config = Config.load(_write_encrypt_policy(tmp_path, "id"))
    assert config.policies[0].primary_key == ("id",)


def test_loads_composite_primary_key_in_declared_order(tmp_path: Path) -> None:
    config = Config.load(_write_encrypt_policy(tmp_path, "[tenant_id, id]"))
    assert config.policies[0].primary_key == ("tenant_id", "id")


def test_rejects_empty_primary_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="primary_key"):
        Config.load(_write_encrypt_policy(tmp_path, "[]"))


def test_rejects_a_column_encrypted_by_two_policies_on_the_same_table(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        connections:
          - id: primary_db
            url: "sqlite:///:memory:"
        policies:
          - table: users
            connection: primary_db
            retention: "90 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "1 year after created_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTE="
        """,
    )
    with pytest.raises(ValueError, match="column 'email' of table 'users' is written by more"):
        Config.load(path)


def test_allows_the_same_encrypted_column_on_tables_in_different_databases(
    tmp_path: Path,
) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: users
            connection:
              url: "sqlite:///primary.db"
            retention: "90 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
          - table: users
            connection:
              url: "sqlite:///archive.db"
            retention: "90 days after updated_at"
            primary_key: id
            columns:
              email:
                strategy: encrypt
                encryption_key: "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
        """,
    )
    assert len(Config.load(path).policies) == 2


_KEY = "literal:MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="


@pytest.mark.parametrize(
    ("first_action", "second_action"),
    [
        pytest.param(
            f"columns: {{email: {{strategy: encrypt, encryption_key: '{_KEY}'}}}}",
            "columns: {email: {strategy: mask, mask: null}}",
            id="encrypt-and-mask",
        ),
        pytest.param(
            "columns: {email: {strategy: mask, mask: 'partial:1:1:*'}}",
            "columns: {email: {strategy: mask, mask: null}}",
            id="mask-and-mask",
        ),
        pytest.param(
            "soft_delete_row: {column: status, value: archived}",
            "soft_delete_row: {column: status, value: deleted}",
            id="two-soft-delete-marks",
        ),
        pytest.param(
            "soft_delete_row: {column: email, value: gone}",
            "columns: {email: {strategy: mask, mask: null}}",
            id="soft-delete-mark-and-mask",
        ),
    ],
)
def test_rejects_a_column_written_by_two_policies_on_the_same_table(
    tmp_path: Path, first_action: str, second_action: str
) -> None:
    path = _write(
        tmp_path,
        f"""
        policies:
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            primary_key: id
            {first_action}
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "2 years after created_at"
            primary_key: id
            {second_action}
        """,
    )
    with pytest.raises(ValueError, match="of table 'users' is written by more than one policy"):
        Config.load(path)


def test_allows_policies_on_the_same_table_that_write_different_columns(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            soft_delete_row: {column: archived, value: true}
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "1 year after created_at"
            soft_delete_row: {column: deleted, value: true}
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "2 years after created_at"
            columns: {email: {strategy: mask, mask: null}}
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "5 years after created_at"
            delete_row: true
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "10 years after created_at"
            delete_row: true
        """,
    )
    assert len(Config.load(path).policies) == 5


@pytest.mark.parametrize(
    ("action", "retention_column"),
    [
        pytest.param(
            "columns: {created_at: {strategy: mask, mask: empty}}",
            "created_at",
            id="mask-on-own-retention-column",
        ),
        pytest.param(
            "columns: {updated_at: {strategy: mask, mask: null}}",
            "updated_at",
            id="mask-on-another-policy-retention-column",
        ),
        pytest.param(
            "soft_delete_row: {column: updated_at, value: '1970-01-01'}",
            "updated_at",
            id="soft-delete-mark-on-retention-column",
        ),
    ],
)
def test_rejects_writing_a_retention_column(
    tmp_path: Path, action: str, retention_column: str
) -> None:
    path = _write(
        tmp_path,
        f"""
        policies:
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "90 days after created_at"
            {action}
          - table: users
            connection:
              url: "sqlite:///:memory:"
            retention: "5 years after updated_at"
            delete_row: true
        """,
    )
    with pytest.raises(
        ValueError,
        match=f"column {retention_column!r} of table 'users' is a retention column",
    ):
        Config.load(path)


def test_allows_writing_a_column_used_for_retention_in_another_database(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
        policies:
          - table: users
            connection:
              url: "sqlite:///primary.db"
            retention: "90 days after created_at"
            columns: {updated_at: {strategy: mask, mask: null}}
          - table: users
            connection:
              url: "sqlite:///archive.db"
            retention: "5 years after updated_at"
            delete_row: true
        """,
    )
    assert len(Config.load(path).policies) == 2
