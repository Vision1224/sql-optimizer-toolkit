"""Bounded, DTD-free ShowPlan XML loading."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class PlanError(ValueError):
    """A plan could not be loaded or is not a supported ShowPlan document."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class XmlLimits:
    max_file_bytes: int = 20 * 1024 * 1024
    max_elements: int = 200_000
    max_depth: int = 256

    def __post_init__(self) -> None:
        if self.max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be positive")
        if self.max_elements <= 0:
            raise ValueError("max_elements must be positive")
        if self.max_depth <= 0:
            raise ValueError("max_depth must be positive")


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_FORBIDDEN_MARKUP = ("<!doctype", "<!entity")


def _contains_forbidden_markup(data: bytes) -> bool:
    lowered = data.lower()
    for token in _FORBIDDEN_MARKUP:
        if token.encode("ascii") in lowered:
            return True
        if token.encode("utf-16-le") in lowered or token.encode("utf-16-be") in lowered:
            return True
    return False


def _read_bytes(source: str | Path | bytes, limits: XmlLimits) -> tuple[bytes, str]:
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source)
        name = "<bytes>"
        if len(data) > limits.max_file_bytes:
            raise PlanError("plan_too_large", f"plan exceeds max_file_bytes={limits.max_file_bytes}")
        return data, name
    path = Path(source)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PlanError("plan_not_found", f"cannot read plan: {exc.strerror}") from None
    if size > limits.max_file_bytes:
        raise PlanError("plan_too_large", f"plan exceeds max_file_bytes={limits.max_file_bytes}")
    try:
        with path.open("rb") as handle:
            data = handle.read(limits.max_file_bytes + 1)
    except OSError as exc:
        raise PlanError("plan_not_found", f"cannot read plan: {exc.strerror}") from None
    if len(data) > limits.max_file_bytes:
        raise PlanError("plan_too_large", f"plan exceeds max_file_bytes={limits.max_file_bytes}")
    return data, str(path)


def _validate_tree(root: ET.Element, limits: XmlLimits) -> None:
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > limits.max_elements:
            raise PlanError("plan_too_complex", f"plan exceeds max_elements={limits.max_elements}")
        if depth > limits.max_depth:
            raise PlanError("plan_too_deep", f"plan exceeds max_depth={limits.max_depth}")
        for child in element:
            stack.append((child, depth + 1))


def load_plan_xml(
    source: str | Path | bytes,
    *,
    limits: XmlLimits | None = None,
    source_name: str | None = None,
) -> tuple[ET.Element, str]:
    """Load ShowPlan XML after enforcing size, depth, and DTD/ENTITY bans."""
    active = limits or XmlLimits()
    data, detected_name = _read_bytes(source, active)
    if not data.strip():
        raise PlanError("invalid_xml", "plan file is empty")
    if _contains_forbidden_markup(data):
        raise PlanError("unsafe_xml", "DOCTYPE and ENTITY declarations are not allowed")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        # Some tools save UTF-8 bytes while leaving an encoding="utf-16"
        # declaration. The bytes are valid UTF-8, so retry as text, where the
        # declaration is ignored. A genuinely broken document still fails.
        try:
            root = ET.fromstring(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ET.ParseError):
            line, column = exc.position
            raise PlanError("invalid_xml", f"XML parse error at line {line}, column {column}") from None
    if local_name(root.tag) != "ShowPlanXML":
        raise PlanError("unsupported_plan", "root element is not ShowPlanXML")
    _validate_tree(root, active)
    return root, source_name or detected_name
