"""SDRF-Proteomics Sample Metadata Auditor.

Inspired by the community SDRF-Proteomics curation workflow (PRIDE / iProX / MassIVE):

1. Enforces valid ProteomeXchange/PRIDE/iProX/MassIVE dataset accessions and
   cross-checks the accession prefix against the declared repository.
2. Enforces non-empty, well-formed source citations (PMID, DOI, or PX record)
   to prevent fabricated sample or raw file names.
3. Validates required sample-to-raw-file fields and optional by-reference
   artifact handles via :class:`NumericProvenanceAuditor`.
4. Optionally screens quantitative evidence (per-sample measurement profiles)
   for degenerate, duplicated, or copy-pasted quantification using the real
   ``scipy.stats`` engine.  The statistical screen fails closed: when ``scipy``
   is unavailable or incomplete a :class:`DependencyMissingError` is raised
   instead of emitting a simulated or hard-coded result.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Mapping, Sequence

from geneforgelang.core.gftypes import ProteomicsRepository, SDRFMetadataContract
from geneforgelang.core.numeric_provenance import NumericProvenanceAuditor

__all__ = [
    "DependencyMissingError",
    "QuantitativeDegeneracyReport",
    "SDRFAuditReport",
    "SampleMetadataAuditor",
]


class DependencyMissingError(RuntimeError):
    """Raised when a scientific engine required by an audit is unavailable.

    Audits fail closed: a missing or incomplete engine is never silently
    replaced by a simulated, cached, or hard-coded result.
    """


# --- accession / citation grammar ------------------------------------------------
# The digit counts below are identifier-grammar constraints taken from the
# ProteomeXchange accession scheme and the DOI registration syntax; they are not
# physical or scientific constants.
_ACCESSION_PATTERN = re.compile(r"^(PXD|IPX|MSV|RPXD)[0-9]{6,}$")
_ACCESSION_PREFIX_PATTERN = re.compile(r"^(PXD|IPX|MSV|RPXD)")
_SYNTHETIC_PLACEHOLDER_PATTERN = re.compile(
    r"^(placeholder|dummy|fake|todo|tbd|unknown|sample_?x+|test_?file)",
    re.IGNORECASE,
)
_DOI_TOKEN_PATTERN = re.compile(r"(?<![\w./])10\.\d{4,9}/[^\s,;]+")
_DOI_FULL_PATTERN = re.compile(r"^10\.\d{4,9}/\S+$")
_PMID_PATTERN = re.compile(r"^\d+$")
_PMID_PREFIX_PATTERN = re.compile(r"^pmid[:\s]*", re.IGNORECASE)

_VALID_REPOSITORIES = {r.value for r in ProteomicsRepository}

# Accession prefixes are only cross-checked against repository aliases that are
# unambiguous.  Unknown repository identifiers are skipped here because they are
# already validated against the ProteomicsRepository enum.
_REPOSITORY_ACCESSION_PREFIXES: dict[str, tuple[str, ...]] = {
    "pxd": ("PXD",),
    "pride": ("PXD",),
    "proteomexchange": ("PXD",),
    "px": ("PXD",),
    "ipx": ("IPX",),
    "iprox": ("IPX",),
    "msv": ("MSV",),
    "massive": ("MSV",),
    "rpxd": ("RPXD",),
}


# --- scientific engine loading (fail closed) ------------------------------------
_REQUIRED_SCIPY_ROUTINES = ("variation", "spearmanr")
_SCIPY_ENGINE: tuple[ModuleType, str] | None = None


def _require_scipy() -> tuple[ModuleType, str]:
    """Return ``(scipy.stats, scipy.__version__)`` or fail closed.

    Raises
    ------
    DependencyMissingError
        If ``scipy`` cannot be imported, exposes no version identity, or lacks
        the routines required by the quantitative degeneracy screen.
    """
    global _SCIPY_ENGINE
    if _SCIPY_ENGINE is None:
        try:
            import scipy
            from scipy import stats
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise DependencyMissingError(
                "scipy is required for the quantitative SDRF degeneracy screen "
                "(scipy.stats.variation / scipy.stats.spearmanr). Install scipy "
                "(e.g. `pip install scipy`) or omit `quantitative_profiles`."
            ) from exc

        version = getattr(scipy, "__version__", None)
        if not version:
            raise DependencyMissingError(
                "the installed scipy distribution does not expose __version__; "
                "refusing to audit quantitative evidence without a verifiable "
                "engine identity."
            )

        missing = [name for name in _REQUIRED_SCIPY_ROUTINES if not hasattr(stats, name)]
        if missing:
            raise DependencyMissingError(
                "the installed scipy.stats is missing required routines: "
                f"{', '.join(missing)}; refusing to audit quantitative evidence "
                "without a complete scientific engine."
            )

        _SCIPY_ENGINE = (stats, str(version))
    return _SCIPY_ENGINE


# --- reports ---------------------------------------------------------------------
@dataclass
class SDRFAuditReport:
    """Deterministic audit report for an SDRFMetadataContract."""

    contract_id: str
    accession: str
    passed: bool
    sample_count: int
    violations: list[str] = field(default_factory=list)
    verification_hash: str = ""
    evidence_status: str = "SDRF_METADATA_VERIFIED"

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "contract_id": self.contract_id,
            "accession": self.accession,
            "passed": self.passed,
            "sample_count": self.sample_count,
            "violations": list(self.violations),
            "verification_hash": self.verification_hash,
            "evidence_status": self.evidence_status,
        }


@dataclass
class QuantitativeDegeneracyReport:
    """Deterministic report for the optional quantitative degeneracy screen.

    The engine version is recorded for provenance but deliberately excluded from
    the verification digest so that hashes stay reproducible across environments.
    """

    evaluated_samples: int
    passed: bool
    invalid_profiles: list[str] = field(default_factory=list)
    degenerate_profiles: list[str] = field(default_factory=list)
    duplicated_profiles: list[str] = field(default_factory=list)
    rank_duplicated_pairs: list[str] = field(default_factory=list)
    engine: str = ""
    engine_version: str = ""
    verification_hash: str = ""

    def as_violations(self) -> list[str]:
        """Flatten every finding into audit violation strings."""
        return [
            *self.invalid_profiles,
            *self.degenerate_profiles,
            *self.duplicated_profiles,
            *self.rank_duplicated_pairs,
        ]

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "evaluated_samples": self.evaluated_samples,
            "passed": self.passed,
            "invalid_profiles": list(self.invalid_profiles),
            "degenerate_profiles": list(self.degenerate_profiles),
            "duplicated_profiles": list(self.duplicated_profiles),
            "rank_duplicated_pairs": list(self.rank_duplicated_pairs),
            "engine": self.engine,
            "engine_version": self.engine_version,
            "verification_hash": self.verification_hash,
        }


# --- auditor ---------------------------------------------------------------------
class SampleMetadataAuditor:
    """Deterministic auditor for SDRF sample metadata and anti-invention invariants."""

    @classmethod
    def audit(
        cls,
        contract: SDRFMetadataContract,
        *,
        quantitative_profiles: Mapping[str, Sequence[float]] | None = None,
    ) -> SDRFAuditReport:
        """Audit an SDRFMetadataContract for accession, citation, and sample integrity.

        Parameters
        ----------
        contract:
            The SDRF metadata contract under audit.
        quantitative_profiles:
            Optional mapping of sample source name -> measured values (for
            example log-intensities or identified peptide counts per raw file).
            When supplied, the profiles are screened with ``scipy.stats`` for
            degenerate, duplicated, or copy-pasted quantification.  Omitting it
            keeps the audit purely structural and does not require scipy.
        """
        violations: list[str] = []

        accession = contract.accession.strip()
        if not accession or not _ACCESSION_PATTERN.match(accession):
            violations.append(
                f"Invalid proteomics accession '{accession}'. "
                "Expected ProteomeXchange-style accession (PXD/IPX/MSV/RPXD followed by >=6 digits)."
            )

        repo_str = (
            contract.repository.value
            if isinstance(contract.repository, ProteomicsRepository)
            else str(contract.repository).strip().lower()
        )
        if repo_str not in _VALID_REPOSITORIES:
            violations.append(f"Invalid repository '{repo_str}'. Must be one of {sorted(_VALID_REPOSITORIES)}.")

        prefix_match = _ACCESSION_PREFIX_PATTERN.match(accession)
        expected_prefixes = _REPOSITORY_ACCESSION_PREFIXES.get(repo_str)
        if prefix_match is not None and expected_prefixes is not None:
            prefix = prefix_match.group(1)
            if prefix not in expected_prefixes:
                violations.append(
                    f"Accession '{accession}' carries the '{prefix}' prefix, which is not issued by "
                    f"repository '{repo_str}' (expected one of {', '.join(expected_prefixes)})."
                )

        if contract.require_source_citations and not contract.source_citations:
            violations.append(
                "source_citations must be non-empty when require_source_citations is True "
                "(cite PMID, DOI, or ProteomeXchange record)."
            )

        for citation in contract.source_citations or ():
            message = cls._validate_citation(str(citation))
            if message is not None:
                violations.append(message)

        if not contract.samples:
            violations.append("samples must contain at least one SDRFSampleEntry.")

        labels: list[str] = []
        for idx, sample in enumerate(contract.samples):
            raw_source = sample.source_name if isinstance(sample.source_name, str) else ""
            labels.append(raw_source.strip() or f"sample_{idx}")

        for idx, sample in enumerate(contract.samples):
            label = labels[idx]
            for field_name, val in (
                ("source_name", sample.source_name),
                ("organism", sample.organism),
                ("assay_name", sample.assay_name),
                ("data_file", sample.data_file),
            ):
                if not isinstance(val, str):
                    violations.append(
                        f"Sample '{label}' field '{field_name}' must be a string, "
                        f"got {type(val).__name__}."
                    )
                    continue
                cleaned = val.strip()
                if not cleaned:
                    violations.append(f"Sample '{label}' is missing required field '{field_name}'.")
                elif _SYNTHETIC_PLACEHOLDER_PATTERN.match(cleaned):
                    violations.append(
                        f"Sample '{label}' field '{field_name}' uses placeholder value '{cleaned}'; "
                        "never invent sample or file names."
                    )

            if sample.artifact_ref is not None and not NumericProvenanceAuditor.is_valid_reference(sample.artifact_ref):
                violations.append(
                    f"Sample '{label}' has invalid artifact_ref; expected ArtifactRef or '${{step.output}}' handle."
                )

        if quantitative_profiles is not None:
            violations.extend(cls._audit_quantitative_labels(contract, labels, quantitative_profiles))

        passed = len(violations) == 0
        payload = json.dumps(
            {
                "contract_id": contract.contract_id,
                "accession": accession,
                "repository": repo_str,
                "sample_count": len(contract.samples),
                "violations": violations,
                "passed": passed,
            },
            sort_keys=True,
        )
        verification_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        return SDRFAuditReport(
            contract_id=contract.contract_id,
            accession=accession,
            passed=passed,
            sample_count=len(contract.samples),
            violations=violations,
            verification_hash=verification_hash,
            evidence_status="SDRF_METADATA_VERIFIED" if passed else "SDRF_METADATA_REJECTED",
        )

    # -- citation grammar ---------------------------------------------------------
    @staticmethod
    def _validate_citation(citation: str) -> str | None:
        """Return a violation message for a malformed citation, else ``None``.

        Free-text citations are accepted (they cannot be resolved offline), but
        any citation that *claims* to be a PMID or DOI must be well formed.
        """
        text = citation.strip()
        if not text:
            return (
                "source_citations contains an empty entry; every citation must identify "
                "a PMID, DOI, or ProteomeXchange record."
            )

        if _ACCESSION_PATTERN.match(text):
            return None

        doi_match = _DOI_TOKEN_PATTERN.search(text)
        if doi_match is not None:
            doi = doi_match.group(0).rstrip(".,;:")
            if not _DOI_FULL_PATTERN.match(doi):
                return (
                    f"citation '{text}' contains a malformed DOI '{doi}'; "
                    "expected the form '10.<registrant>/<suffix>'."
                )
            return None

        pmid_candidate = _PMID_PREFIX_PATTERN.sub("", text).strip()
        if _PMID_PREFIX_PATTERN.match(text) and not _PMID_PATTERN.match(pmid_candidate):
            return (
                f"citation '{text}' declares a PMID but '{pmid_candidate}' is not a numeric "
                "PubMed identifier."
            )

        return None

    # -- quantitative degeneracy screen ------------------------------------------
    @classmethod
    def _audit_quantitative_labels(
        cls,
        contract: SDRFMetadataContract,
        labels: Sequence[str],
        profiles: Mapping[str, Sequence[float]],
    ) -> list[str]:
        """Bind quantitative profiles to SDRF samples and screen them."""
        violations: list[str] = []
        known_labels = set(labels)
        profile_keys = {str(key) for key in profiles}

        for key in sorted(profile_keys - known_labels):
            violations.append(
                f"quantitative profile '{key}' does not correspond to any SDRF sample "
                f"(known source names: {sorted(known_labels) or '<none>'})."
            )

        report = cls.audit_quantitative_evidence(profiles)
        violations.extend(report.as_violations())

        for label in sorted(known_labels):
            if label not in profile_keys:
                violations.append(
                    f"sample '{label}' has no quantitative evidence profile; every audited "
                    "sample must be backed by measured quantification."
                )

        return violations

    @classmethod
    def audit_quantitative_evidence(
        cls,
        profiles: Mapping[str, Sequence[float]],
    ) -> QuantitativeDegeneracyReport:
        """Screen per-sample measurement profiles for fabricated quantification.

        Uses the real ``scipy.stats`` engine (``variation`` for the coefficient of
        variation and ``spearmanr`` for rank-duplication detection).  Raises
        :class:`DependencyMissingError` when the engine is unavailable.
        """
        stats, version = _require_scipy()

        report = QuantitativeDegeneracyReport(
            evaluated_samples=0,
            passed=True,
            engine="scipy.stats",
            engine_version=version,
        )

        # Spearman's rho is degenerate (+/-1) for fewer than three observations,
        # so rank-duplication screening requires at least three measurements.
        min_rank_observations = 3

        valid: dict[str, tuple[float, ...]] = {}
        for label, raw in profiles.items():
            name = str(label)
            try:
                values = tuple(float(value) for value in raw)
            except (TypeError, ValueError) as exc:
                report.invalid_profiles.append(
                    f"quantitative profile '{name}' is not a sequence of real numbers ({exc})."
                )
                continue

            if not values:
                report.invalid_profiles.append(
                    f"quantitative profile '{name}' is empty; measured quantification is required."
                )
                continue

            if not all(math.isfinite(value) for value in values):
                report.invalid_profiles.append(
                    f"quantitative profile '{name}' contains non-finite values (NaN/Inf); "
                    "fabricated or unresolvable quantification is rejected."
                )
                continue

            if len(values) < 2:
                report.invalid_profiles.append(
                    f"quantitative profile '{name}' holds a single observation; "
                    "measurement variability cannot be established."
                )
                continue

            coefficient_of_variation = float(stats.variation(values))
            if coefficient_of_variation == 0.0:
                report.degenerate_profiles.append(
                    f"quantitative profile '{name}' is constant (coefficient of variation = 0); "
                    "a flat profile indicates copy-pasted or invented quantification."
                )
                continue

            valid[name] = values

        report.evaluated_samples = len(valid)

        by_values: dict[tuple[float, ...], list[str]] = {}
        for name, values in valid.items():
            by_values.setdefault(values, []).append(name)
        for names in by_values.values():
            if len(names) > 1:
                report.duplicated_profiles.append(
                    "quantitative profiles are identical for samples "
                    f"{', '.join(sorted(names))}; duplicated measurements must not be invented."
                )

        ordered_names = sorted(valid)
        for i, first in enumerate(ordered_names):
            for second in ordered_names[i + 1 :]:
                first_values = valid[first]
                second_values = valid[second]
                if len(first_values) < min_rank_observations or len(second_values) < min_rank_observations:
                    continue
                if len(first_values) != len(second_values):
                    continue
                result = stats.spearmanr(first_values, second_values)
                rho = getattr(result, "statistic", None)
                if rho is None:  # scipy < 1.9 returned a plain (rho, pvalue) tuple
                    rho = result[0]
                rho = float(rho)
                if math.isfinite(rho) and abs(rho) == 1.0:
                    report.rank_duplicated_pairs.append(
                        f"samples '{first}' and '{second}' have perfectly rank-correlated "
                        f"quantification (Spearman rho = {rho:+.1f}); this is a copy-paste "
                        "signature rather than an independent measurement."
                    )

        report.passed = not report.as_violations()
        payload = json.dumps(
            {
                "evaluated_samples": report.evaluated_samples,
                "invalid_profiles": report.invalid_profiles,
                "degenerate_profiles": report.degenerate_profiles,
                "duplicated_profiles": report.duplicated_profiles,
                "rank_duplicated_pairs": report.rank_duplicated_pairs,
                "passed": report.passed,
            },
            sort_keys=True,
        )
        report.verification_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return report


__all__ = [
    "DependencyMissingError",
    "QuantitativeDegeneracyReport",
    "SDRFAuditReport",
    "SampleMetadataAuditor",
]
