from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, cast, get_args

from .features import parse_features

# Matches the default in geometry_diagrams/strategies/base.py and recipe.py
_DEFAULT_MODEL = "anthropic:claude-sonnet-4-6"
_DEFAULT_SELECTOR_MODEL = "anthropic:claude-haiku-4-5-20251001"

EDIT_GENERATION_MODES: tuple[str, ...] = (
    "full_rewrite", "patch", "search_replace", "hashline", "line_number",
)

PrismBaseLabelMode = Literal["center", "leader", "caption"]


def validate_display_width(width: int | None) -> int | None:
    if width is not None and (type(width) is not int or width <= 0):
        raise ValueError("display_width_px must be a positive integer")
    return width


def validate_prism_base_label_mode(mode: str) -> PrismBaseLabelMode:
    modes = get_args(PrismBaseLabelMode)
    if mode not in modes:
        raise ValueError(f"prism_base_label_mode must be one of {', '.join(modes)}, got {mode!r}")
    return cast(PrismBaseLabelMode, mode)


_TRUE_STRINGS = frozenset({"1", "true", "yes", "on"})


def env_bool(name: str, default: bool = False) -> bool:
    """A boolean env var: 1/true/yes/on (any case, surrounding space ignored) is true;
    unset falls back to `default`; anything else is false."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUE_STRINGS


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def validate_edit_generation_mode(mode: str) -> str:
    """Return `mode` if it is a known edit generation mode, else raise ValueError listing them."""
    if mode not in EDIT_GENERATION_MODES:
        raise ValueError(
            f"Unknown edit_generation_mode: {mode!r} (expected one of: "
            f"{', '.join(EDIT_GENERATION_MODES)})"
        )
    return mode


def validate_sandbox_timeout(value: object) -> float:
    """Return `value` as a float if it is a finite number greater than 0, else raise ValueError."""
    try:
        seconds = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ValueError(
            f"sandbox_timeout_seconds must be a finite number greater than 0, got {value!r}"
        ) from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(
            f"sandbox_timeout_seconds must be a finite number greater than 0, got {value!r}"
        )
    return seconds

def validate_max_attempts(max_attempts: "int | None") -> "int | None":
    """None (the strategy default) or an int >= 1; anything else raises ValueError."""
    if max_attempts is not None and (isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1):
        raise ValueError(f"max_attempts must be an integer >= 1 or None, got {max_attempts!r}")
    return max_attempts


@dataclass
class GeometryConfig:
    """Configuration for the geometry diagram pipeline.

    All fields fall back to environment variables, then to hardcoded defaults.
    API keys (ANTHROPIC_API_KEY, OPENAI_API_KEY, GOOGLE_API_KEY) are NOT managed
    here — they are read by the LangChain SDKs directly from the environment.
    """

    renderer: Literal["tikz", "svg"] = "tikz"
    strategy: Literal["recipe", "python_full", "structured"] = "recipe"
    model: str = _DEFAULT_MODEL
    selector_model: str = _DEFAULT_SELECTOR_MODEL
    renderer_url: Optional[str] = None  # None → TikZRenderer reads TIKZ_RENDERER_URL / localhost:8001
    font_family: str = "NunitoSans"
    embed_fonts: bool = False
    # Debug-only, SVGRenderer-specific: also emit (hidden, tagged
    # data-implicit="true") SVG elements for defs that a tick/arc mark
    # references but that never got their own Draw op -- e.g. a segment
    # auto-created to anchor a tick on a triangle side already drawn via
    # the triangle's outline. For interactive-inspector tooling; not used
    # by the strategies/evals pipeline itself.
    debug_show_implicit: bool = False
    # search_replace is the recommended default as of 2026-08-12, per a
    # cross-model eval comparison (Claude Sonnet, Gemma, DeepSeek V4
    # Flash, nvidia/nemotron-3.5-lightning) that found it won or tied for
    # best on every model tested. patch/hashline/line_number remain
    # fully functional for comparison but are no longer recommended for
    # new usage (see each module's docstring). full_rewrite is a
    # separate, always-works baseline — not part of this comparison.
    edit_generation_mode: Literal["full_rewrite", "patch", "search_replace", "hashline", "line_number"] = "search_replace"
    hash_algorithm: Literal["blake2s", "xxhash"] = "blake2s"
    # Matches python_full.py's SANDBOX_TIMEOUT_SECONDS (only used by PythonFullStrategy) —
    # 2.5s leaves ~1.5s of margin over the heaviest real construction timed there while
    # bounding the CPU cost of an adversarial script. Override per-deployment if the host
    # is slower/faster than the machine that value was tuned on.
    sandbox_timeout_seconds: float = 2.5
    # Enabled feature groups (see geometry_diagrams/features.py); empty = every
    # opt-in group off. Env: GEOMETRY_FEATURES, comma-separated (e.g. "solids").
    features: frozenset[str] = frozenset()
    # Application-supplied text appended to every strategy's generation system
    # prompt (never to the user's description) as a delimited trailing section.
    # None or empty leaves the prompts unchanged.
    extra_instructions: Optional[str] = None
    # python_full only (a ValueError for other strategies; no effect on edit turns).
    # use_pre_assert_step: one extra LLM call before generation proposes geometric
    #   invariants, filtered into advisory context for the script writer (costs tokens).
    #   Env: GEOMETRY_USE_PRE_ASSERT_STEP.
    # verify_labels_in_canvas: retry when a rendered label extends past the viewBox.
    #   Only meaningful with renderer="svg" (a no-op under tikz). Env: GEOMETRY_VERIFY_LABELS_IN_CANVAS.
    use_pre_assert_step: bool = False
    verify_labels_in_canvas: bool = False
    # Chat-model constructor kwargs (e.g. {"temperature": 0, "timeout": 60, "max_tokens": 8000})
    # applied to every model a run builds, below an explicit kwarg and above the per-model
    # defaults from register_model_options. No env var: it is a dict.
    model_options: dict[str, Any] = field(default_factory=dict)
    # Generation attempts per run, replacing each strategy's default of 3. None = the default.
    # Env: GEOMETRY_MAX_ATTEMPTS. An edit turn in a mode other than full_rewrite is always one attempt.
    max_attempts: Optional[int] = None
    # What to do about a right-angle mark or angle label that contradicts the drawn angle
    # (ir/angle_audit.py). Every strategy; env GEOMETRY_ANGLE_CHECK.
    #   "off":   do not audit.
    #   "warn":  report a mismatch above angle_tolerance_deg as a warning (the default).
    #   "retry": the same, and a mismatch above angle_fail_tolerance_deg also fails the attempt,
    #            so the strategy retries with it in the prompt; smaller ones stay warnings.
    # On a python_full edit "retry" holds the edited script to it (full_rewrite retries, the
    # single-call modes fail the edit), never the stored script the edit starts from.
    # Tolerances are degrees; env GEOMETRY_ANGLE_TOLERANCE_DEG / GEOMETRY_ANGLE_FAIL_TOLERANCE_DEG.
    angle_check: str = "warn"
    angle_tolerance_deg: float = 1.0
    angle_fail_tolerance_deg: float = 5.0
    # What to do about a label that shows a number the request does not state, in practice a
    # computed answer on the figure (ir/answer_audit.py). Every strategy; env GEOMETRY_ANSWER_CHECK.
    #   "off": do not audit. "warn": report it as a warning (the default).
    #   "retry": also fail the attempt, so the strategy retries with it in the prompt.
    # On a python_full edit the request is the edit request plus the labels the stored figure
    # already shows, so numbers already on the figure count as stated.
    answer_check: str = "warn"
    # SVG only. Leader and caption keep a fitting label inside a visible base.
    prism_base_label_mode: PrismBaseLabelMode = "center"

    # SVG only. Permits wrapping labelled panels into rows.
    display_width_px: int | None = None

    def angle_policy(self):
        """The ir.angle_audit.AnglePolicy for these fields, or None when they are all the
        defaults (so strategy calls keep their shape). Raises ValueError on a bad value."""
        from .ir.angle_audit import AnglePolicy

        policy = AnglePolicy(self.angle_check, self.angle_tolerance_deg, self.angle_fail_tolerance_deg)
        return None if policy == AnglePolicy() else policy

    def validate_answer_check(self) -> str:
        """The answer_check mode, or ValueError listing the valid ones."""
        from .ir.answer_audit import ANSWER_CHECK_MODES

        if self.answer_check not in ANSWER_CHECK_MODES:
            raise ValueError(
                f"answer_check must be one of {', '.join(ANSWER_CHECK_MODES)}, got {self.answer_check!r}"
            )
        return self.answer_check

    @classmethod
    def from_env(cls) -> "GeometryConfig":
        """Build config from environment variables with hardcoded fallbacks."""
        edit_mode = validate_edit_generation_mode(os.environ.get("GEOMETRY_EDIT_MODE", "search_replace"))
        timeout = validate_sandbox_timeout(os.environ.get("GEOMETRY_SANDBOX_TIMEOUT_SECONDS", "2.5"))
        cfg = cls(
            renderer=os.environ.get("GEOMETRY_RENDERER", os.environ.get("RENDERER", "tikz")),  # type: ignore[arg-type]
            strategy=os.environ.get("GEOMETRY_STRATEGY", "recipe"),  # type: ignore[arg-type]
            model=os.environ.get("GEOMETRY_MODEL", os.environ.get("MODEL", _DEFAULT_MODEL)),
            selector_model=os.environ.get("GEOMETRY_SELECTOR_MODEL", _DEFAULT_SELECTOR_MODEL),
            renderer_url=os.environ.get("TIKZ_RENDERER_URL") or None,
            font_family=os.environ.get("DIAGRAM_FONT_FAMILY", "NunitoSans"),
            embed_fonts=env_bool("DIAGRAM_EMBED_FONTS"),
            prism_base_label_mode=validate_prism_base_label_mode(
                os.environ.get("DIAGRAM_PRISM_BASE_LABEL_MODE", "center").strip().lower()
            ),
            debug_show_implicit=env_bool("DIAGRAM_DEBUG_SHOW_IMPLICIT"),
            edit_generation_mode=edit_mode,  # type: ignore[arg-type]
            hash_algorithm=os.environ.get("GEOMETRY_HASH_ALGORITHM", "blake2s"),  # type: ignore[arg-type]
            sandbox_timeout_seconds=timeout,
            features=parse_features(os.environ.get("GEOMETRY_FEATURES", "")),
            use_pre_assert_step=env_bool("GEOMETRY_USE_PRE_ASSERT_STEP"),
            verify_labels_in_canvas=env_bool("GEOMETRY_VERIFY_LABELS_IN_CANVAS"),
            max_attempts=validate_max_attempts(
                int(os.environ["GEOMETRY_MAX_ATTEMPTS"]) if os.environ.get("GEOMETRY_MAX_ATTEMPTS") else None
            ),
            angle_check=os.environ.get("GEOMETRY_ANGLE_CHECK", "warn").strip().lower(),
            angle_tolerance_deg=_env_float("GEOMETRY_ANGLE_TOLERANCE_DEG", 1.0),
            angle_fail_tolerance_deg=_env_float("GEOMETRY_ANGLE_FAIL_TOLERANCE_DEG", 5.0),
            answer_check=os.environ.get("GEOMETRY_ANSWER_CHECK", "warn").strip().lower(),
        )
        cfg.angle_policy()  # fail on a bad value here, where the environment is read
        cfg.validate_answer_check()
        return cfg


def resolve_config(
    base: Optional[GeometryConfig] = None,
    *,
    renderer: Optional[str] = None,
    strategy: Optional[str] = None,
    model: Optional[str] = None,
    selector_model: Optional[str] = None,
    renderer_url: Optional[str] = None,
    font_family: Optional[str] = None,
    prism_base_label_mode: Optional[PrismBaseLabelMode] = None,
    display_width_px: int | None = None,
    edit_generation_mode: Optional[str] = None,
    hash_algorithm: Optional[str] = None,
    sandbox_timeout_seconds: Optional[float] = None,
    features: "Optional[frozenset[str] | set[str] | str]" = None,
    extra_instructions: Optional[str] = None,
    use_pre_assert_step: Optional[bool] = None,
    verify_labels_in_canvas: Optional[bool] = None,
    model_options: Optional[dict] = None,
    max_attempts: Optional[int] = None,
    angle_check: Optional[str] = None,
    angle_tolerance_deg: Optional[float] = None,
    angle_fail_tolerance_deg: Optional[float] = None,
    answer_check: Optional[str] = None,
) -> GeometryConfig:
    """Merge explicit kwargs on top of a base config (or env defaults)."""
    cfg = base if base is not None else GeometryConfig.from_env()
    validate_edit_generation_mode(edit_generation_mode or cfg.edit_generation_mode)
    validate_sandbox_timeout(
        sandbox_timeout_seconds if sandbox_timeout_seconds is not None else cfg.sandbox_timeout_seconds
    )
    resolved = GeometryConfig(
        renderer=renderer or cfg.renderer,  # type: ignore[arg-type]
        strategy=strategy or cfg.strategy,  # type: ignore[arg-type]
        model=model or cfg.model,
        selector_model=selector_model or cfg.selector_model,
        renderer_url=renderer_url if renderer_url is not None else cfg.renderer_url,
        font_family=font_family or cfg.font_family,
        prism_base_label_mode=validate_prism_base_label_mode(
            cfg.prism_base_label_mode if prism_base_label_mode is None else prism_base_label_mode
        ),
        display_width_px=validate_display_width(
            cfg.display_width_px if display_width_px is None else display_width_px
        ),
        embed_fonts=cfg.embed_fonts,
        debug_show_implicit=cfg.debug_show_implicit,
        edit_generation_mode=edit_generation_mode or cfg.edit_generation_mode,  # type: ignore[arg-type]
        hash_algorithm=hash_algorithm or cfg.hash_algorithm,  # type: ignore[arg-type]
        sandbox_timeout_seconds=(
            sandbox_timeout_seconds if sandbox_timeout_seconds is not None else cfg.sandbox_timeout_seconds
        ),
        features=frozenset(features) if features is not None and not isinstance(features, str)
        else (parse_features(features) if features is not None else cfg.features),
        extra_instructions=extra_instructions if extra_instructions is not None else cfg.extra_instructions,
        use_pre_assert_step=use_pre_assert_step if use_pre_assert_step is not None else cfg.use_pre_assert_step,
        verify_labels_in_canvas=(
            verify_labels_in_canvas if verify_labels_in_canvas is not None else cfg.verify_labels_in_canvas
        ),
        model_options=dict(model_options) if model_options is not None else dict(cfg.model_options),
        max_attempts=validate_max_attempts(max_attempts if max_attempts is not None else cfg.max_attempts),
        angle_check=angle_check if angle_check is not None else cfg.angle_check,
        angle_tolerance_deg=angle_tolerance_deg if angle_tolerance_deg is not None else cfg.angle_tolerance_deg,
        angle_fail_tolerance_deg=(
            angle_fail_tolerance_deg if angle_fail_tolerance_deg is not None else cfg.angle_fail_tolerance_deg
        ),
        answer_check=answer_check if answer_check is not None else cfg.answer_check,
    )
    resolved.validate_answer_check()
    resolved.angle_policy()  # a bad angle_check or tolerance raises here, not mid-run
    return resolved
