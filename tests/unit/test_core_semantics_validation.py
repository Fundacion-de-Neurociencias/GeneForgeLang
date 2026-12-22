from geneforgelang.core.api import parse, validate
from geneforgelang.core.errors import ErrorSeverity


def _codes(gfl_text: str) -> set[str]:
    ast = parse(gfl_text)
    result = validate(ast, enhanced=True)
    return {e.code for e in result.errors if e.severity in (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL)}


def test_invalid_iupac_sequence_reports_invalid_sequence():
    codes = _codes(
        """
experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_gene: TP53
    sequence: "ATCGXYZ123"
"""
    )
    assert "INVALID_SEQUENCE" in codes


def test_valid_iupac_sequence_passes():
    codes = _codes(
        """
experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_gene: TP53
    sequence: "ATCGNRY"
"""
    )
    assert "INVALID_SEQUENCE" not in codes


def test_essential_gene_knockout_reports_viability_violation():
    codes = _codes(
        """
context:
  cell_line: HEK293T
  invariants:
    - id: ESSENTIALITY_TP53
      gene: TP53
      status: ESSENTIAL

experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_gene: TP53
    strategy: knockout
"""
    )
    assert "VIABILITY_VIOLATION" in codes


def test_non_essential_or_non_knockout_passes():
    codes = _codes(
        """
context:
  cell_line: HEK293T
  invariants:
    - id: ESSENTIALITY_TP53
      gene: TP53
      status: ESSENTIAL

experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_gene: TP53
    strategy: knockdown
"""
    )
    assert "VIABILITY_VIOLATION" not in codes


def test_ambiguous_repeat_locus_reports_ambiguous_target():
    codes = _codes(
        """
experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_locus: HERV-K
    strategy: knockout
"""
    )
    assert "AMBIGUOUS_TARGET" in codes


def test_disambiguated_locus_passes():
    codes = _codes(
        """
experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_locus: "chr7:4622000-4629000"
    strategy: knockout
"""
    )
    assert "AMBIGUOUS_TARGET" not in codes


def test_v1_2_pathway_gene_list_and_analyze_tool_pass():
    codes = _codes(
        """
pathways:
  TestPathway:
    - GENE1
    - GENE2

analyze:
  tool: enrichment-tool
  params:
    target_pathway: pathway(TestPathway)
"""
    )
    assert codes == set()


def test_v1_2_hypothesis_link_without_type_passes():
    codes = _codes(
        """
hypothesis:
  id: H1
  description: "Test hypothesis linking"
  if:
    - condition(A)
  then:
    - condition(B)

experiment:
  tool: dummy-tool
  validates_hypothesis: H1
  params:
    input: "data.txt"
"""
    )
    assert codes == set()
