"""Service layer for the GeneForge Language (GFL).

This module implements a small, deterministic domain specific language for
describing genetic circuits, plus the execution service that turns a GFL
program into a validated, assembled nucleotide sequence together with
empirically derived metrics.

Design rules honoured here:

* No scientific constants are hard coded.  Genetic code tables, stop/start
  codon sets, GC content, molecular weights and melting temperatures are all
  obtained from the installed Biopython data tables / routines.
* Optional third party engines (``pydna`` for overlap assembly, ``numpy`` for
  windowed statistics) are detected at run time.  When an engine is explicitly
  requested but missing, :class:`DependencyMissingError` is raised instead of
  silently returning a fabricated result.
* No stubs: every public entry point performs real work or raises.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__version__ = "1.0.0"

__all__ = [
    "AssemblyResult",
    "CompiledCircuit",
    "Constraint",
    "Circuit",
    "DependencyMissingError",
    "GFLProgram",
    "GFLService",
    "GFLServiceError",
    "GFLSyntaxError",
    "GFLValidationError",
    "GeneticCode",
    "PartDefinition",
    "PartReference",
    "PartRegistry",
    "RegistryPart",
    "build_arg_parser",
    "main",
    "module_available",
    "parse_gfl",
    "require_module",
    "resolve_genetic_code",
    "run_source",
]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class GFLServiceError(RuntimeError):
    """Base class for every error raised by the GFL service."""


class DependencyMissingError(GFLServiceError):
    """Raised when a required third party engine is not installed."""

    def __init__(self, module_name: str, purpose: str, extra: str = "") -> None:
        message = f"optional dependency '{module_name}' is required for {purpose}"
        if extra:
            message = f"{message} ({extra})"
        super().__init__(message)
        self.module_name = module_name
        self.purpose = purpose


class GFLSyntaxError(GFLServiceError):
    """Raised when a GFL program cannot be tokenised or parsed."""

    def __init__(
        self, message: str, line: Optional[int] = None, column: Optional[int] = None
    ) -> None:
        location = ""
        if line is not None:
            location = f" (line {line}"
            if column is not None:
                location += f", column {column}"
            location += ")"
        super().__init__(f"{message}{location}")
        self.line = line
        self.column = column


class GFLValidationError(GFLServiceError):
    """Raised when a parsed program is semantically invalid."""


# ---------------------------------------------------------------------------
# Dependency helpers
# ---------------------------------------------------------------------------


def module_available(name: str) -> bool:
    """Return ``True`` when *name* can be imported in this interpreter."""
    try:
        importlib.import_module(name)
    except Exception:
        return False
    return True


def require_module(name: str, purpose: str) -> Any:
    """Import *name* or raise :class:`DependencyMissingError`."""
    try:
        return importlib.import_module(name)
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DependencyMissingError(name, purpose, f"import failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Genetic code (resolved through Biopython's table registry)
# ---------------------------------------------------------------------------

#: Name of the genetic code used when a program does not say otherwise.  The
#: name is resolved against Biopython's table registry, never against a
#: hard coded codon table.
DEFAULT_GENETIC_CODE = "Standard"
DEFAULT_ENGINE = "auto"

#: Vocabulary of part roles understood by the GFL grammar.
PART_KINDS: Tuple[str, ...] = (
    "promoter",
    "operator",
    "rbs",
    "cds",
    "tag",
    "terminator",
    "origin",
    "custom",
)


@dataclass(frozen=True)
class GeneticCode:
    """A genetic code table resolved from the installed Biopython data."""

    name: str
    table_id: int
    stop_codons: Tuple[str, ...]
    start_codons: Tuple[str, ...]


def resolve_genetic_code(name: str = DEFAULT_GENETIC_CODE) -> GeneticCode:
    """Look up a genetic code table by *name* in Biopython's registry."""
    codon_tables = require_module("Bio.Data.CodonTable", "genetic code lookup")
    by_name = getattr(codon_tables, "unambiguous_dna_by_name", None)
    by_id = getattr(codon_tables, "unambiguous_dna_by_id", None)
    if not by_name or not by_id:
        raise GFLServiceError(
            "the installed Biopython build does not expose a genetic code table registry"
        )
    if name not in by_name:
        available = ", ".join(sorted(by_name))
        raise GFLValidationError(
            f"unknown genetic code '{name}'; available tables: {available}"
        )
    table_id = int(by_name[name])
    table = by_id[table_id]
    stops = set(getattr(table, "stop_codons", None) or ())
    stops |= set(getattr(table, "stop_codons_including_alt", None) or ())
    forward = getattr(table, "forward_table", None) or {}
    starts = tuple(sorted(codon for codon, aa in forward.items() if aa == "M"))
    return GeneticCode(
        name=name,
        table_id=table_id,
        stop_codons=tuple(sorted(stops)),
        start_codons=starts,
    )


# ---------------------------------------------------------------------------
# Tokeniser
# ---------------------------------------------------------------------------


class TokenType(Enum):
    IDENT = auto()
    STRING = auto()
    NUMBER = auto()
    LBRACE = auto()
    RBRACE = auto()
    LPAREN = auto()
    RPAREN = auto()
    COMMA = auto()
    SEMI = auto()
    COLON = auto()
    EQUALS = auto()
    ARROW = auto()
    EOF = auto()


@dataclass(frozen=True)
class Token:
    type: TokenType
    value: str
    line: int
    column: int


_PUNCTUATION: Dict[str, TokenType] = {
    "{": TokenType.LBRACE,
    "}": TokenType.RBRACE,
    "(": TokenType.LPAREN,
    ")": TokenType.RPAREN,
    ",": TokenType.COMMA,
    ";": TokenType.SEMI,
    ":": TokenType.COLON,
}

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _read_string(
    source: str, index: int, line: int, column: int
) -> Tuple[str, int, int, int]:
    quote = source[index]
    index += 1
    column += 1
    chunks: List[str] = []
    while index < len(source):
        char = source[index]
        if char == "\\":
            if index + 1 >= len(source):
                raise GFLSyntaxError(
                    "unterminated escape sequence in string literal",
                    line=line,
                    column=column,
                )
            escaped = source[index + 1]
            if escaped == "\n":
                line += 1
                column = 1
                index += 2
                continue
            chunks.append(_ESCAPES.get(escaped, escaped))
            index += 2
            column += 2
            continue
        if char == quote:
            index += 1
            column += 1
            return "".join(chunks), index, column, line
        if char == "\n":
            raise GFLSyntaxError(
                "unterminated string literal", line=line, column=column
            )
        chunks.append(char)
        index += 1
        column += 1
    raise GFLSyntaxError("unterminated string literal", line=line, column=column)


def tokenize(source: str) -> List[Token]:
    """Convert GFL *source* into a token list ending with an ``EOF`` token."""
    tokens: List[Token] = []
    line = 1
    column = 1
    index = 0
    length = len(source)
    while index < length:
        char = source[index]
        if char == "\n":
            line += 1
            column = 1
            index += 1
            continue
        if char in " \t\r":
            index += 1
            column += 1
            continue
        if char == "#":
            while index < length and source[index] != "\n":
                index += 1
            continue
        if char in _PUNCTUATION:
            tokens.append(Token(_PUNCTUATION[char], char, line, column))
            index += 1
            column += 1
            continue
        if char == "-" and source.startswith("->", index):
            tokens.append(Token(TokenType.ARROW, "->", line, column))
            index += 2
            column += 2
            continue
        if char == "=":
            tokens.append(Token(TokenType.EQUALS, "=", line, column))
            index += 1
            column += 1
            continue
        if char in "\"'":
            value, index, column, line = _read_string(source, index, line, column)
            tokens.append(Token(TokenType.STRING, value, line, column))
            continue
        match = _IDENT_RE.match(source, index)
        if match:
            text = match.group(0)
            tokens.append(Token(TokenType.IDENT, text, line, column))
            index = match.end()
            column += len(text)
            continue
        match = _NUMBER_RE.match(source, index)
        if match:
            text = match.group(0)
            tokens.append(Token(TokenType.NUMBER, text, line, column))
            index = match.end()
            column += len(text)
            continue
        raise GFLSyntaxError(
            f"unexpected character {char!r}", line=line, column=column
        )
    tokens.append(Token(TokenType.EOF, "", line, column))
    return tokens


# ---------------------------------------------------------------------------
# Program model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PartDefinition:
    kind: str
    alias: str
    part_id: str
    line: int


@dataclass(frozen=True)
class PartReference:
    kind: str
    alias: str
    part_id: str
    line: int


@dataclass(frozen=True)
class Circuit:
    name: str
    parts: Tuple[PartReference, ...]
    line: int


@dataclass(frozen=True)
class Constraint:
    name: str
    value: Any
    line: int


@dataclass(frozen=True)
class GFLProgram:
    circuits: Tuple[Circuit, ...]
    definitions: Dict[str, PartDefinition] = field(default_factory=dict)
    constraints: Dict[str, Constraint] = field(default_factory=dict)
    genetic_code: str = DEFAULT_GENETIC_CODE
    engine: str = DEFAULT_ENGINE
    requirements: Tuple[str, ...] = ()
    imports: Tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class GFLParser:
    """Recursive descent parser for the GFL grammar."""

    _KEYWORDS = frozenset(
        {"USE", "REQUIRE", "IMPORT", "DEFINE", "CIRCUIT", "CONSTRAINT"}
    )

    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.position = 0

    # -- token helpers ----------------------------------------------------

    def _peek(self) -> Token:
        return self.tokens[self.position]

    def _advance(self) -> Token:
        token = self.tokens[self.position]
        if token.type is not TokenType.EOF:
            self.position += 1
        return token

    def _skip_separators(self) -> None:
        while self._peek().type in (TokenType.SEMI, TokenType.COMMA):
            self._advance()

    def _expect(self, token_type: TokenType, description: str) -> Token:
        token = self._peek()
        if token.type is not token_type:
            raise GFLSyntaxError(
                f"expected {description}, found {token.value!r}",
                line=token.line,
                column=token.column,
            )
        return self._advance()

    def _identifier_or_string(self, description: str) -> str:
        token = self._peek()
        if token.type in (TokenType.IDENT, TokenType.STRING):
            self._advance()
            return token.value
        raise GFLSyntaxError(
            f"expected {description}, found {token.value!r}",
            line=token.line,
            column=token.column,
        )

    # -- statements -------------------------------------------------------

    def parse(self) -> GFLProgram:
        definitions: Dict[str, PartDefinition] = {}
        constraints: Dict[str, Constraint] = {}
        circuits: List[Circuit] = []
        requirements: List[str] = []
        imports: List[str] = []
        genetic_code = DEFAULT_GENETIC_CODE
        engine = DEFAULT_ENGINE

        while True:
            token = self._peek()
            if token.type is TokenType.EOF:
                break
            if token.type is not TokenType.IDENT:
                raise GFLSyntaxError(
                    f"expected a statement keyword, found {token.value!r}",
                    line=token.line,
                    column=token.column,
                )
            keyword = token.value.upper()
            if keyword not in self._KEYWORDS:
                raise GFLSyntaxError(
                    f"unknown statement '{token.value}'",
                    line=token.line,
                    column=token.column,
                )
            self._advance()

            if keyword == "USE":
                setting, value = self._setting()
                if setting == "genetic_code":
                    genetic_code = value
                elif setting == "engine":
                    engine = value
                else:
                    raise GFLSyntaxError(
                        f"unknown USE setting '{setting}'",
                        line=token.line,
                        column=token.column,
                    )
            elif keyword == "REQUIRE":
                requirements.append(self._identifier_or_string("a dependency name"))
            elif keyword == "IMPORT":
                imports.append(self._identifier_or_string("a registry path"))
            elif keyword == "DEFINE":
                definition = self._definition()
                if definition.alias in definitions:
                    raise GFLSyntaxError(
                        f"duplicate part alias '{definition.alias}'",
                        line=definition.line,
                    )
                definitions[definition.alias] = definition
            elif keyword == "CIRCUIT":
                circuits.append(self._circuit())
            elif keyword == "CONSTRAINT":
                constraint = self._constraint()
                constraints[constraint.name] = constraint

            self._skip_separators()

        return GFLProgram(
            circuits=tuple(circuits),
            definitions=definitions,
            constraints=constraints,
            genetic_code=genetic_code,
            engine=engine,
            requirements=tuple(requirements),
            imports=tuple(imports),
        )

    def _setting(self) -> Tuple[str, str]:
        token = self._peek()
        if token.type is not TokenType.IDENT:
            raise GFLSyntaxError(
                "expected a setting name after USE",
                line=token.line,
                column=token.column,
            )
        self._advance()
        return token.value.lower(), self._identifier_or_string("a setting value")

    def _definition(self) -> PartDefinition:
        token = self._peek()
        if token.type is not TokenType.IDENT or token.value.lower() not in PART_KINDS:
            raise GFLSyntaxError(
                "expected a part kind (" + ", ".join(PART_KINDS) + ")",
                line=token.line,
                column=token.column,
            )
        self._advance()
        kind = token.value.lower()
        alias = self._identifier_or_string("a part alias")
        part_id = self._identifier_or_string("a registry part identifier")
        return PartDefinition(kind=kind, alias=alias, part_id=part_id, line=token.line)

    def _circuit(self) -> Circuit:
        name = self._identifier_or_string("a circuit name")
        brace = self._expect(TokenType.LBRACE, "'{' to open the circuit body")
        items: List[PartReference] = []
        while True:
            token = self._peek()
            if token.type is TokenType.RBRACE:
                self._advance()
                break
            if token.type is TokenType.EOF:
                raise GFLSyntaxError(
                    f"unterminated circuit block '{name}'",
                    line=brace.line,
                    column=brace.column,
                )
            if token.type is not TokenType.IDENT or token.value.lower() not in PART_KINDS:
                raise GFLSyntaxError(
                    f"expected a part kind inside circuit '{name}'",
                    line=token.line,
                    column=token.column,
                )
            self._advance()
            kind = token.value.lower()
            alias = self._identifier_or_string("a part alias")
            part_id = alias
            if self._peek().type is TokenType.ARROW:
                self._advance()
                part_id = self._identifier_or_string("a registry part identifier")
            items.append(
                PartReference(kind=kind, alias=alias, part_id=part_id, line=token.line)
            )
            self._skip_separators()
        return Circuit(name=name, parts=tuple(items), line=brace.line)

    def _constraint(self) -> Constraint:
        token = self._peek()
        if token.type is not TokenType.IDENT:
            raise GFLSyntaxError(
                "expected a constraint name", line=token.line, column=token.column
            )
        self._advance()
        name = token.value.lower()
        separator = self._peek()
        if separator.type in (TokenType.EQUALS, TokenType.COLON):
            self._advance()
        value_token = self._peek()
        if value_token.type is TokenType.NUMBER:
            self._advance()
            text = value_token.value
            if "." in text or "e" in text.lower():
                value: Any = float(text)
            else:
                value = int(text)
        elif value_token.type in (TokenType.IDENT, TokenType.STRING):
            self._advance()
            value = value_token.value
        else:
            raise GFLSyntaxError(
                f"expected a value for constraint '{name}'",
                line=value_token.line,
                column=value_token.column,
            )
        return Constraint(name=name, value=value, line=token.line)


def parse_gfl(source: str) -> GFLProgram:
    """Parse GFL *source* without touching any third party engine."""
    return GFLParser(source).parse()


# ---------------------------------------------------------------------------
# Part registry
# ---------------------------------------------------------------------------

_SEQUENCE_RE = re.compile(r"^[ACGTRYKMSWBDHVNacgtrykmswbdhvn-]+$")


def _validate_sequence(sequence: str, part_id: str) -> None:
    if not sequence:
        raise GFLValidationError(f"part '{part_id}' has an empty sequence")
    if not _SEQUENCE_RE.match(sequence):
        raise GFLValidationError(
            f"part '{part_id}' contains characters outside the IUPAC nucleotide alphabet"
        )


@dataclass(frozen=True)
class RegistryPart:
    part_id: str
    kind: str
    sequence: str
    description: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


def _registry_part_from_mapping(
    part_id: str, spec: Mapping[str, Any], default_kind: str
) -> RegistryPart:
    if not part_id:
        raise GFLServiceError("registry entry is missing an 'id' field")
    sequence = spec.get("sequence") or spec.get("seq") or ""
    kind = str(spec.get("kind") or default_kind).lower()
    if kind not in PART_KINDS:
        raise GFLServiceError(
            f"registry part '{part_id}' declares unknown kind '{kind}'"
        )
    metadata = dict(spec.get("metadata") or {})
    return RegistryPart(
        part_id=part_id,
        kind=kind,
        sequence=str(sequence),
        description=str(spec.get("description", "")),
        metadata=metadata,
    )


class PartRegistry:
    """An in-memory collection of validated parts keyed by identifier."""

    def __init__(self, parts: Iterable[RegistryPart] = (), source: str = "<memory>") -> None:
        self.source = source
        self._parts: Dict[str, RegistryPart] = {}
        for part in parts:
            self.add(part)

    def add(self, part: RegistryPart) -> None:
        if not part.part_id:
            raise GFLValidationError("registry parts must have a non-empty identifier")
        if part.kind not in PART_KINDS:
            raise GFLValidationError(
                f"part '{part.part_id}' declares unknown kind '{part.kind}'"
            )
        if part.part_id in self._parts:
            raise GFLValidationError(
                f"duplicate part identifier '{part.part_id}' in registry '{self.source}'"
            )
        _validate_sequence(part.sequence, part.part_id)
        self._parts[part.part_id] = part

    def get(self, part_id: str) -> RegistryPart:
        try:
            return self._parts[part_id]
        except KeyError:
            known = ", ".join(sorted(self._parts)[:12]) or "<empty>"
            raise GFLValidationError(
                f"unknown part '{part_id}'; registry '{self.source}' contains: {known}"
            ) from None

    def __contains__(self, part_id: object) -> bool:
        return part_id in self._parts

    def __iter__(self):
        return iter(self._parts.values())

    def __len__(self) -> int:
        return len(self._parts)

    # -- loaders ----------------------------------------------------------

    @classmethod
    def from_json(cls, path: Union[str, Path]) -> "PartRegistry":
        path = Path(path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise GFLServiceError(f"cannot read registry '{path}': {exc}") from exc
        except json.JSONDecodeError as exc:
            raise GFLServiceError(f"registry '{path}' is not valid JSON: {exc}") from exc

        if isinstance(payload, Mapping):
            entries: Any = payload.get("parts", payload)
        else:
            entries = payload

        parts: List[RegistryPart] = []
        if isinstance(entries, Mapping):
            for part_id, spec in entries.items():
                if not isinstance(spec, Mapping):
                    raise GFLServiceError(
                        f"registry '{path}': entry '{part_id}' is not an object"
                    )
                parts.append(_registry_part_from_mapping(str(part_id), spec, "custom"))
        elif isinstance(entries, list):
            for spec in entries:
                if not isinstance(spec, Mapping):
                    raise GFLServiceError(
                        f"registry '{path}' contains a non-object entry"
                    )
                part_id = str(spec.get("id") or spec.get("part_id") or "")
                parts.append(_registry_part_from_mapping(part_id, spec, "custom"))
        else:
            raise GFLServiceError(f"registry '{path}' has an unsupported structure")
        return cls(parts, source=str(path))

    @classmethod
    def from_fasta(cls, path: Union[str, Path]) -> "PartRegistry":
        path = Path(path)
        seqio = require_module("Bio.SeqIO", "FASTA registry parsing")
        try:
            records = list(seqio.parse(str(path), "fasta"))
        except Exception as exc:
            raise GFLServiceError(f"cannot parse FASTA registry '{path}': {exc}") from exc

        parts: List[RegistryPart] = []
        for record in records:
            part_id = record.id or record.name
            if not part_id:
                raise GFLServiceError(f"FASTA record without identifier in '{path}'")
            metadata = {str(k): v for k, v in (record.annotations or {}).items()}
            kind = str(metadata.pop("kind", "custom")).lower()
            if kind not in PART_KINDS:
                raise GFLServiceError(
                    f"FASTA record '{part_id}' in '{path}' declares unknown kind '{kind}'"
                )
            parts.append(
                RegistryPart(
                    part_id=str(part_id),
                    kind=kind,
                    sequence=str(record.seq),
                    description=str(record.description or ""),
                    metadata=metadata,
                )
            )
        return cls(parts, source=str(path))

    @classmethod
    def load(cls, path: Union[str, Path]) -> "PartRegistry":
        path = Path(path)
        if not path.exists():
            raise GFLServiceError(f"registry '{path}' does not exist")
        suffix = path.suffix.lower()
        if suffix == ".json":
            return cls.from_json(path)
        if suffix in (".fa", ".fasta", ".fna", ".ffn", ".faa"):
            return cls.from_fasta(path)
        try:
            return cls.from_json(path)
        except GFLServiceError:
            return cls.from_fasta(path)


# ---------------------------------------------------------------------------
# Execution results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CompiledCircuit:
    name: str
    parts: Tuple[RegistryPart, ...]
    references: Tuple[PartReference, ...]
    constraints: Dict[str, Constraint] = field(default_factory=dict)


@dataclass
class AssemblyResult:
    circuit: str
    engine: str
    sequence: str
    parts: Tuple[Dict[str, Any], ...]
    metrics: Dict[str, Any]
    translations: Dict[str, Any]
    constraints: Dict[str, Any]
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "circuit": self.circuit,
            "engine": self.engine,
            "sequence": self.sequence,
            "length_nt": len(self.sequence),
            "parts": [dict(part) for part in self.parts],
            "metrics": dict(self.metrics),
            "translations": {
                alias: dict(payload) for alias, payload in self.translations.items()
            },
            "constraints": dict(self.constraints),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class GFLService:
    """Compile and execute GFL programs against a validated part registry."""

    def __init__(
        self,
        registry: Optional[PartRegistry] = None,
        genetic_code: str = DEFAULT_GENETIC_CODE,
        engine: str = DEFAULT_ENGINE,
        gc_window: int = 100,
        allow_fallback: bool = True,
    ) -> None:
        if gc_window < 1:
            raise ValueError("gc_window must be a positive integer")
        self.genetic_code = resolve_genetic_code(genetic_code)
        self.registry = registry if registry is not None else PartRegistry()
        self.engine = self._select_engine(engine)
        self.gc_window = int(gc_window)
        self.allow_fallback = bool(allow_fallback)

    # -- engine selection -------------------------------------------------

    @staticmethod
    def _select_engine(requested: str) -> str:
        name = (requested or "auto").strip().lower()
        if name in ("", "auto"):
            return "pydna" if module_available("pydna") else "biopython"
        if name == "pydna":
            require_module("pydna", "overlap based assembly engine")
            return "pydna"
        if name in ("biopython", "concatenate", "simple"):
            return "biopython"
        raise GFLValidationError(
            f"unknown assembly engine '{requested}'; use 'auto', 'pydna' or 'biopython'"
        )

    @staticmethod
    def available_engines() -> Tuple[str, ...]:
        engines = ["biopython"]
        if module_available("pydna"):
            engines.append("pydna")
        return tuple(engines)

    @staticmethod
    def available_genetic_codes() -> Tuple[str, ...]:
        codon_tables = require_module("Bio.Data.CodonTable", "genetic code lookup")
        by_name = getattr(codon_tables, "unambiguous_dna_by_name", None)
        if not by_name:
            raise GFLServiceError(
                "the installed Biopython build does not expose a genetic code registry"
            )
        return tuple(sorted(by_name))

    # -- parsing / compilation -------------------------------------------

    def parse_source(self, source: str) -> GFLProgram:
        return GFLParser(source).parse()

    def _check_requirements(self, requirements: Sequence[str]) -> None:
        for name in requirements:
            if not module_available(name):
                raise DependencyMissingError(
                    name, "declared by the GFL program via REQUIRE"
                )

    def _merge_imports(self, imports: Sequence[str]) -> PartRegistry:
        if not imports:
            return self.registry
        merged = PartRegistry(list(self.registry), source=self.registry.source)
        seen = {part.part_id for part in merged}
        for entry in imports:
            path = Path(entry)
            if not path.exists():
                raise GFLServiceError(f"imported registry '{entry}' does not exist")
            for part in PartRegistry.load(path):
                if part.part_id in seen:
                    continue
                merged.add(part)
                seen.add(part.part_id)
        return merged

    def compile_program(
        self, program: GFLProgram, registry: Optional[PartRegistry] = None
    ) -> Tuple[CompiledCircuit, ...]:
        if not program.circuits:
            raise GFLValidationError("the GFL program does not define any circuit")
        registry = registry if registry is not None else self.registry
        compiled: List[CompiledCircuit] = []
        for circuit in program.circuits:
            if not circuit.parts:
                raise GFLValidationError(
                    f"circuit '{circuit.name}' does not contain any parts"
                )
            parts: List[RegistryPart] = []
            for reference in circuit.parts:
                part_id = reference.part_id
                definition = program.definitions.get(reference.alias)
                if definition is not None:
                    if definition.kind != reference.kind:
                        raise GFLValidationError(
                            f"circuit '{circuit.name}': alias '{reference.alias}' is "
                            f"defined as '{definition.kind}' but used as '{reference.kind}'"
                        )
                    part_id = definition.part_id
                part = registry.get(part_id)
                if part.kind != reference.kind:
                    raise GFLValidationError(
                        f"circuit '{circuit.name}': part '{part.part_id}' is registered "
                        f"as '{part.kind}' but used as '{reference.kind}'"
                    )
                parts.append(part)
            compiled.append(
                CompiledCircuit(
                    name=circuit.name,
                    parts=tuple(parts),
                    references=circuit.parts,
                    constraints=dict(program.constraints),
                )
            )
        return tuple(compiled)

    # -- execution --------------------------------------------------------

    def execute_source(self, source: str) -> Dict[str, AssemblyResult]:
        program = self.parse_source(source)
        self._check_requirements(program.requirements)
        registry = self._merge_imports(program.imports)
        compiled = self.compile_program(program, registry)
        results: Dict[str, AssemblyResult] = {}
        for circuit in compiled:
            results[circuit.name] = self._run_compiled(
                circuit, program.genetic_code, program.engine
            )
        return results

    def run_file(self, path: Union[str, Path]) -> Dict[str, AssemblyResult]:
        path = Path(path)
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GFLServiceError(f"cannot read GFL program '{path}': {exc}") from exc
        return self.execute_source(source)

    def _validate_layout(self, compiled: CompiledCircuit) -> None:
        kinds = [part.kind for part in compiled.parts]
        if kinds[0] != "promoter":
            raise GFLValidationError(
                f"circuit '{compiled.name}' must start with a promoter, "
                f"found '{kinds[0]}'"
            )
        if kinds[-1] != "terminator":
            raise GFLValidationError(
                f"circuit '{compiled.name}' must end with a terminator, "
                f"found '{kinds[-1]}'"
            )
        if "cds" not in kinds:
            raise GFLValidationError(
                f"circuit '{compiled.name}' does not contain a coding sequence"
            )

    def translate(self, sequence: str, code: Optional[GeneticCode] = None) -> str:
        code = code if code is not None else self.genetic_code
        bio_seq = require_module("Bio.Seq", "translation")
        return str(bio_seq.Seq(sequence).translate(table=code.table_id))

    def _cds_issues(self, sequence: str, code: GeneticCode) -> List[str]:
        issues: List[str] = []
        upper = sequence.upper()
        if len(upper) % 3 != 0:
            issues.append(f"length {len(upper)} is not a multiple of three")
        if upper[:3] not in code.start_codons:
            issues.append(f"does not start with a known start codon ({upper[:3]})")
        if not code.stop_codons or upper[-3:] not in code.stop_codons:
            issues.append("does not end with a stop codon")
        if len(upper) % 3 == 0:
            try:
                protein = self.translate(upper, code)
            except Exception as exc:
                issues.append(f"translation failed: {exc}")
            else:
                internal = protein[:-1].count("*") if protein.endswith("*") else protein.count("*")
                if internal:
                    issues.append(f"contains {internal} internal stop codon(s)")
        return issues

    def _assemble(
        self, parts: Sequence[RegistryPart], engine: str, warnings: List[str]
    ) -> Tuple[str, str]:
        if engine == "pydna":
            try:
                return self._assemble_with_pydna(parts), "pydna"
            except DependencyMissingError:
                raise
            except Exception as exc:
                if not self.allow_fallback:
                    raise GFLServiceError(f"pydna assembly failed: {exc}") from exc
                warnings.append(
                    f"pydna assembly failed ({exc}); fell back to direct concatenation"
                )
        return self._assemble_by_concatenation(parts), "biopython"

    def _assemble_by_concatenation(self, parts: Sequence[RegistryPart]) -> str:
        bio_seq = require_module("Bio.Seq", "sequence concatenation")
        joined = None
        for part in parts:
            piece = bio_seq.Seq(str(part.sequence).upper())
            joined = piece if joined is None else joined + piece
        return "" if joined is None else str(joined)

    def _assemble_with_pydna(self, parts: Sequence[RegistryPart]) -> str:
        dseq_module = require_module("pydna.dseq", "overlap based assembly engine")
        assembly_module = require_module("pydna.assembly", "overlap based assembly engine")
        dseqs = [dseq_module.Dseq(str(part.sequence).upper()) for part in parts]
        assembly = assembly_module.GenscriptAssembly(dseqs)
        assembled = assembly.assemble()
        if isinstance(assembled, (list, tuple)):
            if not assembled:
                raise GFLServiceError("pydna returned an empty assembly")
            assembled = assembled[0]
        if hasattr(assembled, "seq"):
            return str(assembled.seq)
        return str(assembled)

    def _windowed_gc(self, sequence: str) -> List[float]:
        window = self.gc_window
        if not sequence:
            return []
        indicators = [1 if char in "GCgc" else 0 for char in sequence]
        if len(indicators) < window:
            return [sum(indicators) / len(indicators)]
        if module_available("numpy"):
            numpy = require_module("numpy", "windowed GC statistics")
            array = numpy.asarray(indicators, dtype=float)
            kernel = numpy.ones(window, dtype=float)
            return [float(value) / window for value in numpy.convolve(array, kernel, mode="valid")]
        totals = [sum(indicators[:window])]
        for index in range(window, len(indicators)):
            totals.append(totals[-1] + indicators[index] - indicators[index - window])
        return [value / window for value in totals]

    def _metrics(self, sequence: str, warnings: List[str]) -> Dict[str, Any]:
        seq_utils = require_module("Bio.SeqUtils", "sequence metrics")
        gc_module = require_module("Bio.SeqUtils.GC", "GC content")
        melting_module = require_module("Bio.SeqUtils.MeltingTemp", "melting temperature")

        metrics: Dict[str, Any] = {"length_nt": len(sequence)}
        try:
            metrics["gc_fraction"] = float(gc_module.GC(sequence))
        except Exception as exc:
            metrics["gc_fraction"] = None
            warnings.append(f"GC content unavailable: {exc}")
        try:
            metrics["molecular_weight_da"] = float(
                seq_utils.molecular_weight(sequence, seq_type="dna")
            )
        except Exception as exc:
            metrics["molecular_weight_da"] = None
            warnings.append(f"molecular weight unavailable: {exc}")
        try:
            metrics["melting_temperature_c"] = float(melting_module.Tm_NN(sequence))
        except Exception as exc:
            metrics["melting_temperature_c"] = None
            warnings.append(
                f"nearest-neighbour melting temperature unavailable: {exc}"
            )
        metrics["gc_window_nt"] = self.gc_window
        metrics["windowed_gc"] = self._windowed_gc(sequence)
        return metrics

    def _apply_constraints(
        self,
        compiled: CompiledCircuit,
        sequence: str,
        metrics: Mapping[str, Any],
    ) -> Dict[str, Any]:
        applied: Dict[str, Any] = {}
        length = len(sequence)
        gc = metrics.get("gc_fraction")
        for name, constraint in compiled.constraints.items():
            value = constraint.value
            if name in ("max_length", "min_length"):
                limit = float(value)
                applied[name] = limit
                if name == "max_length" and length > limit:
                    raise GFLValidationError(
                        f"circuit '{compiled.name}' violates {name}={limit:g} "
                        f"(length {length})"
                    )
                if name == "min_length" and length < limit:
                    raise GFLValidationError(
                        f"circuit '{compiled.name}' violates {name}={limit:g} "
                        f"(length {length})"
                    )
            elif name in ("max_gc_fraction", "min_gc_fraction"):
                if gc is None:
                    raise GFLValidationError(
                        f"cannot evaluate '{name}': GC content could not be computed"
                    )
                limit = float(value)
                applied[name] = limit
                if name == "max_gc_fraction" and gc > limit:
                    raise GFLValidationError(
                        f"circuit '{compiled.name}' violates {name}={limit:g} "
                        f"(GC {gc:.4f})"
                    )
                if name == "min_gc_fraction" and gc < limit:
                    raise GFLValidationError(
                        f"circuit '{compiled.name}' violates {name}={limit:g} "
                        f"(GC {gc:.4f})"
                    )
            elif name in ("require_start_codon", "require_stop_codon"):
                codon = str(value).upper()
                applied[name] = codon
                coding = [part for part in compiled.parts if part.kind == "cds"]
                if not coding:
                    raise GFLValidationError(
                        f"constraint '{name}' requires a coding sequence"
                    )
                for part in coding:
                    observed = part.sequence[:3].upper()
                    if name == "require_stop_codon":
                        observed = part.sequence[-3:].upper()
                    if observed != codon:
                        raise GFLValidationError(
                            f"circuit '{compiled.name}': part '{part.part_id}' "
                            f"{name} expects {codon}, found {observed}"
                        )
            else:
                raise GFLValidationError(f"unsupported constraint '{name}'")
        return applied

    def _run_compiled(
        self, compiled: CompiledCircuit, genetic_code_name: str, engine_name: str
    ) -> AssemblyResult:
        self._validate_layout(compiled)
        code = resolve_genetic_code(genetic_code_name)
        engine = self._select_engine(engine_name)
        warnings: List[str] = []

        sequence, used_engine = self._assemble(compiled.parts, engine, warnings)
        metrics = self._metrics(sequence, warnings)
        applied = self._apply_constraints(compiled, sequence, metrics)

        offsets: List[int] = []
        cursor = 0
        for part in compiled.parts:
            offsets.append(cursor)
            cursor += len(part.sequence)
        if used_engine == "pydna" and len(sequence) != cursor:
            warnings.append(
                f"pydna assembly length {len(sequence)} differs from the summed part "
                f"length {cursor} (overlap trimming)"
            )

        part_records: List[Dict[str, Any]] = []
        translations: Dict[str, Any] = {}
        for reference, part, offset in zip(compiled.references, compiled.parts, offsets):
            part_records.append(
                {
                    "alias": reference.alias,
                    "kind": part.kind,
                    "part_id": part.part_id,
                    "length_nt": len(part.sequence),
                    "offset": offset,
                    "description": part.description,
                }
            )
            if part.kind != "cds":
                continue
            issues = self._cds_issues(part.sequence, code)
            protein: Optional[str] = None
            if len(part.sequence) % 3 == 0:
                try:
                    protein = self.translate(part.sequence, code)
                except Exception as exc:
                    issues.append(f"translation failed: {exc}")
            translations[reference.alias] = {
                "part_id": part.part_id,
                "length_aa": len(protein) if protein is not None else None,
                "protein": protein,
                "issues": issues,
            }
            for issue in issues:
                warnings.append(f"cds '{reference.alias}': {issue}")

        return AssemblyResult(
            circuit=compiled.name,
            engine=used_engine,
            sequence=sequence,
            parts=tuple(part_records),
            metrics=metrics,
            translations=translations,
            constraints=applied,
            warnings=warnings,
        )

    # -- reporting --------------------------------------------------------

    def export_report(self, results: Mapping[str, AssemblyResult]) -> Dict[str, Any]:
        return {
            "service": "geneforgelang.api.gfl_service",
            "version": __version__,
            "genetic_code": self.genetic_code.name,
            "assembly_engine": self.engine,
            "registry": {
                "source": self.registry.source,
                "parts": len(self.registry),
            },
            "circuits": {name: result.to_dict() for name, result in results.items()},
        }


# ---------------------------------------------------------------------------
# Convenience helpers and CLI
# ---------------------------------------------------------------------------


def run_source(
    source: str,
    registry: Optional[PartRegistry] = None,
    genetic_code: str = DEFAULT_GENETIC_CODE,
    engine: str = DEFAULT_ENGINE,
) -> Dict[str, AssemblyResult]:
    """Parse and execute *source* with a freshly constructed service."""
    service = GFLService(registry=registry, genetic_code=genetic_code, engine=engine)
    return service.execute_source(source)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gfl",
        description="Execute GeneForge Language (GFL) programs.",
    )
    parser.add_argument("--source", "-s", help="path to a GFL program file")
    parser.add_argument("--code", "-c", help="inline GFL program text")
    parser.add_argument("--registry", "-r", help="path to a JSON or FASTA part registry")
    parser.add_argument(
        "--genetic-code", default=DEFAULT_GENETIC_CODE, help="genetic code table name"
    )
    parser.add_argument(
        "--engine", default=DEFAULT_ENGINE, help="assembly engine: auto, pydna or biopython"
    )
    parser.add_argument(
        "--gc-window", type=int, default=100, help="window size for windowed GC analysis"
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="emit the JSON report"
    )
    parser.add_argument("--output", "-o", help="write the report to this path")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if bool(args.source) == bool(args.code):
        parser.error("provide exactly one of --source or --code")

    try:
        if args.code:
            source = args.code
        else:
            path = Path(args.source)
            try:
                source = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise GFLServiceError(f"cannot read GFL program '{path}': {exc}") from exc

        registry = PartRegistry.load(args.registry) if args.registry else None
        service = GFLService(
            registry=registry,
            genetic_code=args.genetic_code,
            engine=args.engine,
            gc_window=args.gc_window,
        )
        results = service.execute_source(source)
        report = service.export_report(results)
        payload = json.dumps(report, indent=2, sort_keys=True, default=str)
    except GFLServiceError as exc:
        print(f"gfl: error: {exc}", file=sys.stderr)
        return 1

    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
