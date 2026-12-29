"""Runtime configuration.

Boundary validation, same discipline as the pipeline: a misconfigured service
fails at startup with a named field rather than at the first request with a
stack trace.
"""

from __future__ import annotations

import os
from typing import Any

from pydantic import Field, PostgresDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX = "API_"


class Settings(BaseSettings):
    """Everything the service reads from its environment."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        # Not "forbid". The .env file is shared with tooling — `neon env pull`
        # writes DATABASE_URL, DATABASE_URL_UNPOOLED and NEON_BRANCH into it —
        # and every one of those is an extra this service has no field for, so
        # "forbid" turns a routine credential refresh into a startup crash.
        # Ignoring them costs nothing the prefix was not already buying: an
        # unprefixed DATABASE_URL cannot populate database_url (the source only
        # matches API_*, so it is still a missing-field error), and a
        # misspelled API_* variable is caught by the validator below.
        extra="ignore",
        frozen=True,
        # Read for local runs only. Deployed environments inject real
        # variables, and the deployed database password comes from Secret
        # Manager rather than any file — a credential in a Cloud Run
        # environment variable is readable by anyone with console access and
        # shows up in `gcloud run services describe`.
        env_file=".env",
        env_file_encoding="utf-8",
        # A validation error quotes the value it rejected, and one of these
        # values is a password. The field name is enough to fix a mistake.
        hide_input_in_errors=True,
    )

    # Kept out of repr for the same reason: settings get printed by loggers,
    # debuggers and tracebacks, none of which should carry the password.
    database_url: PostgresDsn = Field(repr=False)
    # Neon's pooled endpoint does its own pooling, so a large client-side pool
    # multiplies connections rather than reusing them. Cloud Run scales by
    # process; the per-process pool stays deliberately small.
    pool_size: int = Field(default=5, ge=1, le=20)
    pool_max_overflow: int = Field(default=2, ge=0, le=10)
    pool_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # A read that has run this long is a query nobody is still waiting for.
    statement_timeout_ms: int = Field(default=5_000, ge=100, le=60_000)

    default_page_size: int = Field(default=20, ge=1, le=100)
    max_page_size: int = Field(default=100, ge=1, le=500)

    # An MCP result lands directly in a model's context window, so this is a
    # context-budget decision rather than a database one — which is why it is
    # far lower than max_page_size.
    mcp_max_results: int = Field(default=50, ge=1, le=100)
    mcp_default_results: int = Field(default=10, ge=1, le=50)

    # Hosts the MCP transport will answer for. Its DNS-rebinding protection
    # rejects anything else with 421, which is correct and invisible locally:
    # a test client always arrives as 127.0.0.1, a deployed one never does.
    #
    # The ":*" forms matter: a client sends Host as "127.0.0.1:8000", port
    # included, so a bare "127.0.0.1" never matches and every local request is
    # rejected with 421. Deployed hosts arrive without a port and need the bare
    # form.
    #
    # Cloud Run publishes two hostnames per service and a third for each
    # revision tag. MCP was refusing the second one with 421 for as long as it
    # existed, unnoticed, because nothing had reason to call it — until a
    # staging deploy did. Deployed hostnames are supplied by
    # deploy/service.conf; these defaults only have to make a local run work.
    mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"]
    )

    # Whether to offer the MCP server-to-client SSE stream on GET /mcp.
    #
    # False, because this server pushes nothing: stateless_http, every tool
    # request-response, no subscriptions, progress or sampling. The stream was
    # opened and held anyway, and Cloud Run bills a request for its duration —
    # 61 seconds a connection, reopened immediately, 57 an hour around the
    # clock. A service with no minimum instances was billed as always-on for a
    # stream carrying nothing.
    #
    # Turn this back on in the same change that adds anything server-initiated.
    # A pushing server that answers 405 here would simply never deliver, and
    # nothing would fail loudly enough to notice.
    mcp_offer_server_stream: bool = False

    # The public key that lets the "Who says?" page offer TensorPass's free
    # answers. Public by design: it is written into the page and works only on
    # the domain it was made for. Empty leaves the chat working for a visitor
    # who brings their own AI account. The pattern is what makes it safe to
    # write into HTML.
    tensorpass_site_key: str = Field(default="", pattern=r"^(tpk_[A-Za-z0-9_-]+)?$")

    # The role a caller-supplied SQL query runs as. Set empty only where the
    # role cannot be provisioned; the query then runs with this service's own
    # grants and the allowlist becomes the sole table boundary.
    sql_readonly_role: str = "catalogue_readonly"

    # A per-instance ceiling on an unauthenticated surface. Not an edge limit:
    # Cloud Run runs many processes and each counts on its own, so the real
    # ceiling is this times the instance count. It exists to stop one caller
    # exhausting one instance's five-connection pool, which an agent in a retry
    # loop does by accident.
    #
    # 120/minute is generous for a human browsing and cheap for the service;
    # the burst is what absorbs a page that fires several requests at once.
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10_000)
    rate_limit_burst: int = Field(default=30, ge=1, le=1_000)

    # Lower than the REST budget, because an MCP call can carry a
    # caller-supplied query and a REST call runs one we wrote.
    #
    # But not much lower, and the burst especially not. 30/minute with a burst
    # of 10 was sized as though tool calls arrive one at a time. They do not: a
    # single agent turn is a handshake plus a dozen calls in a few seconds, and
    # the first deploy of this limiter answered the smoke test's second MCP
    # session with 429. The limiter is here to stop a runaway retry loop, not
    # to price ordinary agent work — a burst that a normal conversation trips
    # is not a safety margin, it is an outage.
    #
    # Cost per call is already bounded elsewhere: statement_timeout caps a slow
    # query and MAX_ROWS caps a large answer, so a minute's worth of calls
    # cannot run away even at this rate.
    mcp_rate_limit_per_minute: int = Field(default=60, ge=1, le=10_000)
    mcp_rate_limit_burst: int = Field(default=25, ge=1, le=1_000)

    # How many proxy hops append to X-Forwarded-For. Counted from the right,
    # because the left of that header is whatever the caller typed. Cloud Run
    # appends one. Set it to 0 to key on the peer address and ignore the header
    # entirely, which is correct when nothing sits in front of this.
    #
    # Too high and every caller shares a bucket keyed on a proxy, making the
    # limit global; too low and the key is attacker-supplied, making it free to
    # evade.
    rate_limit_trusted_proxies: int = Field(default=1, ge=0, le=5)

    readiness_cache_seconds: float = Field(default=60.0, ge=0, le=300)
    log_level: str = Field(default="INFO")

    @field_validator("log_level")
    @classmethod
    def _known_level(cls, value: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = value.upper()
        if upper not in allowed:
            msg = f"log_level must be one of {sorted(allowed)}"
            raise ValueError(msg)
        return upper

    @model_validator(mode="after")
    def _page_sizes_agree(self) -> Settings:
        if self.default_page_size > self.max_page_size:
            msg = "default_page_size cannot exceed max_page_size"
            raise ValueError(msg)
        if self.mcp_default_results > self.mcp_max_results:
            msg = "mcp_default_results cannot exceed mcp_max_results"
            raise ValueError(msg)
        return self

    @model_validator(mode="before")
    @classmethod
    def _reject_unknown_prefixed_variables(cls, data: Any) -> Any:
        """Fail on an ``API_*`` variable that matches no field.

        ``extra="forbid"`` cannot catch these: the environment source only ever
        reads variables it already has a field for, so a typo like
        ``API_POOL_SIZ`` is silently ignored and the default is used instead —
        the service starts, looks healthy, and is misconfigured.
        """
        known = {f"{ENV_PREFIX}{name.upper()}" for name in cls.model_fields}
        unknown = sorted(
            name
            for name in os.environ
            if name.upper().startswith(ENV_PREFIX) and name.upper() not in known
        )
        if unknown:
            msg = f"unknown {ENV_PREFIX}* environment variables: {', '.join(unknown)}"
            raise ValueError(msg)
        return data

    def async_database_url(self) -> str:
        """The URL with the async driver SQLAlchemy needs.

        Operators paste whatever their provider hands them, which is a
        ``postgresql://`` URL carrying libpq query parameters. Both halves of
        that need translating, and the second half only fails against a real
        hosted database:

        * ``postgresql://`` becomes ``postgresql+asyncpg://``.
        * ``sslmode=require`` becomes ``ssl=require``. asyncpg has no
          ``sslmode`` argument and raises ``TypeError`` at connect time — but
          only where TLS is actually in play, so a local container never sees
          it and a managed provider always does.

        ``channel_binding`` is dropped for the same reason: libpq understands
        it, asyncpg does not, and asyncpg negotiates it automatically anyway.
        """
        url = str(self.database_url)
        for prefix in ("postgresql+psycopg://", "postgresql+asyncpg://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+asyncpg://" + url[len(prefix) :]
                break

        base, separator, query = url.partition("?")
        if not separator:
            return base

        translated: list[str] = []
        for parameter in query.split("&"):
            name, _, value = parameter.partition("=")
            if name == "sslmode":
                # Dropping it instead would silently downgrade to plaintext
                # against a provider that requires TLS.
                translated.append(f"ssl={value}")
            elif name == "channel_binding":
                continue
            elif parameter:
                translated.append(parameter)

        return f"{base}?{'&'.join(translated)}" if translated else base
