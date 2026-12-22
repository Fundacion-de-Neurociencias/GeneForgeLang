from geneforgelang.core.api import parse, validate
from geneforgelang.core.errors import ErrorSeverity


def _blocking_errors(gfl_text: str) -> list[str]:
    ast = parse(gfl_text)
    result = validate(ast, enhanced=True)
    return [e.code for e in result.errors if e.severity in (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL)]


def test_valid_loci_with_elements_and_haplotype_panel():
    errors = _blocking_errors(
        """
loci:
  - id: HLA_A_Test_Locus
    chromosome: "chr6"
    start: 29941160
    end: 29945884
    haplotype_panel: "test_data/hla_a_panel.fasta"
    elements:
      - id: "HLA_A_Promoter"
        type: "promoter"
"""
    )
    assert errors == []


def test_loci_rejects_inverted_coordinates():
    errors = _blocking_errors(
        """
loci:
  - id: Bad_Locus
    chromosome: "chr1"
    start: 2000
    end: 1000
"""
    )
    assert "SEMANTIC002" in errors


def test_loci_rejects_missing_required_fields():
    errors = _blocking_errors(
        """
loci:
  - id: Incomplete_Locus
    chromosome: "chr1"
"""
    )
    assert errors.count("SEMANTIC001") == 2


def test_locityper_schema_and_list_rules_validate():
    errors = _blocking_errors(
        """
import_schemas:
  - ./schema/locityper_types.yml

loci:
  - id: Schema_Test_Locus
    chromosome: "chr6"
    start: 29000000
    end: 29100000
    haplotype_panel: "test.fasta"

analyze:
  tool: "locityper"
  target: locus(Schema_Test_Locus)
  input: "input.bam"
  output: "test_result"
  contract:
    outputs:
      test_result:
        type: "LocusGenotypeResult"

rules:
  - id: R_Schema_Validation_Test
    description: "Test list-based rule clauses"
    if:
      - result_has_field:
          result: test_result
          field: "haplotype1_id"
    then:
      - validation_passed: true
"""
    )
    assert errors == []
