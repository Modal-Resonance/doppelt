from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    field_validator,
    model_validator,
)

from doppelt.models.key_source import KeySource
from doppelt.models.mask import MaskStrategy
from doppelt.models.notifications import NotificationTiming
from doppelt.models.retention import RetentionRule

DEFAULT_DOPPELT_URL = "sqlite:///:memory:"


class ConnectionConfig(BaseModel):
    """A database connection.

    Attributes:
        url: The SQLAlchemy URL of the database, for example
            `postgresql+psycopg://user:password@host:5432/database`. The username and password, if
            any, are part of it, percent-encoded where they contain characters such as `@`, `:`
            or `/`.
        id: The name that policies use to refer to this connection. A connection declared under
            the top-level `connections` needs one. A connection declared inline in a policy
            doesn't. See `Config` for an example of both.
    """

    # Unknown keys are rejected, so that a config still setting the separate `user` and
    # `password` keys fails to load, instead of connecting without them.
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    id: str | None = None


class StdoutChannelConfig(BaseModel):
    """A `type: stdout` channel, which prints each notification as one line.

    Attributes:
        id: The name that policies use to refer to this channel. A channel declared under the
            top-level `channels` needs one. A channel declared inline in a policy's
            `notification` doesn't. See `Config` for an example of both.
    """

    model_config = ConfigDict(frozen=True)

    type: Literal["stdout"]
    id: str | None = None


class WebhookChannelConfig(BaseModel):
    """A `type: webhook` channel, which POSTs each notification as JSON to `url`.

    Attributes:
        url: The webhook's URL.
        timeout: Seconds to wait for the webhook to respond.
        id: The name that policies use to refer to this channel. A channel declared under the
            top-level `channels` needs one. A channel declared inline in a policy's
            `notification` doesn't. See `Config` for an example of both.
    """

    model_config = ConfigDict(frozen=True)

    type: Literal["webhook"]
    url: str
    timeout: float = 5.0
    id: str | None = None


# A channel is tagged by `type`, so a channel in the config parses straight into its variant.
ChannelConfig = Annotated[StdoutChannelConfig | WebhookChannelConfig, Field(discriminator="type")]


class NotificationConfig(BaseModel):
    """A policy's `notification`: where to report its due rows, and how far ahead to look.

    Attributes:
        channel: The channel that delivers the notification.
        when: How far ahead of the due rows the notification looks. Defaults to
            `"at time of event"`, which counts only the rows that are due.
    """

    # `NotificationTiming` holds a `relativedelta`, which Pydantic has no schema for. With
    # `arbitrary_types_allowed`, Pydantic accepts a `NotificationTiming` by an instance check, and
    # `_parse_when` builds one from the configured text.
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    channel: ChannelConfig
    when: NotificationTiming = Field(
        default_factory=lambda: NotificationTiming.parse("at time of event")
    )

    @field_validator("when", mode="before")
    @classmethod
    def _parse_when(cls, value: object) -> object:
        """Parse a `when` given as text into a `NotificationTiming`."""
        if isinstance(value, str):
            return NotificationTiming.parse(value)
        return value


class ColumnConfig(BaseModel, ABC):
    """What to do to one column of each due row. `str()` gives the action back the way the config
    writes it, for example `strategy: encrypt` or `mask: null`."""

    model_config = ConfigDict(frozen=True)

    @property
    @abstractmethod
    def requires_primary_key(self) -> bool:
        """Whether this action needs the policy's `primary_key`. An action that reads each row's
        current value before writing needs it, to write back to that same row."""

    @abstractmethod
    def __str__(self) -> str: ...


class EncryptColumnConfig(ColumnConfig):
    """A column's `strategy: encrypt` action, which encrypts the column in place with AES-256.

    Attributes:
        encryption_key: Where to find the key. The config names it with a URI such as
            `env:DOPPELT_AES_KEY` or `file:/path/to/key`.
    """

    # `KeySource` is a plain class that Pydantic has no schema for. With
    # `arbitrary_types_allowed`, Pydantic accepts a `KeySource` by an instance check, and
    # `_parse_encryption_key` builds one from the configured URI.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    strategy: Literal["encrypt"]
    encryption_key: KeySource

    @property
    def requires_primary_key(self) -> bool:
        """Encryption always needs `primary_key`, because it reads each row's current value."""
        return True

    def __str__(self) -> str:
        # The key's location is left out on purpose: a `literal:` key source would print the key.
        return "strategy: encrypt"

    @field_validator("encryption_key", mode="before")
    @classmethod
    def _parse_encryption_key(cls, value: object) -> object:
        """Parse an `encryption_key` given as a URI into a `KeySource`."""
        return _parse_key_source(value)


class HashColumnConfig(ColumnConfig):
    """A column's `strategy: hash` action, which replaces the column's value with its keyed hash
    (HMAC-SHA256). The same value always gets the same hash under the same key, so hashed
    columns can still be joined or grouped. Without the key, a hash can't be traced back to its
    value.

    Attributes:
        hmac_key: Where to find the key. The config names it with a URI such as
            `env:DOPPELT_HMAC_KEY` or `file:/path/to/key`.
    """

    # `KeySource` is a plain class that Pydantic has no schema for. With
    # `arbitrary_types_allowed`, Pydantic accepts a `KeySource` by an instance check, and
    # `_parse_hmac_key` builds one from the configured URI.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    strategy: Literal["hash"]
    hmac_key: KeySource

    @property
    def requires_primary_key(self) -> bool:
        """Hashing always needs `primary_key`, because it reads each row's current value."""
        return True

    def __str__(self) -> str:
        # The key's location is left out on purpose: a `literal:` key source would print the key.
        return "strategy: hash"

    @field_validator("hmac_key", mode="before")
    @classmethod
    def _parse_hmac_key(cls, value: object) -> object:
        """Parse an `hmac_key` given as a URI into a `KeySource`."""
        return _parse_key_source(value)


class MaskColumnConfig(ColumnConfig):
    """A column's `strategy: mask` action, which irreversibly replaces the column's value.

    Attributes:
        mask: How to replace the value. The config writes it as `null`, `empty`,
            `literal:<value>` or `partial:<keep_first>:<keep_last>:<replacement_char>`.
            `mask: null` wipes the column to NULL. The field has no default, so that forgetting to
            write `mask` is an error instead of a silent wipe.
    """

    # `MaskStrategy` is a plain class that Pydantic has no schema for. With
    # `arbitrary_types_allowed`, Pydantic accepts a `MaskStrategy` by an instance check, and
    # `_parse_mask` builds one from the configured text.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    strategy: Literal["mask"]
    mask: MaskStrategy

    @property
    def requires_primary_key(self) -> bool:
        """Only the mask that derives its output from the row's current value (`partial`) needs
        `primary_key`. The other masks write a constant to all due rows in one
        UPDATE."""
        return self.mask.requires_primary_key

    def __str__(self) -> str:
        return f"mask: {self.mask}"

    @field_validator("mask", mode="before")
    @classmethod
    def _parse_mask(cls, value: object) -> object:
        """Parse a `mask` given as text, or as null, into a `MaskStrategy`."""
        if value is None or isinstance(value, str):
            return MaskStrategy.parse(value)
        return value


class Action(BaseModel, ABC):
    """What a policy does to each due row: delete it, soft-delete it, or transform some of its
    columns.

    Each kind of action has a single field, named after the config key that declares it, so
    that an action keeps the shape the config writes it in. For example,
    `soft_delete_row: {column: deleted, value: true}` is a `SoftDeleteRowAction` whose
    `soft_delete_row` field holds that column and value.
    """

    model_config = ConfigDict(frozen=True)

    @classmethod
    def config_key(cls) -> str:
        """The config key that declares this kind of action, which is its only field."""
        return next(iter(cls.model_fields))

    @classmethod
    def config_keys(cls) -> list[str]:
        """The config keys that declare an action, one for each kind of action."""
        return [action.config_key() for action in cls.__subclasses__()]

    @staticmethod
    def config_key_of(value: object) -> str | None:
        """Return the config key of an action, given either as the config writes it (a
        mapping with that key as its only key) or as an `Action`. Return `None` for anything
        else."""
        match value:
            case Action():
                return value.config_key()
            case dict() if len(value) == 1:
                return next(iter(value))
            case _:
                return None


class DeleteRowAction(Action):
    """`delete_row: true`, which deletes each due row.

    Attributes:
        delete_row: Always `true`. A policy that writes `delete_row: false` has no action.
    """

    delete_row: Literal[True]


class SoftDeleteMark(BaseModel):
    """What `soft_delete_row` writes to each due row to mark it as deleted.

    Attributes:
        column: The column to write to.
        value: The value to write. It can be any YAML scalar (bool, int, float or string), and is
            passed to the database as that type, not as a string.
    """

    model_config = ConfigDict(frozen=True)

    column: str
    value: Any


class SoftDeleteRowAction(Action):
    """`soft_delete_row`, which marks each due row as deleted instead of deleting it."""

    soft_delete_row: SoftDeleteMark


class TransformColumnsAction(Action):
    """`columns`, which transforms the value of some columns of each due row, by encrypting,
    hashing or masking them.

    Attributes:
        columns: Each column's action, by column name, in the order the config declares them.
    """

    # Pydantic needs the concrete actions to parse a column. Each is tagged by `strategy`, so
    # `{strategy: encrypt, ...}` parses straight into an `EncryptColumnConfig`.
    columns: Mapping[
        str,
        Annotated[
            EncryptColumnConfig | HashColumnConfig | MaskColumnConfig,
            Field(discriminator="strategy"),
        ],
    ]


class Policy(BaseModel):
    """A single retention rule: which table and column it applies to, and what to do to a row
    once it's due.

    In the config, a policy declares its action with one of the keys `delete_row: true`,
    `soft_delete_row` or `columns`, and at most one of them. Once loaded, the policy holds that
    action in `action`. A policy can also set a `notification`, with or without an action.

    Attributes:
        table: The table the policy applies to.
        connection: The database that holds `table`.
        retention: How long a row is kept, and which column it is counted from.
        action: What to do to each due row, or `None` for a notification-only policy.
        primary_key: The column, or columns, that together identify each row. The config accepts
            one column name or a list of them. It is required when a column action reads each
            row's current value before writing it, which is the case for `encrypt`, `hash` and
            the `partial` mask.
        timezone: The IANA timezone that the retention column's values are written in, used only
            when the column carries no timezone information of its own.
        notification: Where to report the policy's due rows, if anywhere.
    """

    # `RetentionRule` is a plain class that Pydantic has no schema for. With
    # `arbitrary_types_allowed`, Pydantic accepts a `RetentionRule` by an instance check, and
    # `_parse_retention` builds one from the configured text.
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    table: str
    connection: ConnectionConfig
    retention: RetentionRule
    # Pydantic needs the concrete actions to parse one. `_parse_action` passes the action on as the
    # config writes it, a mapping whose only key is the action's config key, and that key tells
    # which action it is.
    action: (
        Annotated[
            Annotated[DeleteRowAction, Tag(DeleteRowAction.config_key())]
            | Annotated[SoftDeleteRowAction, Tag(SoftDeleteRowAction.config_key())]
            | Annotated[TransformColumnsAction, Tag(TransformColumnsAction.config_key())],
            Discriminator(Action.config_key_of),
        ]
        | None
    )
    primary_key: tuple[str, ...] | None = None
    timezone: str | None = None
    notification: NotificationConfig | None = None

    @property
    def encrypt_column_configs(self) -> list[tuple[str, EncryptColumnConfig]]:
        """The name and config of each column that this policy encrypts, in the order the config
        declares them. A policy that doesn't transform columns encrypts none."""
        column_configs = (
            self.action.columns if isinstance(self.action, TransformColumnsAction) else {}
        )
        return [
            (column_name, column_config)
            for column_name, column_config in column_configs.items()
            if isinstance(column_config, EncryptColumnConfig)
        ]

    @property
    def written_columns(self) -> list[str]:
        """The columns that this policy writes to: the columns it encrypts or masks, in the order
        the config declares them, or the column of its soft-delete mark. A policy that deletes
        rows, or only notifies, writes to none."""
        match self.action:
            case TransformColumnsAction(columns=column_configs):
                return list(column_configs)
            case SoftDeleteRowAction(soft_delete_row=soft_delete_mark):
                return [soft_delete_mark.column]
            case DeleteRowAction() | None:
                return []

    @model_validator(mode="before")
    @classmethod
    def _parse_action(cls, data: object) -> object:
        """Move the raw action, declared under `delete_row`, `soft_delete_row` or
        `columns`, into `action`. For example, `{table: t, delete_row: true}` becomes
        `{table: t, action: {delete_row: true}}`.

        Raises:
            ValueError: More than one action is set, or neither an action nor a
                `notification` is set.
        """
        # This runs on the raw YAML, before any field is validated. A malformed action is still
        # passed on as `action`, so that field validation reports it.
        if not isinstance(data, dict):
            return data
        action_keys = Action.config_keys()
        # `delete_row: false`, `soft_delete_row: null` and an empty `columns` all mean "not set".
        keys = [key for key in action_keys if data.get(key)]
        if len(keys) > 1:
            raise ValueError(f"a policy cannot set both `{keys[0]}` and `{keys[1]}`")
        if not keys and data.get("notification") is None:
            raise ValueError(
                "a policy must set either `delete_row: true`, `soft_delete_row`, `columns`, or "
                "`notification` — Doppelt never silently does nothing to due rows"
            )
        fields = {key: value for key, value in data.items() if key not in action_keys}
        return {**fields, "action": {keys[0]: data[keys[0]]} if keys else None}

    @field_validator("retention", mode="before")
    @classmethod
    def _parse_retention(cls, value: object) -> RetentionRule:
        if isinstance(value, RetentionRule):
            return value
        if not isinstance(value, str):
            # ValueError (not TypeError) so it surfaces through load_config's single error type.
            raise ValueError(  # noqa: TRY004
                "retention must be a string of the form '<n> <unit> after <column>'"
            )
        return RetentionRule.parse(value)

    @field_validator("primary_key", mode="before")
    @classmethod
    def _parse_primary_key(cls, value: object) -> object:
        if isinstance(value, str):
            return (value,)
        if isinstance(value, list | tuple) and not value:
            raise ValueError("primary_key must name at least one column")
        return value

    @model_validator(mode="after")
    def _raise_if_primary_key_needed(self) -> Policy:
        """Raise `ValueError` if `primary_key` isn't set but a column action needs it.

        The error lists every column that needs it. It suggests switching those columns to a mask
        that doesn't need `primary_key` only when all of them are masked, because encryption and
        hashing always need it.
        """
        if self.primary_key is not None or not isinstance(self.action, TransformColumnsAction):
            return self
        offending = [
            (name, column_config)
            for name, column_config in self.action.columns.items()
            if column_config.requires_primary_key
        ]
        if not offending:
            return self
        descriptions = ", ".join(
            f"`{name}` (`{column_config}`)" for name, column_config in offending
        )
        message = (
            "`primary_key` is required because these columns need to read each row's current "
            f"value before writing: {descriptions}."
        )
        if not all(isinstance(column_config, MaskColumnConfig) for _, column_config in offending):
            message += " Set `primary_key`."
        else:
            message += (
                " Either set `primary_key`, or change these columns' mask strategy to `null`, "
                "`empty`, or `literal`, which don't require it."
            )
        raise ValueError(message)


class DoppeltConfig(BaseModel):
    """Settings for Doppelt itself, under the top-level `doppelt` key.

    Attributes:
        connection: The database where Doppelt keeps its own state.
    """

    model_config = ConfigDict(frozen=True)

    connection: ConnectionConfig = Field(
        default_factory=lambda: ConnectionConfig(url=DEFAULT_DOPPELT_URL)
    )


class Config(BaseModel):
    """A whole Doppelt config file.

    Connections and channels can be declared at the top of the file, under `connections` and
    `channels`, and every policy can refer to them by their `id`. A connection or channel that a
    single policy uses can be declared inline in that policy instead, and then it needs no `id`.
    For example, these two policies use the same connection and the same channel, the first by
    reference and the second inline:

        connections:
          - id: primary_db
            url: "postgresql://db.example.com/app"
        channels:
          - id: ops-webhook
            type: webhook
            url: "https://hooks.example.com/notify"
        policies:
          - table: user_sessions
            connection: primary_db
            retention: "90 days after created_at"
            delete_row: true
            notification:
              channel: ops-webhook
          - table: user_events
            connection:
              url: "postgresql://db.example.com/app"
            retention: "1 year after created_at"
            delete_row: true
            notification:
              channel:
                type: webhook
                url: "https://hooks.example.com/notify"

    Once loaded, every policy holds its connection and channel themselves, whichever way they
    were declared.

    Attributes:
        doppelt: Settings for Doppelt itself. Nothing in Doppelt reads them at the moment.
    """

    model_config = ConfigDict(frozen=True)

    connections: tuple[ConnectionConfig, ...] = ()
    channels: tuple[ChannelConfig, ...] = ()
    policies: tuple[Policy, ...]
    doppelt: DoppeltConfig = Field(default_factory=DoppeltConfig)

    @classmethod
    def load(cls, path: Path) -> Config:
        """Load and validate the Doppelt config file at `path`.

        Raises:
            ValueError: The file isn't valid YAML, its top level isn't a mapping, or it isn't a
                valid config. The message says which, and where.
        """
        try:
            raw = yaml.safe_load(path.read_text())
        except yaml.YAMLError as error:
            raise ValueError(f"invalid YAML in {path}: {error}") from error

        if not isinstance(raw, dict):
            # ValueError (not TypeError) for consistency with this method's single error type.
            raise ValueError(f"{path}: top-level config must be a mapping")  # noqa: TRY004

        try:
            return cls.model_validate(raw)
        except Exception as error:  # pydantic.ValidationError and our own ValueErrors
            raise ValueError(f"invalid config {path}: {error}") from error

    @model_validator(mode="before")
    @classmethod
    def _resolve_references(cls, data: object) -> object:
        """Replace each connection and channel id that a policy refers to with the declaration
        that has that id, so that every policy holds its connection and channel themselves.

        Raises:
            ValueError: A declaration has no `id`, two declarations share one, or a policy
                refers to an id that isn't declared.
        """
        # This runs on the raw YAML, before any field is validated. Malformed input is left as
        # it is, so that field validation reports it.
        if not isinstance(data, dict) or not isinstance(data.get("policies"), list):
            return data
        connections = PreambleDeclarations.index(data, "connections")
        channels = PreambleDeclarations.index(data, "channels")
        policies = [
            cls._resolve_policy_references(policy, connections, channels)
            for policy in data["policies"]
        ]
        return {**data, "policies": policies}

    @staticmethod
    def _resolve_policy_references(
        policy: object, connections: PreambleDeclarations, channels: PreambleDeclarations
    ) -> object:
        """Return the raw `policy` with its `connection` and `notification.channel` ids replaced by
        the declarations they refer to. Inline declarations are left as they are."""
        if not isinstance(policy, dict):
            return policy
        referrer = f"policy for table {policy.get('table')!r}"
        connection = policy.get("connection")
        if isinstance(connection, str):
            policy = {**policy, "connection": connections.find(connection, referrer)}
        notification = policy.get("notification")
        if isinstance(notification, dict) and isinstance(notification.get("channel"), str):
            channel = channels.find(notification["channel"], referrer)
            policy = {**policy, "notification": {**notification, "channel": channel}}
        return policy

    @model_validator(mode="after")
    def _raise_if_column_written_twice(self) -> Config:
        """Raise `ValueError` if two policies write to the same column of the same table, in the
        same database. A policy writes to the columns it encrypts or masks, and to the column of
        its soft-delete mark.

        Each policy runs on its own, and the rows due for the longer retention are also due for
        the shorter one. Both policies would then write those rows on every run, and the value
        left in the column would depend on which policy the config lists last. With two
        encryption keys, the column would also end up holding values encrypted with either of
        them, and `decrypt` couldn't tell which key to use.
        """
        # A database is told apart by its url, because the same database can be declared once
        # under `connections` and once inline, and the two declarations then differ in `id`.
        written_columns = [
            (policy.connection.url, policy.table, column_name)
            for policy in self.policies
            for column_name in policy.written_columns
        ]
        duplicate_columns = [
            column for column, count in Counter(written_columns).items() if count > 1
        ]
        if duplicate_columns:
            _, table, column_name = duplicate_columns[0]
            raise ValueError(
                f"column {column_name!r} of table {table!r} is written by more than one policy"
            )
        return self

    @model_validator(mode="after")
    def _raise_if_retention_column_written(self) -> Config:
        """Raise `ValueError` if a policy writes to a column that a policy on the same table, in
        the same database, counts its retention from. This includes the policy's own retention
        column.

        Writing to a retention column changes which rows are due. For example, `mask: empty`
        writes 1970-01-01 to a timestamp, which makes the row due for every policy on the table,
        including one that deletes rows. `mask: null` takes the row out of every policy for good.
        """
        # A database is told apart by its url, as in `_raise_if_column_written_twice`.
        retention_columns = [
            (policy.connection.url, policy.table, policy.retention.column)
            for policy in self.policies
        ]
        for policy in self.policies:
            for column_name in policy.written_columns:
                if (policy.connection.url, policy.table, column_name) in retention_columns:
                    raise ValueError(
                        f"column {column_name!r} of table {policy.table!r} is a retention "
                        "column, so no policy can write to it. Writing to it would change which "
                        "rows are due."
                    )
        return self


@dataclass(frozen=True)
class PreambleDeclarations:
    """The connections, or the channels, declared in the preamble of a raw config file: under the
    top-level `connections` or `channels` key, before the policies that refer to them by id.

    Attributes:
        key: The top-level key the declarations are listed under, `connections` or `channels`.
        items: The declarations, each one exactly as the YAML file writes it (a mapping from its
            keys to their values, not yet validated), in the order the file lists them. Entries
            that aren't mappings are left out, so that field validation reports them.
    """

    key: str
    items: tuple[dict[str, object], ...]

    @classmethod
    def index(cls, raw_config: dict[str, object], key: str) -> PreambleDeclarations:
        """Collect the declarations listed under `key` in a raw config file, and check their ids.

        Args:
            raw_config: The config file as read from YAML, before validation.
            key: `connections` or `channels`.

        Returns:
            The declarations listed under `key`. There are none if the file has no `key`.

        Raises:
            ValueError: A declaration has no `id`, or two declarations share one.
        """
        listed = raw_config.get(key)
        items = (
            tuple(item for item in listed if isinstance(item, dict))
            if isinstance(listed, list)
            else ()
        )
        ids = [item.get("id") for item in items]
        if not all(ids):
            raise ValueError(f"every entry in `{key}` must have an `id`")
        duplicate_ids = [id for id, count in Counter(ids).items() if count > 1]
        if duplicate_ids:
            raise ValueError(f"duplicate id in `{key}`: {duplicate_ids[0]!r}")
        return cls(key, items)

    def find(self, id: str, referrer: str) -> dict[str, object]:
        """Return the declaration with `id`, as the YAML file writes it.

        Args:
            id: The id to look up.
            referrer: What refers to `id`, for the error message, for example
                `policy for table 'user_events'`.

        Raises:
            ValueError: No declaration has `id`.
        """
        declaration = next((item for item in self.items if item.get("id") == id), None)
        if declaration is None:
            raise ValueError(
                f"{referrer} refers to id {id!r}, which isn't declared in `{self.key}`"
            )
        return declaration


def _parse_key_source(value: object) -> object:
    """Parse a key given in the config as a URI into a `KeySource`. Any other value is returned
    as it is, for Pydantic to check."""
    if isinstance(value, str):
        return KeySource.parse(value)
    return value
