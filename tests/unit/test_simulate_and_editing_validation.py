from geneforgelang.core.api import parse, validate
from geneforgelang.core.errors import ErrorSeverity


def _blocking_errors(gfl_text: str) -> list[str]:
    ast = parse(gfl_text)
    result = validate(ast, enhanced=True)
    return [e.code for e in result.errors if e.severity in (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL)]


def test_simulate_mapping_with_action_and_query_passes():
    errors = _blocking_errors(
        """
loci:
  - id: Sox2_GeneLocus
    chromosome: "chr3"
    start: 181708858
    end: 181711758

simulate:
  name: "RelocationTest"
  action:
    type: "move"
    element: "Sox2_Promoter"
    destination: "chr3:190000000"
  query:
    - type: "get_activity"
      element: "Sox2_GeneBody"
"""
    )
    assert errors == []


def test_simulate_mapping_missing_action_fails():
    errors = _blocking_errors(
        """
simulate:
  name: "InvalidSim"
  query: []
"""
    )
    assert "SEMANTIC001" in errors


def test_legacy_boolean_simulate_still_passes():
    assert _blocking_errors("simulate: true\n") == []


def test_call_style_predicate_in_hypothesis_delete_operation_passes():
    errors = _blocking_errors(
        """
loci:
  - id: FXN_GAA_RepeatExpansion
    type: "repeat_expansion"
    chromosome: "chr9"
    start: 69028960
    end: 69029960

hypothesis:
  id: H_Friedreich_Cure
  if:
    - apply_edit:
        tool: "bridge_editor"
        operation:
          delete: locus(FXN_GAA_RepeatExpansion)
  then:
    - expression_is(gene: "FXN", level: "normal")
"""
    )
    assert errors == []


def test_insert_operation_with_sequences_block_passes():
    errors = _blocking_errors(
        """
sequences:
  - id: Therapeutic_Gene
    source: "file://payloads/terapia_genica_v1.fasta"

loci:
  - id: AAVS1_SafeHarbor
    chromosome: "chr19"
    start: 55115873
    end: 55115874

experiment:
  tool: "bridge_editor"
  operation:
    insert:
      sequence: sequence(Therapeutic_Gene)
      at_locus: locus(AAVS1_SafeHarbor)
"""
    )
    assert errors == []


def test_invert_operation_with_call_style_query_passes():
    errors = _blocking_errors(
        """
loci:
  - id: GABRB3_Promoter
    type: "promoter"
    chromosome: "chr15"
    start: 28551160
    end: 28552270

simulate:
  action:
    apply_edit:
      tool: "bridge_editor"
      operation:
        invert: locus(GABRB3_Promoter)
  query:
    - expression_is(gene: "GABRB3", level: "silenced")
"""
    )
    assert errors == []
