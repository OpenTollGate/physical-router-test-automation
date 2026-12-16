import os
import logging

log = logging.getLogger("tollgate.backend")

BACKEND_TYPES = ("go", "go-cdk", "rust", "rust-basic", "rust-embedded", "rust-v2")
BACKEND_CHOICES_CLI = ("go", "rust", "rust-basic", "rust-embedded", "rust-v2")


class BackendConfig:

    def __init__(self, backend_type: str | None = None):
        self.type = (backend_type
                     or os.environ.get("TOLLGATE_BACKEND", "go")).lower()
        if self.type not in BACKEND_TYPES:
            raise ValueError(f"Unknown backend: {self.type!r}. Must be one of: {', '.join(BACKEND_TYPES)}")

    @property
    def is_rust(self) -> bool:
        # Family-wide: a test asking is_rust means "the SUT is a Rust binary
        # with Rust-shaped behaviors" — under rust-basic the narrow check
        # never fired and Go-calibrated assertions ran anyway (the
        # M1-documented guard miss, resurfaced in the 2026-10-28 gates).
        # Tests that need the tollgate-rs backend specifically use == "rust".
        return self.type in ("rust", "rust-basic", "rust-embedded")

    @property
    def is_rust_family(self) -> bool:
        return self.type in ("rust", "rust-basic", "rust-embedded")

    @property
    def is_go(self) -> bool:
        return self.type in ("go", "go-cdk")

    @property
    def is_go_cdk(self) -> bool:
        return self.type == "go-cdk"

    @property
    def is_rust_basic(self) -> bool:
        return self.type == "rust-basic"

    @property
    def is_rust_embedded(self) -> bool:
        return self.type == "rust-embedded"

    @property
    def is_rust_v2(self) -> bool:
        """The current OpenTollGate/tollgate-rs node: native TollGate protocol
        (tollgated + mintd + merchantd), no HTTP captive API. Asserted through
        the control-socket snapshot instead of :2121."""
        return self.type == "rust-v2"

    @property
    def build_tags(self) -> str:
        return "cdk_wallet" if self.is_go_cdk else ""

    @property
    def needs_cgo(self) -> bool:
        return self.is_go_cdk

    @property
    def repo(self) -> str:
        if self.is_rust_v2:
            default = "OpenTollGate/tollgate-rs"
        elif self.is_rust_basic or self.is_rust_embedded:
            # felixfelix-bot/tollgate-module-basic-rust is migrating to the
            # OpenTollGate org (2026-10-20); the org repo is canonical. The
            # Amperstrand fork is ahead pending the convergence PR — point
            # TOLLGATE_BACKEND_REPO at it to test that line.
            default = "OpenTollGate/tollgate-module-basic-rust"
        elif self.is_rust:
            # is_rust is family-wide (includes rust-basic/rust-embedded);
            # keep this after their specific branches.
            default = "Amperstrand/tollgate-rs-ai-research-and-experiments"
        else:
            default = "OpenTollGate/tollgate-module-basic-go"
        return os.environ.get("TOLLGATE_BACKEND_REPO", default)

    @property
    def workflow(self) -> str:
        # Measured workflow names that actually produce the .ipk artifacts
        # deploy.py consumes (2026-10-21). The old single rust-family name
        # ("Build and Package") matched no workflow in any backend repo.
        if self.is_rust_v2:
            default = "OpenWrt Package"  # OpenTollGate/tollgate-rs
        elif self.is_rust_basic or self.is_rust_embedded:
            default = "Cross-compile + Package"  # module-basic-rust (org + Amperstrand fork)
        elif self.is_rust:
            # is_rust is family-wide; keep the generic tgrs fork last.
            default = "Release"  # tgrs fork: build-ipk matrix lives here
        else:
            default = "Build and Publish"  # tollgate-module-basic-go
        return os.environ.get("TOLLGATE_BACKEND_WORKFLOW", default)

    @property
    def config_path(self) -> str:
        if self.is_rust_v2:
            return "/etc/tollgate/tollgate.yaml"
        return "/etc/tollgate/config.json"

    @property
    def has_luci(self) -> bool:
        return self.is_go

    @property
    def has_cli_socket(self) -> bool:
        return True  # Rust V1Server now has CLI socket (Phase 2, experimental branch)

    @property
    def has_sessions_json(self) -> bool:
        return self.is_go or self.is_rust_basic or self.is_rust_embedded

    @property
    def has_embedded_portal(self) -> bool:
        return self.is_rust_embedded

    @property
    def cargo_features(self) -> str:
        return "embedded-portal" if self.is_rust_embedded else ""

    @property
    def has_config_json(self) -> bool:
        """Whether the backend uses /etc/tollgate/config.json for configuration.

        Both Go and Rust backends read config.json when present. The Rust init
        script passes ``--config /etc/tollgate/config.json`` to the binary when
        the file exists (falling back to CLI flags otherwise). We always write
        a compat config for Rust via ``_write_rust_compat_config()``.
        """
        return True

    @property
    def service_name(self) -> str:
        return "tollgate-wrt"
