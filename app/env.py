"""
All environment variables should be pulled from this file.

- We want loud, obvious errors when a variable doesn't exist in production that should
- Vars should be typed as strictly as possible
- Vars should be sourced close to where they are used (this is why we aren't using pydantic-settings)
- If a consumer wants an ENV to be optional, they should use `loose_env`.

This is a separate, simple module, to avoid circular imports.
"""

import typing
from urllib.parse import urlparse

from environs import Env
from marshmallow import ValidationError, validate


def _make_strict_str() -> typing.Any:
    """
    Mirrors environs' own _field2method pattern: return Any so the class-level
    FieldMethod[str] annotation from the parent is preserved for type checkers.
    """

    _parent_str = Env.__dict__["str"]

    def method(self, name: str, default=..., **kwargs):
        """
        Returns a string environment variable, enforcing strict validation unless 'validate' is explicitly provided.

        If 'validate' is not in kwargs, adds a validator requiring non-empty, stripped strings.
        If 'validate' is in kwargs (even None), disables strict validation.
        """

        should_strip = False

        if "validate" not in kwargs:
            should_strip = True

            def _strict_validator(value):
                if not isinstance(value, str):
                    value = str(value)
                stripped = value.strip()
                if not stripped:
                    raise ValidationError(
                        f"{name} must not be empty or whitespace-only"
                    )

            kwargs["validate"] = _strict_validator

        # If validate IS in kwargs (even if None), we respect it.
        # If validate=None passed, marshmallow does no validation.

        val = _parent_str(self, name, default=default, **kwargs)

        if should_strip and isinstance(val, str):
            return val.strip()

        return val

    return method


def _make_base_url() -> typing.Any:
    """
    Require http(s) + trailing slash to normalize service-like URL extraction from the ENV.

    Mirrors environs' own _field2method pattern: return Any so FieldMethod[str] is preserved.
    """
    _parent_str = Env.__dict__["str"]

    def method(self, name: str, default=..., **kwargs):
        def _base_url_validator(value):
            if not isinstance(value, str):
                value = str(value)

            validate.URL(schemes={"http", "https"}, require_tld=True)(value)

            parsed = urlparse(value)
            if parsed.path not in ("", "/"):
                raise ValidationError(f"{name} must not include a path")
            if parsed.params or parsed.query or parsed.fragment:
                raise ValidationError(
                    f"{name} must not include params, query, or fragment"
                )
            if not value.endswith("/"):
                raise ValidationError(f"{name} must end with /")

        kwargs.setdefault("validate", _base_url_validator)
        return _parent_str(self, name, default=default, **kwargs)

    return method


class StrictEnv(Env):
    """
    Environs that automatically enforces stripped + non-empty strings by default.
    """

    # these wrappers are not FieldMethod instances, so they cannot keep the parent FieldMethod annotation
    str: typing.Any = _make_strict_str()
    base_url: typing.Any = _make_base_url()


def _make_loose_method(method_name: str) -> typing.Any:
    "mirrors environs' own _field2method pattern: return Any so FieldMethod[T] annotations are preserved"

    parent_method = Env.__dict__[method_name]

    def method(self, name: str, default=..., **kwargs):
        if default is ...:
            default = None
        return parent_method(self, name, default=default, **kwargs)

    return method


class LooseEnv(Env):
    """
    Environs where missing variables return None by default with no strict validation.

    Use `loose_env` for optional variables. Use `env` (StrictEnv) for required ones.
    """

    # missing optional values return None, which FieldMethod[T] does not model for no-default calls
    str: typing.Any = _make_loose_method("str")
    bool: typing.Any = _make_loose_method("bool")
    int: typing.Any = _make_loose_method("int")


env = StrictEnv()
"Use for required environment variables — raises if missing or empty."

loose_env = LooseEnv()
"Use for optional environment variables — returns None if missing."
