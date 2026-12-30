from concurrent.futures import Future
import json
from pathlib import Path
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ElementTree


# Name-resolution results for every name in the protected reference are pinned in this
# committed fixture, so scoring never depends on a live page for fixed data. The legacy
# NCBI Taxonomy Browser page (wwwtax.cgi) that this verifier originally scraped now
# redirects to a browser-challenge page, so live NCBI lookups of submitted names that are
# not pinned use the NCBI E-utilities API instead and produce the same evidence shape.
FIXTURE_PATH = Path(__file__).with_name("nomenclature_fixture.json")
USER_AGENT = "ALE-taxonomic-name-equivalence/1.0"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
REGISTRY_FAILURE_LIMIT = 3
LINEAGE_RANKS = ("phylum", "class", "order", "family", "genus")
NON_NOMENCLATURAL = {"genbankcommonname", "commonname", "blastname", "genbankacronym", "acronym", "includes", "inpart", "in-part", "genbank common name", "common name", "blast name", "genbank acronym"}


def normalize_name(name):
    return " ".join(name.split()).casefold()


def ncbi_search_url(name):
    term = '"' + name.replace('"', " ").strip() + '"[All Names]'
    return EUTILS + "esearch.fcgi?" + urlencode({"db": "taxonomy", "retmode": "json", "retmax": "20", "term": term})


def parse_taxa(payload):
    root = ElementTree.fromstring(payload)
    if root.tag != "TaxaSet":
        raise RuntimeError("NCBI E-utilities returned an unexpected taxonomy document")
    taxa = []
    for node in root.findall("Taxon"):
        other = []
        for child in node.findall("OtherNames/*"):
            if child.tag == "Name":
                other.append(((child.findtext("ClassCDE") or "").strip(), " ".join((child.findtext("DispName") or "").split())))
            elif (child.text or "").strip():
                other.append((child.tag, " ".join(child.text.split())))
        taxa.append({
            "tax_id": (node.findtext("TaxId") or "").strip(),
            "scientific_name": " ".join((node.findtext("ScientificName") or "").split()),
            "rank": (node.findtext("Rank") or "").strip(),
            "other_names": other,
            "lineage": {
                (entry.findtext("Rank") or "").strip(): " ".join((entry.findtext("ScientificName") or "").split())
                for entry in node.findall("LineageEx/Taxon")
                if (entry.findtext("Rank") or "").strip() in LINEAGE_RANKS
            },
        })
    return taxa


def names_taxon(text, query):
    """True when text is the query name itself, optionally followed by an author citation."""
    tokens = text.split()
    if normalize_name(text) == query:
        return True
    width = len(query.split())
    return (
        len(tokens) > width
        and normalize_name(" ".join(tokens[:width])) == query
        and (tokens[width][:1] == "(" or tokens[width][:1].isupper())
    )


def taxon_names(taxon):
    current = taxon["scientific_name"]
    authorities = [name for cls, name in taxon["other_names"] if cls == "authority"]
    current_authored = next((name for name in authorities if names_taxon(name, normalize_name(current))), current)
    synonyms = []
    for cls, name in taxon["other_names"]:
        if cls == "Synonym":
            authored = next((entry for entry in authorities if names_taxon(entry, normalize_name(name))), name)
            synonyms.append(authored)
    others = {}
    for cls, name in taxon["other_names"]:
        if cls in {"Synonym", "authority"} or cls.casefold() in NON_NOMENCLATURAL:
            continue
        others.setdefault(cls, []).append(name)
    text = "Current name: " + current_authored + "."
    if synonyms:
        text += " Synonyms: " + "; ".join(synonyms) + "."
    for cls, names in others.items():
        text += " " + cls[:1].upper() + cls[1:] + ": " + "; ".join(names) + "."
    return text


def matches(taxon, query):
    if normalize_name(taxon["scientific_name"]) == query:
        return "scientific name"
    for cls, name in taxon["other_names"]:
        if cls.casefold() in NON_NOMENCLATURAL:
            continue
        if names_taxon(name, query):
            return "recorded synonym or other name"
    return None


def taxon_evidence(query, taxa, url):
    hits = {}
    for taxon in taxa:
        relation = matches(taxon, query)
        if relation and taxon["tax_id"] not in hits:
            hits[taxon["tax_id"]] = (taxon, relation)
    exact = [entry for entry in hits.values() if entry[1] == "scientific name"]
    chosen = exact if len(exact) == 1 else list(hits.values())
    result = {
        "source": "NCBI Taxonomy name-resolution metadata, not a replacement specimen reference",
        "query": query,
        "url": url,
        "tax_id": None,
        "status": "unresolved or ambiguous",
        "names_and_types": "",
        "names_excerpt_truncated": False,
        "current_lineage": {},
        "lineage_excerpt_truncated": False,
    }
    if len(chosen) != 1:
        if chosen:
            listing = "Search results: " + "; ".join(f"{taxon['scientific_name']} (taxid {taxon['tax_id']})" for taxon, _ in chosen[:8]) + "."
            result["names_and_types"] = listing[:512]
            result["names_excerpt_truncated"] = len(listing) > 512
        return result
    taxon, relation = chosen[0]
    names = taxon_names(taxon)
    result.update(
        tax_id=taxon["tax_id"],
        status="resolved",
        matched_as=relation,
        names_and_types=names[:512],
        names_excerpt_truncated=len(names) > 512,
        current_lineage={rank: value[:64] for rank, value in taxon["lineage"].items()},
        lineage_excerpt_truncated=any(len(value) > 64 for value in taxon["lineage"].values()),
    )
    return result


def unavailable(registry, query, error):
    return {
        "source": ("NCBI Taxonomy" if registry == "ncbi" else "GBIF") + " name-resolution metadata",
        "query": query,
        "status": "lookup unavailable",
        "note": "The live public registry could not be queried for this submitted name; this is neither evidence for nor against the name.",
        "error": type(error).__name__,
    }


def load_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = data.get("entries")
    if data.get("schema_version") != 1 or not isinstance(entries, dict) or not entries:
        raise RuntimeError("Pinned name-resolution fixture is malformed")
    for key, value in entries.items():
        registry, _, name = key.partition(":")
        if registry not in {"ncbi", "gbif"} or name != normalize_name(name) or not isinstance(value, dict) or value.get("query") != name:
            raise RuntimeError(f"Pinned name-resolution fixture has an invalid entry {key!r}")
    return entries


class NameResolver:
    def __init__(self, fixture_path=FIXTURE_PATH):
        self.pinned = load_fixture(fixture_path)
        self.cache = {}
        self.failures = {}
        self.lock = threading.Lock()
        self.next_request = 0.0

    def lookup(self, name, registry="ncbi", required=False):
        normalized = normalize_name(name)
        key = registry + ":" + normalized
        pinned = self.pinned.get(key)
        if pinned is not None:
            return pinned
        if required:
            raise RuntimeError(f"Pinned name-resolution fixture lacks the protected reference name {key!r}")
        with self.lock:
            pending = self.cache.get(key)
            owner = pending is None
            if owner:
                pending = Future()
                self.cache[key] = pending
        if not owner:
            return pending.result()
        with self.lock:
            registry_down = self.failures.get(registry, 0) >= REGISTRY_FAILURE_LIMIT
        try:
            if registry_down:
                raise ConnectionError("registry skipped after repeated consecutive failures")
            result = self.fetch(normalized) if registry == "ncbi" else self.fetch_combinations(normalized)
            with self.lock:
                self.failures[registry] = 0
        except Exception as error:
            # A submitted name outside the pinned reference set is optional evidence. An
            # unreachable or changed public registry must not abort the whole verification.
            if not registry_down:
                with self.lock:
                    self.failures[registry] = self.failures.get(registry, 0) + 1
            result = unavailable(registry, normalized, error)
        pending.set_result(result)
        return result

    def fetch(self, name):
        url = ncbi_search_url(name)
        search = json.loads(self.download(url, 65536))["esearchresult"]
        if "ERROR" in search:
            raise RuntimeError("NCBI E-utilities rejected the name search")
        identifiers = [identifier for identifier in search["idlist"] if identifier.isdigit()]
        taxa = []
        if identifiers:
            fetch_url = EUTILS + "efetch.fcgi?" + urlencode({"db": "taxonomy", "retmode": "xml", "id": ",".join(identifiers)})
            taxa = parse_taxa(self.download(fetch_url, 1048576))
        return taxon_evidence(name, taxa, url)

    def download(self, url, limit):
        for attempt in range(2):
            with self.lock:
                start = max(time.monotonic(), self.next_request)
                self.next_request = start + 0.55
            time.sleep(max(0, start - time.monotonic()))
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT})
                with urlopen(request, timeout=30) as response:
                    payload = response.read(limit + 1)
                if len(payload) > limit:
                    raise RuntimeError("Public nomenclature service exceeded its bounded response budget")
                return payload
            except Exception:
                if attempt:
                    raise
                time.sleep(2)

    def fetch_combinations(self, name):
        url = "https://api.gbif.org/v1/species/match?" + urlencode({"name": name, "kingdom": "Fungi", "strict": "true"})
        match = json.loads(self.download(url, 1048576))
        result = {key: str(match.get(key) or "")[:96] for key in ("matchType", "rank", "status", "scientificName", "canonicalName", "species", "genus", "family", "order", "class", "phylum")}
        result.update(source="GBIF nomenclatural records; not an exhaustive list of permitted classifications", query=name, url=url)
        if match.get("matchType") == "EXACT" and match.get("rank") == "GENUS":
            return result
        if match.get("matchType") != "EXACT" or match.get("rank") != "SPECIES":
            result["status"] = "no exact species match"
            return result
        identifier = match.get("acceptedUsageKey", match["usageKey"])
        synonyms_url = f"https://api.gbif.org/v1/species/{identifier}/synonyms?limit=100"
        synonyms = json.loads(self.download(synonyms_url, 1048576))
        result["synonyms_url"] = synonyms_url
        result["synonyms_truncated"] = not synonyms["endOfRecords"]
        result["species_names"] = [
            {"canonical": entry["canonicalName"][:96], "authored": str(entry.get("scientificName") or "")[:128]}
            for entry in synonyms["results"][:100] if entry.get("rank") == "SPECIES" and entry.get("canonicalName")
        ]
        return result

    def evidence(self, rank, case):
        if rank not in {"genus", "species"}:
            return {}
        result = {"reference_name": self.lookup(case["reference"]["species"][0], required=True)}
        if rank in {"genus", "species"}:
            combinations = self.lookup(case["reference"]["species"][0], "gbif", required=True)
            names = combinations.get("species_names", [])
            candidate = case["candidate"].casefold()
            relevant = [entry for entry in names if (entry["canonical"].split()[0] if rank == "genus" else entry["canonical"]).casefold() == candidate]
            examples = (relevant + [entry for entry in names if entry not in relevant])[:3]
            genera = sorted({entry["canonical"].split()[0] for entry in names if entry["canonical"]})
            result["registered_combinations"] = {
                **{key: value for key, value in combinations.items() if key != "species_names"},
                "retrieved_synonym_genera": [genus[:48] for genus in genera[:16]],
                "genera_excerpt_truncated": len(genera) > 16,
                "candidate_in_retrieved_names": bool(relevant) or combinations.get(rank, "").casefold() == candidate or (rank == "species" and combinations.get("canonicalName", "").casefold() == candidate),
                "synonym_examples": examples,
                "omitted_name_examples": max(0, len(names) - len(examples)),
            }
        if rank == "species" and not case["candidate_truncated"]:
            result["candidate_name"] = self.lookup(case["candidate"])
        return result

    def specimen_evidence(self, case):
        submitted = case["submitted"]
        rank = "species" if submitted["species"] else "genus"
        candidate = submitted[rank]
        query = {
            "candidate": candidate,
            "candidate_truncated": rank in case["truncated_ranks"],
            "reference": case["reference"],
        }
        evidence = self.evidence(rank, query)
        if submitted["species"] and "species" not in case["truncated_ranks"]:
            classification = self.lookup(submitted["species"], "gbif")
            evidence["candidate_classification"] = {key: value for key, value in classification.items() if key != "species_names"}
        if submitted["genus"] and "genus" not in case["truncated_ranks"]:
            evidence["candidate_genus"] = self.lookup(submitted["genus"], "gbif")
        return evidence

    def snapshot(self):
        with self.lock:
            completed = [(key, pending) for key, pending in self.cache.items() if pending.done()]
        return {key: pending.result() for key, pending in completed if pending.exception() is None}
