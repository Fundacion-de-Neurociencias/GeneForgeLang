import importlib.util
import json
import logging
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)


class DependencyMissingError(RuntimeError):
    """Raised when a required (possibly optional) engine/dependency is unavailable."""


class VariantSimulationPlugin:
    """Variant simulation / annotation plugin.

    Sequence level operations (genetic code, point mutations, translation) are
    delegated to the repository's ``simulate_variant_effect`` module.  Clinical
    and population level annotation is delegated to public REST engines
    (Ensembl VEP, NCBI ClinVar E-utilities, gnomAD GraphQL).  When an engine is
    unavailable the plugin fails closed with an explicit ``RuntimeError``
    instead of returning placeholder values.
    """

    ENSEMBL_VEP_URL = "https://rest.ensembl.org/vep/human/hgvs/{hgvs}"
    NCBI_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    NCBI_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
    GNOMAD_GRAPHQL_URL = "https://gnomad.broadinstitute.org/api"
    HTTP_TIMEOUT = 30

    SUPPORTED_METHODS = (
        "translate_dna",
        "introduce_point_mutation",
        "simulate_variant_effect",
        "annotate_variant",
        "variant_frequency",
    )

    def __init__(self):
        # Cargar el módulo simulate_variant_effect.py dinámicamente
        self.simulate_variant_effect_module = self._load_module()

    def _load_module(self):
        # Rutas candidatas al archivo simulate_variant_effect.py
        package_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
        candidates = [
            os.path.join(package_root, "simulate_variant_effect.py"),
            os.path.join(os.path.dirname(package_root), "simulate_variant_effect.py"),
            os.path.join(os.path.dirname(os.path.dirname(__file__)), "simulate_variant_effect.py"),
        ]

        module_path = next(
            (path for path in candidates if os.path.exists(path)),
            candidates[0],
        )

        if not os.path.exists(module_path):
            logger.error(f"Module not found at: {module_path}")
            raise FileNotFoundError(f"simulate_variant_effect.py not found at {module_path}")

        spec = importlib.util.spec_from_file_location("simulate_variant_effect", module_path)
        if spec is None or spec.loader is None:
            raise DependencyMissingError(
                f"Could not build an import specification for {module_path}; the "
                "sequence simulation engine cannot be loaded."
            )
        module = importlib.util.module_from_spec(spec)
        sys.modules["simulate_variant_effect"] = module
        spec.loader.exec_module(module)
        logger.info(f"Successfully loaded simulate_variant_effect.py from {module_path}")
        return module

    def execute(self, method_name: str, params: dict, symbol_table: dict):
        """
        Execute methods related to la variant simulation.
        """
        logger.info(f"VariantSimulationPlugin: Executing method '{method_name}' with params: {params}")

        if method_name == "translate_dna":
            dna_sequence = params.get("dna_sequence")
            if not dna_sequence:
                raise ValueError("Parameter 'dna_sequence' is required for translate_dna.")

            # Usar el código genético definido en el módulo cargado
            genetic_code = self._genetic_code_table()
            translate = self._require_module_function("translate_dna")
            if genetic_code is not None:
                result = translate(dna_sequence, genetic_code)
            else:
                # El módulo no expone una tabla utilizable: Biopython es el
                # motor real de traducción (falla cerrado si no está instalado).
                result = self._translate(dna_sequence)
            logger.info(f"Translated DNA: {dna_sequence} to Amino Acids: {result}")
            return result

        elif method_name == "introduce_point_mutation":
            dna_sequence = params.get("dna_sequence")
            position = params.get("position")
            new_base = params.get("new_base")

            if dna_sequence is None or position is None or new_base is None:
                raise ValueError(
                    "Parameters 'dna_sequence', 'position', and 'new_base' are required for introduce_point_mutation."
                )

            self._validate_mutation_arguments(dna_sequence, position, new_base)

            introduce = self._require_module_function("introduce_point_mutation")
            mutated_sequence = introduce(dna_sequence, position, new_base)
            logger.info(f"Original DNA: {dna_sequence}, Mutated DNA: {mutated_sequence}")
            return mutated_sequence

        elif method_name == "simulate_variant_effect":
            return self._simulate_variant_effect(params)

        elif method_name == "annotate_variant":
            return self._annotate_variant(params, symbol_table)

        elif method_name == "variant_frequency":
            return self._variant_frequency(params)

        else:
            raise ValueError(
                f"VariantSimulation method '{method_name}' is not supported. "
                f"Supported methods: {', '.join(self.SUPPORTED_METHODS)}."
            )

    # ------------------------------------------------------------------
    # Sequence level simulation
    # ------------------------------------------------------------------
    def _simulate_variant_effect(self, params: dict):
        """Introduce a point mutation and derive its real coding consequence."""
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        new_base = params.get("new_base")

        if dna_sequence is None or position is None or new_base is None:
            raise ValueError(
                "Parameters 'dna_sequence', 'position', and 'new_base' are required "
                "for simulate_variant_effect."
            )

        self._validate_mutation_arguments(dna_sequence, position, new_base)

        introduce = self._require_module_function("introduce_point_mutation")
        mutated_sequence = introduce(dna_sequence, position, new_base)

        reference_protein = self._translate(dna_sequence)
        mutated_protein = self._translate(mutated_sequence)
        effect = self._classify_effect(dna_sequence, mutated_sequence, reference_protein, mutated_protein)

        result = {
            "reference_dna": dna_sequence,
            "mutated_dna": mutated_sequence,
            "position": position,
            "new_base": new_base,
            "reference_protein": reference_protein,
            "mutated_protein": mutated_protein,
            "effect": effect,
        }

        if params.get("annotate", False):
            hgvs = params.get("hgvs")
            if not hgvs:
                raise ValueError(
                    "Parameter 'hgvs' is required when 'annotate' is enabled for "
                    "simulate_variant_effect."
                )
            result["annotation"] = self._annotate_variant(params, params.get("symbol_table") or {})

        logger.info(f"Simulated variant effect: {effect} ({dna_sequence} -> {mutated_sequence})")
        return result

    @staticmethod
    def _validate_mutation_arguments(dna_sequence, position, new_base):
        """Validate mutation parameters against the reference sequence."""
        if not isinstance(dna_sequence, str) or not dna_sequence:
            raise ValueError("Parameter 'dna_sequence' must be a non-empty string.")
        if isinstance(position, bool) or not isinstance(position, int):
            raise ValueError("Parameter 'position' must be an integer index.")
        if not isinstance(new_base, str) or len(new_base) != 1:
            raise ValueError("Parameter 'new_base' must be a single nucleotide character.")
        if position < 0 or position >= len(dna_sequence):
            raise ValueError(
                f"Parameter 'position' ({position}) is out of range for a sequence of "
                f"length {len(dna_sequence)}."
            )

    def _translate(self, dna_sequence: str) -> str:
        """Translate using the repository genetic code, falling back to Biopython."""
        if not dna_sequence:
            raise ValueError("Parameter 'dna_sequence' must be a non-empty string to translate.")
        if not isinstance(dna_sequence, str):
            raise ValueError("Parameter 'dna_sequence' must be a string to translate.")

        genetic_code = self._genetic_code_table()
        if genetic_code:
            translate = getattr(self.simulate_variant_effect_module, "translate_dna", None)
            if callable(translate):
                try:
                    protein = translate(dna_sequence, genetic_code)
                except TypeError:
                    protein = None
                if protein:
                    return str(protein)

            protein = []
            uncovered = []
            usable_length = len(dna_sequence) - (len(dna_sequence) % 3)
            for index in range(0, usable_length, 3):
                codon = dna_sequence[index:index + 3].upper()
                if codon in genetic_code:
                    protein.append(str(genetic_code[codon]))
                elif codon.lower() in genetic_code:
                    protein.append(str(genetic_code[codon.lower()]))
                else:
                    uncovered.append(codon)

            if not uncovered:
                return "".join(protein)

            # La tabla del repositorio no cubre todos los codones presentes:
            # se delega a la tabla de codones estándar de Biopython en lugar de
            # emitir caracteres comodín inventados.
            return self._translate_with_biopython(dna_sequence, genetic_code)

        return self._translate_with_biopython(dna_sequence, None)

    @staticmethod
    def _translate_with_biopython(dna_sequence: str, genetic_code=None) -> str:
        """Translate with Biopython's standard codon table merged with the repo code."""
        try:
            from Bio.Data import CodonTable
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                "Biopython ('Bio') is required to translate sequences when the loaded "
                "simulate_variant_effect module does not expose a usable genetic code "
                "table. Install it with `pip install biopython`."
            ) from exc

        standard_table = CodonTable.unambiguous_dna_by_id[1]
        table = dict(standard_table.forward_table)
        stop_codons = set(standard_table.stop_codons)
        if genetic_code:
            for codon, amino_acid in genetic_code.items():
                table[str(codon).upper()] = amino_acid

        usable_length = len(dna_sequence) - (len(dna_sequence) % 3)
        if usable_length == 0:
            raise ValueError(
                "Parameter 'dna_sequence' must contain at least one complete codon to translate."
            )

        protein = []
        for index in range(0, usable_length, 3):
            codon = dna_sequence[index:index + 3].upper()
            if codon in table:
                protein.append(str(table[codon]))
            elif codon in stop_codons:
                protein.append("*")
            elif set(codon) <= set("NRSWKMYHBVD"):
                # IUPAC one-letter code for an undetermined amino acid.
                protein.append("X")
            else:
                raise DependencyMissingError(
                    f"Codon '{codon}' is not defined by the loaded genetic code nor by "
                    "Biopython's standard codon table; translation cannot proceed."
                )
        return "".join(protein)

    def _genetic_code_table(self):
        """Resolve the genetic code exposed by the loaded module (dict or callable)."""
        genetic_code = getattr(self.simulate_variant_effect_module, "define_genetic_code", None)
        if callable(genetic_code):
            try:
                genetic_code = genetic_code()
            except TypeError:
                logger.warning(
                    "define_genetic_code could not be called without arguments; "
                    "falling back to Biopython translation."
                )
                return None
        if isinstance(genetic_code, dict) and genetic_code:
            return genetic_code
        return None

    def _require_module_function(self, name: str):
        """Fail closed when the loaded module does not expose a callable."""
        function = getattr(self.simulate_variant_effect_module, name, None)
        if not callable(function):
            raise DependencyMissingError(
                f"The loaded simulate_variant_effect module does not expose a callable "
                f"'{name}'; sequence simulation cannot proceed without it."
            )
        return function

    def _require_module_attribute(self, name: str):
        attribute = getattr(self.simulate_variant_effect_module, name, None)
        if attribute is None:
            raise DependencyMissingError(
                f"The loaded simulate_variant_effect module does not expose '{name}'."
            )
        return attribute

    @staticmethod
    def _require_biopython():
        try:
            from Bio.Seq import Seq
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                "Biopython ('Bio') is required to translate sequences when the loaded "
                "simulate_variant_effect module does not expose a genetic code table. "
                "Install it with `pip install biopython`."
            ) from exc
        return Seq

    @staticmethod
    def _classify_effect(reference_dna, mutated_dna, reference_protein, mutated_protein) -> str:
        if len(reference_dna) != len(mutated_dna):
            return "frameshift" if len(mutated_dna) % 3 else "in_frame_indel"

        nucleotide_changes = [
            index
            for index, (ref_base, alt_base) in enumerate(zip(reference_dna, mutated_dna))
            if ref_base != alt_base
        ]
        if not nucleotide_changes:
            return "reference"
        if reference_protein == mutated_protein:
            return "synonymous"
        for ref_aa, alt_aa in zip(reference_protein, mutated_protein):
            if alt_aa == "*" and ref_aa != "*":
                return "nonsense"
        return "missense"

    # ------------------------------------------------------------------
    # External annotation engines
    # ------------------------------------------------------------------
    def _annotate_variant(self, params: dict, symbol_table: dict):
        hgvs = params.get("hgvs") or params.get("variant")
        if not hgvs:
            raise ValueError("Parameter 'hgvs' (or 'variant') is required for annotate_variant.")

        vep_record = self._ensembl_vep(hgvs)

        consequence_terms = []
        for transcript in vep_record.get("transcript_consequences") or []:
            for term in transcript.get("consequence_terms") or []:
                if term not in consequence_terms:
                    consequence_terms.append(term)

        result = {
            "input": hgvs,
            "id": vep_record.get("id"),
            "most_severe_consequence": vep_record.get("most_severe_consequence"),
            "consequence_terms": consequence_terms,
            "colocated_variants": vep_record.get("colocated_variants") or [],
        }

        gene = params.get("gene")
        if gene and symbol_table:
            result["symbol_table_entry"] = symbol_table.get(gene)

        if params.get("clinvar", False):
            result["clinvar"] = self._clinvar_records(hgvs)
        if params.get("gnomad", False):
            result["gnomad"] = self._gnomad_frequency(hgvs)

        return result

    def _variant_frequency(self, params: dict):
        hgvs = params.get("hgvs") or params.get("variant")
        if not hgvs:
            raise ValueError("Parameter 'hgvs' (or 'variant') is required for variant_frequency.")
        return self._gnomad_frequency(hgvs)

    def _ensembl_vep(self, hgvs: str):
        url = self.ENSEMBL_VEP_URL.format(hgvs=urllib.parse.quote(hgvs, safe=""))
        results = self._http_json(url)
        if not results:
            raise RuntimeError(f"Ensembl VEP returned no annotation for variant '{hgvs}'.")
        return results[0]

    def _clinvar_records(self, term: str):
        search = self._http_json(
            self.NCBI_ESEARCH_URL,
            form={"db": "clinvar", "term": term, "retmode": "json", "retmax": 5},
        )
        uids = ((search or {}).get("esearchresult") or {}).get("idlist") or []
        if not uids:
            return {"clinvar_uids": [], "records": []}

        summary = self._http_json(
            self.NCBI_ESUMMARY_URL,
            form={"db": "clinvar", "id": ",".join(uids), "retmode": "json"},
        )
        payload = (summary or {}).get("result") or {}
        records = [payload[uid] for uid in uids if uid in payload]
        if not records:
            raise RuntimeError(
                f"NCBI ClinVar returned no summary records for variant '{term}'."
            )
        return {"clinvar_uids": uids, "records": records}

    def _gnomad_frequency(self, hgvs: str):
        query = """
        query VariantFrequency($hgvs: String!) {
          variant(hgvs: $hgvs) {
            variantId
            genome { af an ac }
            exome { af an ac }
          }
        }
        """
        payload = self._http_json(
            self.GNOMAD_GRAPHQL_URL,
            json_payload={"query": query, "variables": {"hgvs": hgvs}},
        )
        errors = (payload or {}).get("errors")
        if errors:
            raise RuntimeError(f"gnomAD API reported errors for variant '{hgvs}': {errors}")

        variant = ((payload or {}).get("data") or {}).get("variant")
        if variant is None:
            raise RuntimeError(f"gnomAD has no record for variant '{hgvs}'.")
        return variant

    def _http_json(self, url: str, form: dict = None, json_payload: dict = None):
        headers = {
            "Accept": "application/json",
            "User-Agent": "geneforgelang-variant-simulation",
        }
        api_key = os.environ.get("NCBI_API_KEY")
        if api_key and "eutils.ncbi.nlm.nih.gov" in url:
            headers["api_key"] = api_key

        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif json_payload is not None:
            data = json.dumps(json_payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.HTTP_TIMEOUT) as response:
                body = response.read().decode("utf-8")
                if not body.strip():
                    raise RuntimeError(f"Engine at {url} returned an empty response body.")
                try:
                    return json.loads(body)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"Engine at {url} did not return valid JSON: {body[:200]}"
                    ) from exc
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # pragma: no cover - defensive
                pass
            raise RuntimeError(f"HTTP {exc.code} returned by {url}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Could not reach {url} ({exc.reason}). Network access to the annotation "
                "engine is required; no fallback values are produced."
            ) from exc
