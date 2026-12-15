"""The PII scanner and de-identifier, by its agent-side name.

The implementation is :mod:`avaloka.pii`: it is pure (stdlib, pandas on
demand) and the CLI's PII-detection skill scores against it, and the CLI never
imports ``app`` (tests/blueprint_contract/test_surface_divergence.py). The
agents import it from here, as they always have.
"""

from __future__ import annotations

from avaloka.pii import (  # noqa: F401 - re-exported
    CLASSIFY_SAMPLE_ROWS,
    ColumnFinding,
    MissingPIIKey,
    PIIKind,
    PIIReport,
    PII_KEY_ENV,
    Sensitivity,
    Strategy,
    VALUE_MATCH_THRESHOLD,
    apply_deidentification,
    classify_column,
    deidentification_contract,
    generalise_date_to_age_band,
    generalise_postcode,
    logger,
    pii_key_required_columns,
    pseudonym,
    require_pii_key,
    scan_dataframe,
    tokenise_preserving_tail,
    transform_pii_value,
)

__all__ = [
    'CLASSIFY_SAMPLE_ROWS', 'ColumnFinding', 'MissingPIIKey', 'PIIKind', 'PIIReport', 'PII_KEY_ENV', 'Sensitivity', 'Strategy', 'VALUE_MATCH_THRESHOLD', 'apply_deidentification', 'classify_column', 'deidentification_contract', 'generalise_date_to_age_band', 'generalise_postcode', 'logger', 'pii_key_required_columns', 'pseudonym', 'require_pii_key', 'scan_dataframe', 'tokenise_preserving_tail', 'transform_pii_value',
]
