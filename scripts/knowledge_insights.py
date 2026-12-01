"""The `knowledge_insights` block of `artifacts/knowledge_summary.json`: what the report's Knowledge base tab draws.

Built by `grounding_pull.py knowledge` from the display copies it pulled (`artifacts/knowledge/<kb>/<corpus>/`) and the
suite's scenarios, never from anything the backend did not build. Stdlib only, Python 3.9.

    {schema_version: 1, anonymized, corpora[], chunk_topics[], topic_map{groups, nodes, edges}, conflicts[], left_out[], other_chunks{}, notes[]}

Each list is computed from a real signal or left out, and `left_out` names why (the page hides a missing section):

* anonymized: the workdir's anonymization posture, as the conflicts read it: true, and no conflict row carries an
  excerpt, a clash, a subject or a reason (document and section only), so the page can say why they are absent.

* topics: the graph's own `topic_clusters` per chunk decide which topics a chunk holds (the backend tags a chunk with each
  topic it is close enough to; the topics are drawn from the suite's seed questions, or from the corpus's own passages
  when there are none). A chunk no topic reached, and a chunk the build set aside for its size cap, is filed under
  "Other"; `other_chunks` and a typed `topics_unplaced` note report how many, so the fallback never hides the threshold.
  An instruction chunk is the Agent's, not the knowledge base's, and is left out.
  main topics: the backend's `topic_scores` ({topic: cosine}) only rank a chunk's tags, never add one. A chunk's main
  topics are the tags scoring within TE3_SMALL_TOPIC_TIE_MARGIN of its best tag (compared in ten-thousandths, no cap);
  scores are never compared with the tag threshold again. A corpus is scored only when every tagged chunk has a score
  for each of its tags; any other corpus keeps every tag as a main topic. A scored
  corpus carries a typed `topics_near_tied` note saying how many passages count under more than one topic.
  chunk_topics[].topic_ids, the map's circle sizes and its links read the main topics, so their counts agree.
* corpora[].topics[].in_testing: the topic is a main topic of a graded chunk, i.e. a (doc_name, chunk_idx) of that corpus
  a planted turn of the suite's scenarios is graded on. Reach is the backend's `knowledge_reach` rule (the chunks the
  turn's evidences grade, else its grounding refs), so it agrees with suite.json. corpora[].topics[].touched (scored
  corpora only): not in testing, but a tag of a graded chunk: asked about only as a side topic. The page offers touched
  and untested topics alike to pick. An unscored corpus whose chunks ALL carry the same topics cannot say which topic a
  question asks about: its entry stays, in_testing computed by the same rule, with a `topics_graph_wide` note.
  corpora[].topics[].name: the topic's own name (the map places only the topics of corpora with insights).
  corpora[].conflicts_checked {chunks_scanned, chunks_total, partial}: the passages the backend's conflict check read; absent when
  the corpus has no insights, so "not checked" never reads as "no conflicts".
* topic_map: the backend's `knowledge_insights.json` per corpus (topic vectors, meaning groups) for the graph this
  copy holds (same sha256), built from the corpora that have it; each corpus without it is named in a `partial:`
  `left_out` entry, and the section is left out only when no corpus has it. x, y: the top two principal components
  of the topic vectors (deterministic), scaled into [0, 1] keeping their proportions. weight: the share of those
  corpora's chunks holding the topic as a main topic. A map drawn from scored and unscored corpora together carries a
  `topics_mixed_basis` note naming the corpora still counted on every tag. edges (over main topics too):
  cross_reference_probability = of the content links (every link type but reading order, nesting and
  concept overlap) touching a chunk that holds exactly one of the two topics, the share that join an A-not-B chunk
  to a B-not-A chunk; semantic_closeness = the cosine of the two topic vectors (0 when negative). Kept at p >= 0.10,
  strongest first, no node past 6. "Other" is not placed: it has no topic vector.
* conflicts: the backend's evidence-gated conflicts, the same coverage rule as the map. description: the backend's
  subject. within_chunk: both sides are one passage. chunks[].chunk_idx: the passage, as chunk_topics names it.
  Anonymized workdir: document and section only, no excerpt, clash or subject; the description is a generic sentence.
  When the backend adjudicated its candidates (the file's `adjudication` block), each row says which of three states
  it is in: `state` conflict ("Conflict": real, nothing says which side holds), version_mismatch ("Version mismatch —
  current: <doc>": real, the sources say which version is current) or not_adjudicated ("Not adjudicated": a candidate
  the conflict check kept with no verdict yet: no adjudicator configured, a call failed, or past the cap). `label` is that state's
  text and leads the description of every row but a plain conflict, so a page that reads only the description still
  shows it; with kind, likely_current_document, acknowledged_in_source, reason and chunks[].version/date/status (the
  side's version, date and status as its sources write them, each backed by an exact quote). Anonymized: no reason
  and no side values, which are content.
  A verdict a previous adjudicator gave stands until a new one replaces it; with no verdict, only the candidates the
  conflict check kept are rows.
* not_conflicts: the candidates the adjudicator judged not real, out of the conflict list and its count. label "Not a
  conflict (<why>)", the same fields. unadjudicated: candidates no check has read yet (the adjudication is pending,
  failed, refused or past its cap), "Not adjudicated", also out of the list and its count. Both present only when a
  corpus's file has the `adjudication` block.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1
#: The backend file's schema, matched by its name and version only; the prefix the backend writes before it is not compared.
BACKEND_SCHEMA = 'knowledge-insights/1'


def _is_backend_schema(value: object) -> bool:
    return isinstance(value, str) and (value == BACKEND_SCHEMA or value.endswith('-' + BACKEND_SCHEMA))


INSIGHTS_FILE = 'knowledge_insights.json'
#: The pull's record beside each copy, and the insights outcomes it writes there (`grounding_pull.py`).
SOURCE_FILE = '.source.json'
INSIGHTS_PULLED, INSIGHTS_ABSENT, INSIGHTS_TIMED_OUT, INSIGHTS_FAILED = 'pulled', 'absent', 'timed_out', 'failed'
#: The backend answered with its stand-in: the file is being computed (the first time, or for a changed graph).
INSIGHTS_COMPUTING = 'computing'


def is_computing(doc: Any) -> bool:
    """The backend's stand-in body `{schema, status: computing, complete: false}`, never an insights file: a real file
    has no top-level `status` of `computing` and names its graph (`knowledge_graph_sha256`). The stand-in's schema is
    its own pending one, never `BACKEND_SCHEMA`; it is not compared here."""
    return isinstance(doc, dict) and doc.get('status') == INSIGHTS_COMPUTING and 'knowledge_graph_sha256' not in doc


OTHER_ID, OTHER_NAME = 'other', 'Other'
UNGROUPED = OTHER_ID  # the page's leftover group: no hue
NOT_CROSS_REFERENCES = frozenset({'next_section', 'parent_section', 'topic_overlap'})
MIN_PROBABILITY = 0.10
MAX_EDGES_PER_NODE = 6
MAX_GROUPS = 6
DIGITS = 4
#: A chunk's main topics are its tags scoring within this of its best tag. On the text-embedding-3-small cosine scale the
#: backend's topic scores use. Chosen as the least harmful margin, not calibrated:
#: no value can be derived from the data, and a wider one lets a weakly attached chunk count under most topics.
TE3_SMALL_TOPIC_TIE_MARGIN = 0.03
_SCORE_UNITS = 10_000  # scores compare in integer ten-thousandths: the backend rounds them to 4 digits
_TIE_UNITS = round(TE3_SMALL_TOPIC_TIE_MARGIN * _SCORE_UNITS)
_SLUG = re.compile(r'[^a-z0-9]+')


# ── reading the copies ────────────────────────────────────────────────────────
def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _labels(value: Any) -> list:
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            return []
    return list(dict.fromkeys(v.strip() for v in value if isinstance(v, str) and v.strip())) if isinstance(value, list) else []


def _scores(value: Any) -> dict:
    """A chunk's `topic_scores` as {topic: score}: a mapping, or its JSON or Python-literal text; numbers only."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            try:
                value = ast.literal_eval(value)
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                return {}
    if not isinstance(value, dict):
        return {}
    return {k.strip(): float(v) for k, v in value.items()
            if isinstance(k, str) and k.strip() and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}


def main_topics(tags: tuple, scores: dict) -> tuple:
    """The tags scoring within TE3_SMALL_TOPIC_TIE_MARGIN of the best tag, in tag order. Only tags can be main topics:
    a score never makes a topic the chunk was not tagged with, and is never compared with the tag threshold."""
    if not tags:
        return ()
    units = {t: round(scores[t] * _SCORE_UNITS) for t in tags}
    best = max(units.values())
    return tuple(t for t in tags if units[t] >= best - _TIE_UNITS)


def _index(value: Any) -> Optional[int]:
    """A chunk index as the backend's `node_chunk_ref` reads it: an int or a numeral, never a bool; else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.strip().isdigit() else None


def slug(name: str) -> str:
    return _SLUG.sub('-', name.casefold()).strip('-') or 'topic'


def _insights_problem(source: Any, fits: bool) -> str:
    """Why a corpus has no usable insights. The pull's own record (`.source.json` `insights`) comes first: a pull that
    stopped waiting, a file still being computed, or a fetch that failed, is not a backend without insights."""
    pulled = source.get('insights') if isinstance(source, dict) and isinstance(source.get('insights'), dict) else {}
    if pulled.get('status') == INSIGHTS_COMPUTING:
        return 'its knowledge insights were still being computed on the backend when the pull ended (a later pull reads them)'
    if pulled.get('status') == INSIGHTS_TIMED_OUT:
        return ('its knowledge insights were not ready when the pull stopped waiting '
                '(the backend computes them on the first request; a later pull reads them)')
    if pulled.get('status') == INSIGHTS_FAILED:
        detail = str(pulled.get('detail') or '').strip()
        return 'its knowledge insights could not be fetched' + (f' ({detail})' if detail else '')
    return 'no knowledge insights from the backend' if not fits else 'its knowledge insights describe another version of the graph'


class Corpus:
    """One pulled corpus: its chunks and their topics, its links, and the backend's insights when they match the copy."""

    def __init__(self, kb: dict, corpus_id: str, corpus_dir: Path, entry_id: str) -> None:
        self.kb, self.corpus_id, self.id = kb, corpus_id, entry_id
        raw = (corpus_dir / 'knowledge_graph.json').read_bytes()
        graph = json.loads(raw.decode('utf-8'))
        meta = _json(corpus_dir / 'corpus_meta.json')
        meta = meta if isinstance(meta, dict) else {}
        self.topics: dict = {}  # (doc, idx) -> tuple of topic names, () = unplaced
        self.scores: dict = {}  # (doc, idx) -> {topic name: score}, {} = none
        self.set_aside: list = []
        node_ref: dict = {}
        for node in graph.get('nodes') or []:
            props = node.get('properties') if isinstance(node, dict) else None
            if not isinstance(props, dict) or not isinstance(props.get('doc_name'), str) or props.get('role') == 'instruction':
                continue
            idx = _index(props.get('chunk_idx'))
            if idx is None:
                continue
            ref = (props['doc_name'], idx)
            self.topics[ref] = tuple(_labels(props.get('topic_clusters')))
            self.scores[ref] = _scores(props.get('topic_scores'))
            node_ref[str(node.get('id'))] = ref
        instruction = {str(x) for x in meta.get('instruction_chunks') or []}
        for item in meta.get('set_aside_chunks') or []:
            doc, _, idx = str(item).rpartition('#')
            ref = (doc, _index(idx))
            if doc and ref[1] is not None and str(item) not in instruction and ref not in self.topics:
                self.set_aside.append(ref)
        self.links = []
        for rel in graph.get('relationships') or []:
            if not isinstance(rel, dict) or str(rel.get('type') or '') in NOT_CROSS_REFERENCES:
                continue
            a, b = node_ref.get(str(rel.get('source_id'))), node_ref.get(str(rel.get('target_id')))
            if a and b and a != b:
                self.links.append((a, b))
        insights = _json(corpus_dir / INSIGHTS_FILE)
        fits = isinstance(insights, dict) and _is_backend_schema(insights.get('schema'))
        self.insights = insights if fits and insights.get('knowledge_graph_sha256') == hashlib.sha256(raw).hexdigest() else None
        self.insights_problem = None if self.insights else _insights_problem(_json(corpus_dir / SOURCE_FILE), fits)

    @property
    def documents(self) -> list:
        return sorted({doc for doc, _ in list(self.topics) + self.set_aside})

    def chunk_topic_names(self) -> dict:
        """Every topic each chunk is tagged with: the corpus's membership."""
        out = {ref: (names or (OTHER_NAME,)) for ref, names in self.topics.items()}
        for ref in self.set_aside:
            out.setdefault(ref, (OTHER_NAME,))
        return out

    @property
    def scored(self) -> bool:
        """Every tagged chunk has a score for each of its tags (and one chunk at least is tagged)."""
        tagged = [ref for ref, names in self.topics.items() if names]
        return bool(tagged) and all(all(t in self.scores[ref] for t in self.topics[ref]) for ref in tagged)

    def chunk_main_names(self) -> dict:
        """Each chunk's main topics (`main_topics`); every tag when the corpus is not scored, as chunk_topic_names."""
        if not self.scored:
            return self.chunk_topic_names()
        out = {ref: (main_topics(names, self.scores[ref]) or (OTHER_NAME,)) for ref, names in self.topics.items()}
        for ref in self.set_aside:
            out.setdefault(ref, (OTHER_NAME,))
        return out

    @property
    def unplaced(self) -> list:
        return sorted([r for r, t in self.topics.items() if not t] + self.set_aside, key=lambda r: (r[0], str(r[1])))

    @property
    def graph_wide(self) -> bool:
        """Every chunk carries the same two or more topics: the assignment cannot tell one topic's chunks from another's."""
        sets = {frozenset(t) for t in self.topics.values()}
        return len(self.topics) >= 2 and len(sets) == 1 and len(next(iter(sets))) >= 2


# ── the suite's planted reach ─────────────────────────────────────────────────
def planted_refs(workdir: Path) -> Optional[set]:
    """(doc_name, chunk_idx) every planted turn of the suite's scenarios is graded on; None when it cannot be read."""
    try:
        import yaml  # noqa: PLC0415 - the plugin's interpreter carries it; absent, in_testing cannot be read
    except ImportError:
        return None
    scenarios = Path(workdir) / 'artifacts' / 'scenarios'
    suite = _json(Path(workdir) / 'artifacts' / 'suite.json')
    ids = [str(s.get('id')) for s in suite.get('scenarios') or [] if isinstance(s, dict) and s.get('id')] if isinstance(suite, dict) else []
    plans = [scenarios / i / 'knowledge_plan.yaml' for i in ids] if ids else sorted(scenarios.glob('*/knowledge_plan.yaml'))
    refs: set = set()
    for plan in plans:
        try:
            doc = yaml.safe_load(plan.read_text(encoding='utf-8')) if plan.is_file() else None
        except (OSError, yaml.YAMLError):
            continue
        turns = doc.get('knowledge_plan') if isinstance(doc, dict) else None
        for turn in turns if isinstance(turns, list) else []:
            if not isinstance(turn, dict):
                continue
            grounded = [r for r in turn.get('grounding_refs') or [] if isinstance(r, dict)] if isinstance(turn.get('grounding_refs'), list) else []
            graded = [e.get('passage_index') for e in turn.get('evidences') or [] if isinstance(e, dict)] if isinstance(turn.get('evidences'), list) else []
            picked = [grounded[i] for i in graded if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(grounded)] or grounded
            for r in picked:
                if isinstance(r.get('doc_name'), str) and _index(r.get('chunk_idx')) is not None:
                    refs.add((r['doc_name'], _index(r['chunk_idx'])))
    return refs


# ── geometry ──────────────────────────────────────────────────────────────────
def _dot(a: list, b: list) -> float:
    return sum(x * y for x, y in zip(a, b))


def cosine(a: list, b: list) -> float:
    na, nb = math.sqrt(_dot(a, a)), math.sqrt(_dot(b, b))
    return _dot(a, b) / (na * nb) if na and nb else 0.0


def _top_eigen(matrix: list, deflate: list) -> tuple:
    """The leading eigenpair of a symmetric PSD matrix by power iteration from a fixed start (deterministic). Each
    deflated call starts from a different fixed vector made orthogonal to the pairs already found, so equal
    eigenvalues cannot collapse the second axis."""
    n = len(matrix)
    vec = [1.0 + i / (n + 1.0) for i in range(n)] if not deflate else [((-1.0) ** i) * (1.0 + (i % 3)) for i in range(n)]
    for d_val, d_vec in deflate:
        matrix = [[matrix[i][j] - d_val * d_vec[i] * d_vec[j] for j in range(n)] for i in range(n)]
        along = _dot(vec, d_vec)
        vec = [v - along * d for v, d in zip(vec, d_vec)]
    value = 0.0
    for _ in range(500):
        nxt = [sum(matrix[i][j] * vec[j] for j in range(n)) for i in range(n)]
        norm = math.sqrt(_dot(nxt, nxt))
        if norm < 1e-12:
            return 0.0, [0.0] * n
        nxt = [x / norm for x in nxt]
        value = _dot(nxt, [sum(matrix[i][j] * nxt[j] for j in range(n)) for i in range(n)])
        if max(abs(a - b) for a, b in zip(nxt, vec)) < 1e-10:
            vec = nxt
            break
        vec = nxt
    pivot = max(range(n), key=lambda i: (abs(vec[i]), -i))
    return value, [-x for x in vec] if vec[pivot] < 0 else vec


def layout(vectors: list) -> list:
    """(x, y) per vector in [0, 1]: the top two principal components of the unit vectors, scaled together."""
    n = len(vectors)
    if n == 0:
        return []
    if n == 1:
        return [(0.5, 0.5)]
    units = [[x / (math.sqrt(_dot(v, v)) or 1.0) for x in v] for v in vectors]
    mean = [sum(col) / n for col in zip(*units)]
    centred = [[x - m for x, m in zip(u, mean)] for u in units]
    gram = [[_dot(a, b) for b in centred] for a in centred]
    first = _top_eigen(gram, [])
    second = _top_eigen(gram, [first])
    coords = [[vec[i] * math.sqrt(max(val, 0.0)) for val, vec in (first, second)] for i in range(n)]
    lows = [min(c[k] for c in coords) for k in (0, 1)]
    spans = [max(c[k] for c in coords) - lows[k] for k in (0, 1)]
    scale = max(spans) or 1.0
    return [tuple(round(0.5 + ((c[k] - lows[k]) - spans[k] / 2) / scale, DIGITS) for k in (0, 1)) for c in coords]


def cross_reference(links: list, topics_of: dict, a: str, b: str) -> tuple:
    """(joining, touching): content links joining an a-not-b chunk to a b-not-a chunk, and content links touching a chunk
    that holds exactly one of a and b. Their ratio is the pair's cross-reference probability."""
    def only(ref: tuple, mine: str, other: str) -> bool:
        held = topics_of.get(ref, ())
        return mine in held and other not in held

    num = den = 0
    for u, v in links:
        au, bu, av, bv = only(u, a, b), only(u, b, a), only(v, a, b), only(v, b, a)
        if au or bu or av or bv:
            den += 1
            if (au and bv) or (bu and av):
                num += 1
    return num, den


def keep_edges(candidates: list) -> list:
    kept, degree = [], {}
    for edge in sorted(candidates, key=lambda e: (-e['cross_reference_probability'], e['source'], e['target'])):
        if edge['cross_reference_probability'] < MIN_PROBABILITY:
            continue
        if degree.get(edge['source'], 0) < MAX_EDGES_PER_NODE and degree.get(edge['target'], 0) < MAX_EDGES_PER_NODE:
            kept.append(edge)
            degree[edge['source']] = degree.get(edge['source'], 0) + 1
            degree[edge['target']] = degree.get(edge['target'], 0) + 1
    return kept


# ── corpora ───────────────────────────────────────────────────────────────────
def corpus_kind(kb: dict, corpus: Corpus, rag_tools: set, config_sources: list) -> tuple:
    """(type, source, contains): `rag` when the base's tool is a search the topology lists, else one document or a file of them."""
    tool = kb.get('tool') or kb['kb_id']
    if tool in rag_tools or kb['kb_id'] in rag_tools:
        return 'rag', str(tool), []
    docs = corpus.documents
    if len(docs) == 1:
        return 'document', docs[0], []
    source = Path(config_sources[0]).name if len(config_sources) == 1 else kb['kb_id']
    return 'file', source, docs


def _rag_tools(workdir: Path) -> set:
    topology = _json(Path(workdir) / 'artifacts' / 'agent_topology.json')
    rows = topology.get('rag') if isinstance(topology, dict) and isinstance(topology.get('rag'), list) else []
    return {str(r.get('name')) for r in rows if isinstance(r, dict) and r.get('name')}


def _config_sources(workdir: Path) -> list:
    try:
        import yaml  # noqa: PLC0415
    except ImportError:
        return []
    try:
        config = yaml.safe_load((Path(workdir) / 'plurai.config.yaml').read_text(encoding='utf-8'))
    except (OSError, ValueError, AttributeError, yaml.YAMLError):
        return []
    knowledge = config.get('knowledge') if isinstance(config, dict) else None
    if not isinstance(knowledge, dict):
        return []
    for key in ('sources', 'closed_doc_set'):
        if isinstance(knowledge.get(key), list):
            return [str(s) for s in knowledge[key] if isinstance(s, (str, Path))]
    return []


# ── conflicts ─────────────────────────────────────────────────────────────────
def _describe(subject: str, chunks: list, within: bool, anonymized: bool) -> str:
    """The conflict's row title: the backend's subject (it caps it at 80 characters), since the row draws each side
    under it. Anonymized, a generic sentence naming document and section only: the subject can quote the content."""
    if not anonymized:
        return subject
    if within:
        c = chunks[0]
        return f'These passages disagree: {c["document"]} ({c["section"]}) gives two different values.'
    return 'These passages disagree: ' + ' and '.join(f'{c["document"]} ({c["section"]})' for c in chunks) + ' give different values.'


def _window(text: str, quote: str, limit: int = 300) -> str:
    """At most ``limit`` characters of ``text`` that keep ``quote`` whole."""
    if len(text) <= limit:
        return text
    at = text.find(quote)
    start = max(0, min(at - (limit - len(quote)) // 2, len(text) - limit))
    return text[start:start + limit]


def _row(corpus: Corpus, found: dict, anonymized: bool) -> Optional[dict]:
    """A conflict row from the backend's `{subject, within_chunk, statements}`; None when it does not hold up (fewer than
    two sides, a quote outside its excerpt, no subject)."""
    statements = [s for s in found.get('statements') or [] if isinstance(s, dict)]
    ok = all(isinstance(s.get('quote'), str) and isinstance(s.get('excerpt'), str) and s['quote'] and s['quote'] in s['excerpt'] and len(s['quote']) <= 300 for s in statements)
    subject = found.get('subject').strip() if isinstance(found.get('subject'), str) else ''
    if len(statements) < 2 or not ok or not subject:
        return None
    chunks = []
    for s in statements:
        chunk = {'corpus_id': corpus.id, 'document': str(s.get('doc_name')), 'section': str(s.get('section') or f'Part {s.get("chunk_idx")}')}
        if _index(s.get('chunk_idx')) is not None:
            chunk['chunk_idx'] = _index(s.get('chunk_idx'))  # joins `doc_name#chunk_idx` in chunk_topics
        if not anonymized:
            chunk.update({'excerpt': _window(s['excerpt'], s['quote']), 'clash': s['quote']})
        chunks.append(chunk)
    within = found.get('within_chunk') is True  # both sides are one passage: the page draws it once
    return {'description': _describe(subject, chunks, within, anonymized), 'within_chunk': within, 'chunks': chunks}


#: The adjudication block's statuses whose items the rows are read from; `not_configured` keeps the check's own rows.
ADJUDICATED = frozenset({'done', 'partial', 'pending', 'failed', 'credit_refused'})
#: Item statuses that carry no verdict from the current adjudicator yet.
UNJUDGED = frozenset({'pending', 'failed', 'not_read', 'not_adjudicated'})
NOT_ADJUDICATED = 'Not adjudicated'


def _block_of(corpus: Corpus) -> Optional[dict]:
    block = corpus.insights.get('adjudication') if corpus.insights else None
    return block if isinstance(block, dict) and isinstance(block.get('status'), str) else None


def worth_asking_again(doc: Any) -> bool:
    """Whether the pull asks for a backend insights file again: complete (an incomplete one is served as it is while the
    backend retries it in the background, so asking again within one pull returns the same bytes), its adjudication
    still pending, and over at least one candidate (with none there is no verdict to wait for)."""
    block = doc.get('adjudication') if isinstance(doc, dict) else None
    if not isinstance(block, dict) or doc.get('complete') is not True or block.get('status') != 'pending':
        return False
    items = block.get('items')
    return isinstance(items, list) and len(items) > 0


def _ref(entry: dict) -> tuple:
    return str(entry.get('doc_name')), str(entry.get('chunk_idx'))


def _side_values(item: dict, statements: list) -> list:
    """Per statement, its side's {version, date, status} the backend kept (each backed by an exact quote), joined on the
    passage (doc_name, chunk_idx). By position only when the sides repeat a passage (two quotes of one passage), where
    the passage cannot tell them apart."""
    sides = [s for s in item.get('sides') or [] if isinstance(s, dict)]
    refs = [_ref(s) for s in sides]
    if len(set(refs)) < len(refs) and len(sides) == len(statements):
        matched = sides
    else:
        by_ref = dict(zip(refs, sides)) if len(set(refs)) == len(refs) else {}
        matched = [by_ref.get(_ref(st), {}) for st in statements]
    return [{k: s.get(k) if isinstance(s.get(k), str) else None for k in ('version', 'date', 'status')} for s in matched]


def _labelled(row: dict, item: dict, label: str, state: str, anonymized: bool) -> dict:
    """``row`` with the adjudication's state: its label leads the description unless the row is a plain conflict."""
    kind = item.get('kind') if isinstance(item.get('kind'), str) else None
    current = item.get('likely_current') if isinstance(item.get('likely_current'), str) else None
    row = {**row, 'state': state, 'label': label, 'kind': kind, 'likely_current_document': current,
           'acknowledged_in_source': item.get('acknowledged_in_source') if isinstance(item.get('acknowledged_in_source'), bool) else None}
    if state != 'conflict':
        row['description'] = f'{label}: {row["description"]}'
    if not anonymized:
        row['reason'] = item.get('reason') if isinstance(item.get('reason'), str) else None
        for chunk, values in zip(row['chunks'], _side_values(item, item.get('statements') or [])):
            chunk.update(values)
    return row


def _judged_label(item: dict) -> tuple:
    """(state, label) of an item with a verdict: the three display states, and the reviewed "Not a conflict (<why>)"."""
    kind = str(item.get('kind') or '')
    if item.get('verdict') == 'not_real':
        return 'not_a_conflict', f'Not a conflict ({kind.replace("_", " ") or "no reason given"})'
    if kind == 'version_mismatch':
        current = item.get('likely_current') if isinstance(item.get('likely_current'), str) else None
        return 'version_mismatch', f'Version mismatch — current: {current}' if current else 'Version mismatch — current version not stated'
    return 'conflict', 'Conflict'


def _not_adjudicated_note(corpus: Corpus, block: dict, unjudged: int, total: int) -> Optional[dict]:
    status = block.get('status')
    if status == 'not_configured':
        message = ('The backend has no conflict adjudicator configured, so these conflicts were not adjudicated: each row is '
                   'the conflict check\'s own finding, with no verdict on whether it is real or a version mismatch.')
    elif status == 'pending' and corpus.insights.get('complete') is not True:
        message = ('The backend\'s conflict scan has not finished, so its candidates are not adjudicated yet; a later pull reads '
                   'the verdicts. Candidates no check has read yet are listed apart, not as conflicts.')
    elif status == 'pending':
        message = ('The conflicts were still being adjudicated on the backend when the pull stopped waiting; a later pull reads '
                   'the verdicts. Candidates no check has read yet are listed apart, not as conflicts.')
    elif status == 'credit_refused':
        message = f'The backend\'s conflict adjudication was refused for credit, so {unjudged} of {total} conflict candidates carry no verdict.'
    elif status == 'failed':
        message = 'The backend\'s conflict adjudication failed before it finished; it tries again on a later pull, a few times at most.'
    elif unjudged:
        failed = sum(1 for i in block.get('items') or [] if isinstance(i, dict) and i.get('status') == 'failed')
        capped = sum(1 for i in block.get('items') or [] if isinstance(i, dict) and i.get('status') == 'not_read')
        why = ' and '.join(part for part in (f'{failed} adjudication calls failed' if failed else '',
                                              f'{capped} were past the per-corpus cap of adjudicated candidates' if capped else '') if part)
        message = f'{unjudged} of {total} conflict candidates were not adjudicated ({why}), so they carry no new verdict.'
    else:
        return None
    return {'code': 'conflicts_not_adjudicated', 'corpus_id': corpus.id, 'message': message}


def conflict_lists(corpora: list, anonymized: bool) -> tuple:
    """(conflicts, not_conflicts, unadjudicated, notes). A corpus whose file has no adjudication block gives the
    conflict check's own rows, unlabelled. With one, by each item's verdict (a prior adjudicator's stands until a new one replaces it): real
    ones first (Conflict, Version mismatch), then, with no verdict, the ones the conflict check kept ("Not
    adjudicated"); judged not real go to `not_conflicts`; a candidate no check has read goes to `unadjudicated`. Only
    `conflicts` is the conflict list and its count."""
    real, waiting, reviewed, unchecked, notes = [], [], [], [], []
    for corpus in corpora:
        block = _block_of(corpus)
        status = block.get('status') if block else None
        if block is None or status not in ADJUDICATED:
            for found in corpus.insights.get('conflicts') or []:
                row = _row(corpus, found, anonymized) if isinstance(found, dict) else None
                if row is not None:
                    real.append(_labelled(row, {}, NOT_ADJUDICATED, 'not_adjudicated', anonymized) if block else row)
            if block is not None:
                note = _not_adjudicated_note(corpus, block, 0, 0)
                if note:
                    notes.append(note)
            continue
        items = [i for i in block.get('items') or [] if isinstance(i, dict)]
        unjudged = 0
        for item in items:
            if item.get('status') in UNJUDGED:
                unjudged += 1
            row = _row(corpus, item, anonymized)
            if row is None:
                continue
            if item.get('verdict') in ('real', 'not_real'):
                state, label = _judged_label(item)
                (reviewed if state == 'not_a_conflict' else real).append(_labelled(row, item, label, state, anonymized))
            elif item.get('status') in UNJUDGED and item.get('source') == 'kept':
                waiting.append(_labelled(row, item, NOT_ADJUDICATED, 'not_adjudicated', anonymized))
            elif item.get('status') in UNJUDGED and item.get('source') == 'proposed':
                unchecked.append(_labelled(row, item, NOT_ADJUDICATED, 'not_adjudicated', anonymized))
        note = _not_adjudicated_note(corpus, block, unjudged, len(items))
        if note:
            notes.append(note)
    conflicts = [{'id': f'c{n}', **row} for n, row in enumerate(real + waiting, start=1)]
    return (conflicts, [{'id': f'n{n}', **row} for n, row in enumerate(reviewed, start=1)],
            [{'id': f'u{n}', **row} for n, row in enumerate(unchecked, start=1)], notes)


def conflicts_of(corpora: list, anonymized: bool) -> list:
    return conflict_lists(corpora, anonymized)[0]


def conflicts_checked(corpus: Corpus) -> Optional[dict]:
    """`{chunks_scanned, chunks_total, partial}`, named as the backend's `conflict_scan` names them: how many of the
    corpus's passages the backend's conflict check read, and whether it stopped short (a cap or failed reads). None when the corpus has no insights or no readable scan record, which the
    page reads as "not checked": an empty conflict list alone cannot tell "none found" from "not looked"."""
    scan = corpus.insights.get('conflict_scan') if corpus.insights else None
    if not isinstance(scan, dict):
        return None
    scanned, total = scan.get('chunks_scanned'), scan.get('chunks_total')
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (scanned, total)):
        return None
    checked = {'chunks_scanned': scanned, 'chunks_total': total, 'partial': bool(scan.get('truncated') or scan.get('failed_calls'))}
    block = _block_of(corpus)
    if block is not None:
        checked['adjudication'] = block['status']  # done · partial · pending · not_configured
    return checked


# ── the block ─────────────────────────────────────────────────────────────────
def _unplaced_line(corpus: Corpus) -> str:
    total = len(corpus.topics) + len(corpus.set_aside)
    by_doc: dict = {}
    for doc, _ in corpus.unplaced:
        by_doc[doc] = by_doc.get(doc, 0) + 1
    per_doc = ', '.join(f'{doc} {n} of {sum(1 for d, _ in list(corpus.topics) + corpus.set_aside if d == doc)}' for doc, n in sorted(by_doc.items(), key=lambda kv: (-kv[1], kv[0])))
    return (
        f'{len(corpus.unplaced)} of {total} chunks matched none of the build\'s topics and are filed under Other ({per_doc}). '
        'The build gives a chunk a topic only when it is close enough to a topic drawn from questions, so these chunks '
        'hold content no topic covers.'
    )


def _near_tied_line(corpus: Corpus) -> str:
    main = corpus.chunk_main_names()
    several = sum(1 for names in main.values() if len(names) > 1)
    margin = f'{TE3_SMALL_TOPIC_TIE_MARGIN:g}'
    return (f'A passage counts under its best-matching topic and any other within {margin} of it: '
            f'{several} of {len(main)} passages count under more than one.')


def _entry_name(corpus: Corpus, heading: Any) -> str:
    return heading(corpus.kb) + (f' (part {corpus.id.rsplit("-", 1)[-1]})' if corpus.id != corpus.kb['kb_id'] else '')


def _mixed_basis_line(corpora: list, heading: Any) -> str:
    unscored = [_entry_name(c, heading) for c in corpora if not c.scored]
    names = ', '.join(unscored[:-1]) + (' and ' if len(unscored) > 1 else '') + unscored[-1]
    one = len(unscored) == 1
    return (f'{names} {"has" if one else "have"} no topic scores, so on the map {"its" if one else "their"} passages count under '
            'every topic they are tagged with; the other corpora\'s passages count under their best-matching topics only.')


def build(workdir: Path, bases: list, kb_root: Path, *, anonymized: bool, heading: Any) -> Optional[dict]:
    """The block, None when no corpus copy exists. `heading(kb)` names a base the way knowledge.md does. Typed `notes`
    ({code, corpus_id, message}) say what the reader must know: chunks filed under Other, a graph-wide topic
    assignment (unscored corpora), how many passages count under more than one main topic (scored corpora), a map
    mixing the two, a partial conflict scan.

    Reads only the copies under `kb_root` and the suite's files under `workdir`: no network and no model call, so it
    re-runs offline on any pulled workspace (`grounding_pull.summarise_knowledge` is its caller)."""
    corpora, left_out, notes = [], [], []
    for base in bases:
        ids = [c for c in base['corpus_ids'] if (kb_root / base['kb_id'] / c / 'knowledge_graph.json').is_file()]
        for n, corpus_id in enumerate(ids, start=1):
            entry_id = base['kb_id'] if len(ids) == 1 else f'{base["kb_id"]}-{n}'
            try:
                corpora.append(Corpus(base, corpus_id, kb_root / base['kb_id'] / corpus_id, entry_id))
            except (OSError, ValueError, AttributeError, TypeError):
                left_out.append({'section': 'corpus', 'reason': f'{entry_id}: its knowledge graph copy cannot be read'})
    if not corpora:
        return None

    names = sorted({n for c in corpora for t in c.topics.values() for n in t})
    ids, used = {OTHER_NAME: OTHER_ID}, {OTHER_ID}
    for name in names:
        base_id, k = slug(name), 2
        tid = base_id
        while tid in used:
            tid, k = f'{base_id}-{k}', k + 1
        ids[name], used = tid, used | {tid}

    block: dict = {'schema_version': SCHEMA_VERSION, 'anonymized': bool(anonymized)}
    chunk_topics, other_chunks = [], {}
    for c in corpora:
        for (doc, idx), held in sorted(c.chunk_main_names().items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
            chunk_topics.append({'doc_name': doc, 'chunk_idx': idx, 'topic_ids': [ids[t] for t in held]})
        other_chunks[c.id] = len(c.unplaced)
        if c.unplaced:
            notes.append({'code': 'topics_unplaced', 'corpus_id': c.id, 'message': _unplaced_line(c)})
        if c.scored:
            notes.append({'code': 'topics_near_tied', 'corpus_id': c.id, 'message': _near_tied_line(c)})
    block['chunk_topics'] = chunk_topics
    block['other_chunks'] = other_chunks

    # corpora + in_testing
    reach = planted_refs(workdir)
    rag_tools, sources = _rag_tools(workdir), _config_sources(workdir)
    if reach is None:
        left_out.append({'section': 'corpora', 'reason': 'PyYAML is not installed, so the scenarios cannot be read for in_testing'})
    else:
        entries = []
        for c in corpora:
            if c.graph_wide and not c.scored:
                held = sorted(next(iter({frozenset(t) for t in c.topics.values()})))
                line = (f'Every chunk carries all {len(held)} of the build\'s topics ({", ".join(held)}), so a question planted on any chunk '
                        'reads as testing every one of them: this corpus\'s in_testing cannot tell its topics apart.')
                notes.append({'code': 'topics_graph_wide', 'corpus_id': c.id, 'message': line})
            topics_of, main_of = c.chunk_topic_names(), c.chunk_main_names()
            graded = [ref for ref in reach if ref in topics_of]
            tested = {t for ref in graded for t in main_of[ref]}
            touched = {t for ref in graded for t in topics_of[ref]} - tested
            held = sorted({t for ts in topics_of.values() for t in ts}, key=lambda t: (t == OTHER_NAME, t))
            kind, source, contains = corpus_kind(c.kb, c, rag_tools, sources)
            topics = [{'topic_id': ids[t], 'name': t, 'in_testing': t in tested} for t in held]
            if c.scored:
                topics = [{**topic, 'touched': topic['name'] in touched} for topic in topics]
            entry = {
                'id': c.id, 'name': _entry_name(c, heading),
                'type': kind, 'source': source, 'contains': contains,
                'topics': topics,
            }
            checked = conflicts_checked(c)
            if checked is not None:
                entry['conflicts_checked'] = checked
            entries.append(entry)
        block['corpora'] = entries

    shared = sorted({d for c in corpora for d in c.documents if sum(d in o.documents for o in corpora) > 1})
    if shared:
        notes.append({'code': 'documents_in_several_corpora', 'corpus_id': '', 'message': (
            f'{", ".join(shared)} appear in more than one corpus; chunk_topics and in_testing join on the document name, '
            'so their chunks are read as one.')})

    # topic map + conflicts: from the corpora that have the backend's insights for this copy; the others are named
    covered = [c for c in corpora if c.insights is not None]
    missing = '; '.join(f'{c.id}: {c.insights_problem}' for c in corpora if c.insights is None)
    if not covered:
        for section in ('topic_map', 'conflicts'):
            left_out.append({'section': section, 'reason': missing})
    else:
        if missing:
            for section in ('topic_map', 'conflicts'):
                left_out.append({'section': section, 'reason': f'partial: built without {missing}'})
        try:
            block['topic_map'], map_notes = _topic_map(covered, ids)
            left_out.extend(map_notes)
            if block['topic_map'] is None:
                del block['topic_map']
            elif any(c.scored for c in covered) and not all(c.scored for c in covered):
                notes.append({'code': 'topics_mixed_basis', 'corpus_id': '', 'message': _mixed_basis_line(covered, heading)})
        except Exception as exc:  # noqa: BLE001 - a malformed backend file costs only its own section
            left_out.append({'section': 'topic_map', 'reason': f'the backend insights could not be read ({type(exc).__name__})'})
        try:
            block['conflicts'], reviewed, unchecked, adjudication_notes = conflict_lists(covered, anonymized)
            if any(_block_of(c) is not None for c in covered):
                block['not_conflicts'] = reviewed
                block['unadjudicated'] = unchecked
            notes.extend(adjudication_notes)
        except Exception as exc:  # noqa: BLE001
            left_out.append({'section': 'conflicts', 'reason': f'the backend conflicts could not be read ({type(exc).__name__})'})
        for c in covered:
            scan = c.insights.get('conflict_scan') if isinstance(c.insights.get('conflict_scan'), dict) else {}
            if scan.get('truncated') or scan.get('failed_calls'):
                notes.append({'code': 'conflict_scan_partial', 'corpus_id': c.id, 'message': (
                    f'The conflict check read {scan.get("chunks_scanned", "?")} of {scan.get("chunks_total", "?")} chunks'
                    f'{" and some of its reads failed" if scan.get("failed_calls") else ""}, so conflicts outside them are not shown.')})
    block['left_out'] = left_out
    block['notes'] = notes
    return block


def _topic_map(corpora: list, ids: dict) -> tuple:
    notes = []
    vectors: dict = {}
    for c in corpora:
        for t in c.insights.get('topics') or []:
            if isinstance(t, dict) and isinstance(t.get('name'), str) and isinstance(t.get('vector'), list) and t['vector']:
                vectors.setdefault(t['name'], []).append([float(x) for x in t['vector']])
    placed = sorted(n for n in vectors if n in ids)
    dims = {len(v) for n in placed for v in vectors[n]}
    if len(dims) > 1 or len({str(c.insights.get('embedding_model')) for c in corpora}) > 1:
        return None, [{'section': 'topic_map', 'reason': 'the corpora were embedded by different models'}]
    mean = {n: [sum(col) / len(vectors[n]) for col in zip(*vectors[n])] for n in placed}
    coords = dict(zip(placed, layout([mean[n] for n in placed])))
    tag_sets = {c.id: c.chunk_topic_names() for c in corpora}
    chunk_sets = {c.id: c.chunk_main_names() for c in corpora}  # sizes and links: each chunk's main topics
    total = sum(len(s) for s in chunk_sets.values()) or 1

    groups, group_of = [], {}
    by_label: dict = {}
    for c in corpora:
        for g in c.insights.get('groups') or []:
            if not isinstance(g, dict) or not isinstance(g.get('label'), str):
                continue
            key = g['label'].casefold()
            if key not in by_label:
                by_label[key] = {'id': f'g{len(by_label) + 1}', 'label': g['label']}
            for t in g.get('topics') or []:
                group_of.setdefault(t, by_label[key]['id'])
    groups = list(by_label.values())
    if len(groups) > MAX_GROUPS:
        notes.append({'section': 'topic_map.groups', 'reason': f'the corpora name {len(groups)} meaning groups between them, more than {MAX_GROUPS}'})
        groups, group_of = [], {}
    if not groups:
        notes.append({'section': 'topic_map.groups', 'reason': 'fewer than 3 topics, or the corpora\'s groups could not be merged'})

    nodes = []
    for n in placed:
        holders = [c.id for c in corpora if any(n in ts for ts in tag_sets[c.id].values())]
        weight = sum(1 for c in corpora for ts in chunk_sets[c.id].values() if n in ts) / total
        x, y = coords[n]
        nodes.append({'topic_id': ids[n], 'name': n, 'group_id': group_of.get(n, UNGROUPED), 'weight': round(weight, DIGITS),
                      'corpora': holders, 'x': x, 'y': y})

    candidates, any_measured = [], False
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            counts = [cross_reference(c.links, chunk_sets[c.id], a, b) for c in corpora]
            num, den = sum(n for n, _ in counts), sum(d for _, d in counts)
            if den:
                any_measured = True
                candidates.append({'source': ids[a], 'target': ids[b], 'cross_reference_probability': round(num / den, DIGITS),
                                   'semantic_closeness': round(max(0.0, cosine(mean[a], mean[b])), DIGITS)})
    edges = keep_edges(candidates)
    if not any_measured:
        notes.append({'section': 'topic_map.edges', 'reason': 'no content link joins chunks that hold different topics'})
    elif not edges:
        top = max(e['cross_reference_probability'] for e in candidates)
        notes.append({'section': 'topic_map.edges', 'reason': f'no topic pair reaches a cross-reference probability of {MIN_PROBABILITY} (highest {top})'})
    topic_map: dict = {'nodes': nodes, 'edges': edges if any_measured else None}
    if groups:
        topic_map['groups'] = [g for g in groups if any(node['group_id'] == g['id'] for node in nodes)]
    if topic_map['edges'] is None:
        del topic_map['edges']
    return topic_map, notes
