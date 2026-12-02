"""Oracle Agent Memory: where conversations are retained, facts are extracted, and memory is recalled."""
from __future__ import annotations

import json
import os
import re
from datetime import date

from oracleagentmemory.apis import RecordStatus
from oracleagentmemory.core import (
    MemoryExtractionConfig,
    OracleAgentMemory,
    OracleDBMemoryStore,
    SchemaPolicy,
    SearchIndexSyncMode,
    SearchStrategy,
)
from oracleagentmemory.core.embedders import OracleDBEmbedder
from oracleagentmemory.core.llms import Llm

from .db import ORA, execute, log_change, pool, rows
from .llm import MODEL, TEXT, ask_json, fields, listed
from .world import DESK, GLOSSARY, handbook

AGENT_ID = "ada"
RECALLED = [
    "fact",
    "preference",
    "guideline",
    "memory",
]  # the kinds of record recall may put in a prompt
EXTRACTION_RULES = (
    "This is the internal claims desk of Calderwood Insurance. Keep what stays true after today: facts about "
    "Calderwood's teams, offices, systems, limits and house terms, standing instructions about how work is done, "
    "and lasting facts about the people on the desk. One fact per memory: split a sentence that states two things. "
    "Keep abbreviations and house terms exactly as they were written, together with what they stand for. Name the "
    "person or team in full and never write 'the user'. Do not keep the details of one claim, one payment or one "
    "customer."
)
PROVENANCE = [
    "session",
    "speaker",
    "source",
    "source_level",
]  # copied from a message to what is extracted from it
OAM: dict = {}


def agent_memory() -> OracleAgentMemory:
    """One Oracle Agent Memory client, built on first use. Embeddings are computed inside the database,
    search is hybrid (meaning and keywords), and facts are extracted from conversations in the background."""
    if not OAM:
        embedder = OracleDBEmbedder(
            connection=pool("memory", max=4),
            model=ORA.embed_model,
            input_name="DATA",
            embedding_dimension=ORA.embed_dim,
            normalize=True,
            batch_size=16,
        )
        OAM["store"] = OracleDBMemoryStore(
            embedder=embedder,
            pool=pool("memory", max=4),
            schema_policy=SchemaPolicy.CREATE_IF_NECESSARY,
            memory_store_id="ada",
            search_strategy=SearchStrategy.HYBRID,
            search_index_sync=SearchIndexSyncMode.ON_COMMIT,
        )
        OAM["client"] = OracleAgentMemory(
            store=OAM["store"],
            llm=Llm(
                "openai/" + MODEL,
                api_base=os.environ["OCI_GENAI_ENDPOINT"],
                api_key=os.environ["OCI_GENAI_API_KEY"],
            ),
            memory_extraction_config=MemoryExtractionConfig(
                extract_memories=True,
                memory_extraction_frequency=-1,  # extract after every append
                memory_extraction_inherit_message_metadata=PROVENANCE,  # a memory keeps its provenance
                memory_extraction_custom_instructions=EXTRACTION_RULES,
            ),
        )
    return OAM["client"]


def open_memory() -> dict:
    """Create the two actors a memory belongs to, the desk and the agent, the first time they are needed."""
    client = agent_memory()
    if OAM["store"].get("user_profile", DESK["id"]) is None:
        client.add_user(DESK["id"], "The home claims desk at Calderwood Insurance")
    if OAM["store"].get("agent_profile", AGENT_ID) is None:
        client.add_agent(AGENT_ID, "Ada, Calderwood's internal claims support assistant")
    return scope()


def scope() -> dict:
    """Whose memory this is: one desk, one agent."""
    return {"user_id": DESK["id"], "agent_id": AGENT_ID}


def memories(valid_only: bool = False) -> list:
    """Every memory record of this desk, retired ones included unless asked otherwise."""
    found = agent_memory().list_memories(limit=1000, **scope())
    return [r for r in found if r.status == RecordStatus.VALID or not valid_only]


def level(record) -> int:
    """How far a record's source is trusted: 3 the handbook, 2 a person on the desk, 1 the agent's own inference."""
    return int(record.metadata.get("source_level", 1))


def annotate(record, status=None, **more) -> None:
    """Change a record's metadata or status. Oracle Agent Memory replaces metadata on update, so every key that
    should survive is passed back."""
    record.metadata.update(more)
    change = {"status": status} if status else {}
    agent_memory().update_memory(record.id, metadata=record.metadata, **change)


def retire(record, state: str, until: str | None = None, by: str = "refine") -> None:
    """Forget without deleting: the record leaves recall and stays in the store, with the reason, the date and
    what retired it (the Refine Cycle, or the handbook)."""
    annotate(
        record, RecordStatus.INVALID, state=state, valid_to=until or DESK["today"], retired_by=by
    )


def restore(record) -> None:
    for key in ("state", "valid_to", "retired_by"):
        record.metadata.pop(key, None)
    annotate(record, RecordStatus.VALID)


# ----------------------------------------------------------------------------- entities
ENTITY_TYPES = ["team", "person", "system", "limit", "status code", "organisation", "other"]
NAME = """Each numbered statement is held in the memory of an insurance claims desk. Say which ONE entity it is a
fact about: a team, a person, a system, a limit, a status code or an outside organisation.
entity: a name from the known entities when one fits, spelled exactly as listed. Otherwise the full name as the
statement writes it, never an abbreviation. A statement about who leads a team, where it sits or how to speak of
it is about the team: "Nadia Hussain leads the Counter Fraud Unit" has entity Counter Fraud Unit, attribute lead,
value Nadia Hussain. The entity is what the statement is about, never the person who happened to say it.
attribute: one to three words for what the statement says about the entity (lead, office, working days,
grade 1 limit, senior limit, meaning). Two statements share an attribute only when a new value for one would
replace the other: reuse a listed attribute in that case, and in no other.
value: the few words of the statement that carry the fact (a name, a place, an amount, a rule).
aliases: every other name the statement itself uses for that entity, such as an abbreviation or a nickname.
An empty list when it uses none."""


def entities() -> dict[str, dict]:
    """The desk's entities: one canonical name each, with its type and the other names people use for it."""
    return {
        row["name"]: row
        for row in rows(
            "SELECT name, entity_type, aliases FROM cl_entities WHERE desk = :d ORDER BY name",
            {"d": DESK["id"]},
        )
    }


def named_in(text: str) -> list[str]:
    """Which entities a piece of text names, by canonical name or by alias."""
    return [
        name
        for name, entity in entities().items()
        if any(
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I)
            for term in [name, *entity["aliases"]]
        )
    ]


def file_entity(name: str, kind: str = "other", add: str = "", drop: str = "") -> None:
    """Keep the registry: create the entity the first time it is named, and add or take back an alias."""
    known = entities().get(name)
    aliases = [alias for alias in (known["aliases"] if known else []) if alias != drop] + (
        [add] if add else []
    )
    execute("DELETE FROM cl_entities WHERE desk = :d AND name = :n", {"d": DESK["id"], "n": name})
    execute(
        "INSERT INTO cl_entities (desk, name, entity_type, aliases) VALUES (:d, :n, :t, JSON(:a))",
        {
            "d": DESK["id"],
            "n": name,
            "t": known["entity_type"] if known else kind,
            "a": json.dumps(aliases),
        },
    )


def witness(record) -> str:
    """A statement as evidence: who said it, when, and the words."""
    return f"{record.metadata.get('source', 'the agent')}, {(record.timestamp or '')[:10]}: “{record.content}”"


def said_in(term: str, record) -> str:
    """The evidence for an alias: the speaker's own message when a conversation used the term, else the statement."""
    heard = rows(
        """SELECT handler, request FROM cl_runs WHERE desk = :d AND arm = 'ada' AND handler = :who
                     AND INSTR(LOWER(request), LOWER(:term)) > 0 ORDER BY created_at FETCH FIRST 1 ROW ONLY""",
        {"d": DESK["id"], "who": record.metadata.get("speaker", ""), "term": term},
    )
    return f"{heard[0]['handler']}: “{heard[0]['request']}”" if heard else witness(record)


def learn_alias(name: str, alias: str, record) -> bool:
    """Another name for an entity is a change to memory, so it is checked and logged like one. The alias must be
    written in the statement it was read from, and must not already name something."""
    alias = re.sub(r"^the\s+", "", alias.strip(), flags=re.I)
    taken = {
        term.lower() for known, entity in entities().items() for term in [known, *entity["aliases"]]
    }
    written = re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", record.content, re.I)
    if not 2 <= len(alias) <= 40 or alias.lower() in taken or not written:
        return False
    file_entity(name, add=alias)
    log_change(
        "entities",
        "alias",
        f"{name} · also called “{alias}”",
        f"{record.metadata.get('source')} used " f"it for {name}",
        record.id,
        [said_in(alias, record)],
        {"entity": name, "alias": alias},
    )
    return True


def name_entities() -> list[dict]:
    """Tag every record that has no entity yet with the one it describes. The model reads the statement and the
    names this desk already uses; the code resolves the answer to one canonical name and writes four metadata
    keys: entity, entity_type, attribute, value."""
    untagged = [record for record in memories() if "entity" not in record.metadata]
    if not untagged:
        return []
    known = {
        **{name: {"entity_type": kind, "aliases": []} for name, kind in GLOSSARY.items()},
        **entities(),
    }
    in_use: dict[str, set] = {}
    for record in memories():
        in_use.setdefault(record.metadata.get("entity"), set()).add(
            record.metadata.get("attribute")
        )
    material = {
        "known entities": [
            {
                "name": name,
                "type": entity["entity_type"],
                "also called": entity["aliases"],
                "attributes": sorted(filter(None, in_use.get(name, []))),
            }
            for name, entity in known.items()
        ],
        "statements": [
            {
                "n": n,
                "statement": record.content,
                "keywords": record.metadata.get("$agent_memory", {}).get("entities", []),
            }
            for n, record in enumerate(untagged)
        ],
    }
    answer = ask_json(
        NAME,
        json.dumps(material),
        fields(
            statements=listed(
                fields(
                    n={"type": "integer"},
                    entity=TEXT,
                    entity_type={"type": "string", "enum": ENTITY_TYPES},
                    attribute=TEXT,
                    value=TEXT,
                    aliases=listed(TEXT),
                )
            )
        ),
        purpose="entities",
    )
    spelled = {
        term.lower(): name for name, entity in known.items() for term in [name, *entity["aliases"]]
    }
    named = []
    for item in answer["statements"]:
        if not 0 <= item["n"] < len(untagged) or not item["entity"].strip():
            continue
        record = untagged[item["n"]]
        team = next(
            (
                known_as
                for term, known_as in spelled.items()
                if known[known_as]["entity_type"] == "team"
                and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", record.content, re.I)
            ),
            None,
        )
        if item["entity_type"] == "person" and team:  # who leads a team is a fact about the team
            item.update(value=item["entity"].strip(), entity=team)
        name = spelled.get(item["entity"].strip().lower(), item["entity"].strip())
        file_entity(name, known.get(name, item)["entity_type"])
        annotate(
            record,
            entity=name,
            entity_type=entities()[name]["entity_type"],
            attribute=item["attribute"].strip().lower(),
            value=item["value"].strip(),
        )
        initials = "".join(word[0] for word in name.split()).upper()  # LLU, for Large Loss Unit
        aliases = [
            alias for alias in [*item["aliases"], initials] if learn_alias(name, alias, record)
        ]
        named.append(
            {
                "entity": name,
                "attribute": record.metadata["attribute"],
                "value": record.metadata["value"],
                "new aliases": ", ".join(aliases),
                "memory": record.content,
            }
        )
    return sorted(named, key=lambda row: (row["entity"], row["attribute"]))


def publish_fact(key: str, text: str, valid_from: str) -> str:
    """The policy handbook speaks: a level-3 fact. What the handbook said before under the same key is
    closed with an end date and linked to its replacement. It is never deleted."""
    client = agent_memory()
    old = [
        r
        for r in client.list_memories(metadata_filter={"fact_key": key}, **scope())
        if r.status == RecordStatus.VALID
    ]
    link = {"memory_id_to_link": old[0].id, "link_type": "supersedes"} if old else {}
    new_id = client.add_memory(
        text,
        memory_type="fact",
        timestamp=valid_from + "T00:00:00",
        metadata={
            "source": "policy handbook",
            "source_level": 3,
            "fact_key": key,
            "session": DESK["session"],
            "settled": True,
        },
        autonomous_linking=False,
        **link,
        **scope(),
    )
    for record in old:
        retire(record, "superseded", until=valid_from, by="handbook")
    name_entities()
    log_change(
        "handbook",
        "supersede" if old else "publish",
        (old[0].content + " → " if old else "") + text,
        f"the policy handbook, in force from {valid_from}",
        new_id,
        approved_by="host",
    )
    return new_id


def state_fact(text: str, who: str, when: str) -> str:
    """A statement written straight into memory by someone on the desk (level 2). Oracle Agent Memory compares
    it with what it already holds and links the two when one repeats or replaces the other."""
    new_id = agent_memory().add_memory(
        text,
        memory_type="fact",
        timestamp=when + "T09:00:00",
        autonomous_linking=True,
        metadata={"source": who, "speaker": who, "source_level": 2, "session": DESK["session"]},
        **scope(),
    )
    name_entities()
    return new_id


def publish_handbook(valid_from: str) -> list[str]:
    """Bring memory in line with the handbook: publish each line that memory does not already hold word for word."""
    in_force = {record.content for record in memories(valid_only=True)}
    return [
        publish_fact(key, text, valid_from)
        for key, text in handbook().items()
        if text not in in_force
    ]


def retain_conversations() -> dict:
    """Write this session's conversations to Oracle Agent Memory, one thread per handler, and wait while it
    extracts what is worth keeping. Each message carries who said it, in which run, and how far to trust it.
    What was extracted is then tagged with the entity it describes."""
    client, written = agent_memory(), {}
    runs = rows(
        """SELECT run_id, handler, request, reply FROM cl_runs
                    WHERE desk = :d AND session_no = :s AND arm = 'ada' ORDER BY created_at""",
        {"d": DESK["id"], "s": DESK["session"]},
    )
    for minute, run in enumerate(runs):
        when = (
            f"{DESK['today']}T09:{minute:02d}:00"
            if minute < 60
            else f"{DESK['today']}T10:{minute - 60:02d}:00"
        )
        about = {
            "session": DESK["session"],
            "run_id": run["run_id"],
            "speaker": run["handler"],
            "source": run["handler"],
            "source_level": 2,
        }
        written.setdefault(run["handler"], []).extend(
            [
                (
                    {
                        "role": "user",
                        "content": f"{run['handler']}: {run['request']}",
                        "timestamp": when,
                    },
                    about,
                ),
                (
                    {
                        "role": "assistant",
                        "content": run["reply"] or "(no reply)",
                        "timestamp": when,
                    },
                    about,
                ),
            ]
        )
    for handler, turns in written.items():
        thread = client.create_thread(
            thread_id=f"{DESK['id']}-s{DESK['session']}-{handler.replace(' ', '-').lower()}",
            **scope(),
        )
        thread.add_messages([turn for turn, _ in turns], metadata=[about for _, about in turns])
    client.wait_for_memory_extraction(timeout=900)
    return {
        "threads": len(written),
        "messages": sum(len(turns) for turns in written.values()),
        "facts named": len(name_entities()),
    }


def in_force(record, settled: bool = True) -> bool:
    """Is this record part of what recall may read? Settled memory is what is valid and was never retired.
    Unsettled memory is memory as retention left it: what the Refine Cycle retired is read as well."""
    if settled:
        return record.status == RecordStatus.VALID and not record.metadata.get("state")
    return record.status == RecordStatus.VALID or record.metadata.get("retired_by") == "refine"


def recall(
    query: str, limit: int = 6, near: float = 0.47, budget: int = 450, settled: bool = True
) -> list[dict]:
    """Filter, retrieve, rerank, budget. Only this desk's records that are still in force are searched;
    hybrid search finds candidates and the far ones are dropped; a stronger source moves up; and the list
    stops at the token budget."""
    found = agent_memory().search(
        query,
        max_results=2 * limit,
        record_types=RECALLED,
        exact_user_match=True,
        exact_agent_match=True,
        include_invalid_results=not settled,
        **scope(),
    )
    ranked = sorted(
        (hit for hit in found if hit.distance <= near and in_force(hit.record, settled)),
        key=lambda hit: hit.distance - 0.03 * level(hit.record),
    )
    kept, used = [], 0
    for hit in ranked[:limit]:
        used += len(hit.record.content) // 4
        if used > budget:
            break
        kept.append(
            {
                "memory_id": hit.record.id,
                "kind": hit.record.record_type,
                "content": hit.record.content,
                "source": hit.record.metadata.get("source", "the agent"),
                "level": level(hit.record),
                "since": (hit.record.timestamp or "")[:10],
                "distance": round(hit.distance, 3),
            }
        )
    return kept


def memory_block(found: list[dict]) -> str:
    if not found:
        return ""
    lines = [
        f"- {m['content']} (source: {m['source']}, level {m['level']}, since {m['since']})"
        for m in found
    ]
    return (
        "What this desk's memory holds that may bear on the request. When two lines disagree, the higher "
        "source level wins, and between equals the newer one:\n" + "\n".join(lines)
    )


def log_recalls(run: dict) -> None:
    """Use is evidence too: note which memories were put in front of the model for this run, as a recalled
    line or on an entity card."""
    shown = run["memories"] + [row for card in run["entities"] for row in card["attributes"]]
    if shown:
        execute(
            "INSERT INTO cl_recalls (desk, memory_id, run_id, desk_date) VALUES (:1, :2, :3, :4)",
            many=[(DESK["id"], m["memory_id"], run["run_id"], DESK["today"]) for m in shown],
        )


def memory_table() -> list[dict]:
    """Every record with its provenance: what it says, who said it, when it was true, and what became of it."""
    used = {
        row["memory_id"]: row["n"]
        for row in rows(
            "SELECT memory_id, COUNT(*) AS n FROM cl_recalls WHERE desk = :d GROUP BY memory_id",
            {"d": DESK["id"]},
        )
    }
    table = [
        {
            "kind": r.record_type,
            "entity": r.metadata.get("entity", ""),
            "attribute": r.metadata.get("attribute", ""),
            "value": r.metadata.get("value", ""),
            "memory": r.content,
            "source": r.metadata.get("source", "the agent"),
            "level": level(r),
            "valid_from": (r.timestamp or "")[:10],
            "valid_to": r.metadata.get("valid_to", ""),
            "status": r.metadata.get("state")
            or ("active" if r.status == RecordStatus.VALID else "retired by the package"),
            "recalled": used.get(r.id, 0),
            "memory_id": r.id,
        }
        for r in memories()
    ]
    return sorted(table, key=lambda row: (row["valid_from"], row["memory"]))


def memory_as_of(day: str) -> list[dict]:
    """What the desk held to be true on a given day. Recall reads what is active; audit reads everything."""
    return [
        row
        for row in memory_table()
        if row["valid_from"] <= day
        and (not row["valid_to"] or day < row["valid_to"])
        and row["status"] in ("active", "superseded", "decayed")
    ]


def entity_card(name: str, as_of: str | None = None) -> dict:
    """One entity as memory holds it: what is true of it now, each line with its source, level and start date,
    and the values it used to have. `as_of` gives the card as it stood on an earlier day. The name may be an alias."""
    name = (named_in(name) or [name])[0]
    entity, day = entities().get(name, {"entity_type": "", "aliases": []}), as_of or DESK["today"]
    held = [row for row in memory_table() if row["entity"] == name]
    current = [
        row
        for row in (memory_as_of(day) if as_of else held)
        if row["entity"] == name and (as_of or row["status"] == "active")
    ]
    history = [
        row
        for row in held
        if row["valid_to"] and row["valid_to"] <= day and row["status"] in ("superseded", "decayed")
    ]
    return {
        "entity": name,
        "type": entity["entity_type"],
        "aliases": entity["aliases"],
        "as_of": day,
        "attributes": sorted(current, key=lambda row: (row["attribute"], row["valid_from"])),
        "history": history,
    }


def entity_block(cards: list[dict]) -> str:
    """Entity cards as the model reads them: one block per entity the request names, not scattered lines."""
    blocks = []
    for card in [card for card in cards if card["attributes"]]:
        also = f"; also called {', '.join(card['aliases'])}" if card["aliases"] else ""
        lines = [
            f"- {row['memory']} (source: {row['source']}, level {row['level']}, since {row['valid_from']})"
            for row in card["attributes"][:8]
        ]
        blocks.append(f"{card['entity']} ({card['type']}{also})\n" + "\n".join(lines))
    if not blocks:
        return ""
    return (
        "What this desk's memory holds about what the request names. Each entity is listed once, with "
        "what is true of it now:\n\n" + "\n\n".join(blocks)
    )


REPLACES = (
    "supersedes",
    "contradicts",
)  # the package uses either word when a newer statement displaces an older one


def desk_links(records: dict) -> list:
    """The links between this desk's records. The store holds every desk's links, so they are filtered here."""
    return [
        link
        for link in OAM["store"].list_relations()
        if link.source_record_id in records and link.target_record_id in records
    ]


COMPARE = """You compare statements held in an agent's memory. For each numbered pair, say how the NEW statement
relates to the OLD one: 'repeats' if it says the same thing, 'replaces' if the two cannot both be true now and the
new one is the later claim, 'unrelated' if both can be true. A report that someone thinks or has heard a different
value is a claim of that value: treat it as 'replaces'."""


def link_missed(records: dict, links: list) -> int:
    """The package links most statements as it extracts them, and misses some. For every statement this session
    added that it linked to nothing, find the closest older statements still in force and ask the model one
    question about each pair. An answer of 'repeats' or 'replaces' becomes the link the package did not write."""
    client, pairs = agent_memory(), []
    linked = {
        link.source_record_id for link in links if link.relation_type in ("duplicates", *REPLACES)
    }
    for new in records.values():
        if (
            new.metadata.get("session") != DESK["session"]
            or new.metadata.get("settled")
            or new.status != RecordStatus.VALID
            or new.id in linked
        ):
            continue
        near = client.search(
            new.content,
            max_results=4,
            record_types=RECALLED,
            include_invalid_results=False,
            exact_user_match=True,
            exact_agent_match=True,
            **scope(),
        )
        pairs += [
            (new, records[hit.record.id])
            for hit in near
            if hit.record.id in records
            and hit.record.id != new.id
            and hit.distance <= 0.4
            and (hit.record.timestamp or "") < (new.timestamp or "")
        ][:2]
    if not pairs:
        return 0
    material = [
        {"pair": n, "new": new.content, "old": old.content} for n, (new, old) in enumerate(pairs)
    ]
    answer = ask_json(
        COMPARE,
        json.dumps(material),
        fields(
            pairs=listed(
                fields(
                    pair={"type": "integer"},
                    relation={"type": "string", "enum": ["repeats", "replaces", "unrelated"]},
                )
            )
        ),
        purpose="entities",
    )
    found = [
        item
        for item in answer["pairs"]
        if item["relation"] != "unrelated" and 0 <= item["pair"] < len(pairs)
    ]
    for item in found:
        new, old = pairs[item["pair"]]
        kind = (
            ("duplicates", "duplicates")
            if item["relation"] == "repeats"
            else ("supersedes", "is_superseded_by")
        )
        client.link_records(
            new.id,
            new.record_type,
            old.id,
            old.record_type,
            kind[0],
            opposite_relation_type=kind[1],
        )
    return len(found)


def about(record) -> str:
    """How a change is headed: the entity a record describes, and which attribute of it."""
    return (
        f"{record.metadata.get('entity', 'unnamed')} · {record.metadata.get('attribute', 'note')}"
    )


def value(record) -> str:
    return record.metadata.get("value") or record.content


def same_subject(new, old) -> bool:
    """Do two records describe the same attribute of the same entity?"""
    return (new.metadata.get("entity"), new.metadata.get("attribute")) == (
        old.metadata.get("entity"),
        old.metadata.get("attribute"),
    )


def decide(link, new, old, repeats: list, closed: dict) -> dict | None:
    """One link, one decision: merge, keep beside, supersede, or fold into a change that is already made."""
    change = {
        "entity": old.metadata.get("entity", "unnamed"),
        "target": new.id,
        "evidence": [witness(old), witness(new)],
    }
    if link.relation_type == "duplicates":  # said twice: one memory, two witnesses
        keep = (
            None if old.metadata.get("state") else RecordStatus.VALID
        )  # the original stays in recall
        annotate(
            old,
            keep,
            confirmed_by=[*old.metadata.get("confirmed_by", []), new.metadata.get("source")],
        )
        retire(new, "merged")
        return {
            **change,
            "op": "merge",
            "record": f"{about(old)}: {value(old)}, said again",
            "why": f"{new.metadata.get('source')} repeated “{old.content}”",
        }
    if level(new) < level(old):  # a rumour against a stronger source
        agent_memory().update_record_link(
            link.id, relation_type="contradicts", opposite_relation_type="contradicts"
        )
        restore(old)
        retire(new, "kept beside")
        return {
            **change,
            "op": "keep beside",
            "record": f"{about(old)}: {value(old)} stands, {value(new)} is kept beside it",
            "why": f"a level-{level(new)} source ({new.metadata.get('source')}) cannot replace "
            f"level {level(old)} ({old.metadata.get('source')}): “{old.content}” stands",
        }
    if old.id in closed:  # a second sentence about a change already made:
        closed[old.id]["evidence"].append(witness(new))  # one change, one more witness
        annotate(
            new, settled=True, attribute="note", value=""
        )  # kept on the entity as a note, not a second value
        return None
    for stale in [old, *repeats]:  # the old statement, and anyone who repeated it
        retire(stale, "superseded", until=(new.timestamp or DESK["today"])[:10])
    annotate(new, settled=True)
    return {
        **change,
        "op": "supersede",
        "record": f"{about(old)}: {value(old)} → {value(new)}",
        "why": f"a newer statement from an equal or stronger source ({new.metadata.get('source')})",
    }


def settle_facts() -> list[dict]:
    """Every new memory gets a decision, and every decision is a change to one attribute of one entity.
    Oracle Agent Memory links a new statement to what it already holds: this one repeats that one, this one
    supersedes that one. The package decides on wording and recency; `decide()` adds the rule the desk needs,
    which is about sources. A statement may replace one from an equal or weaker source. A rumour may not replace
    the handbook: it is kept beside it, out of recall."""
    changes, closed, folded = [], {}, set()
    name_entities()
    records = {record.id: record for record in memories()}
    link_missed(records, desk_links(records))
    links = [
        link for link in desk_links(records) if link.relation_type in ("duplicates", *REPLACES)
    ]
    pair = lambda link: (records[link.source_record_id], records[link.target_record_id])  # noqa: E731
    twins = [
        (link.source_record_id, link.target_record_id)
        for link in links
        if link.relation_type == "duplicates"
    ]
    for link in sorted(
        links, key=lambda link: (link.relation_type != "duplicates", not same_subject(*pair(link)))
    ):
        new, old = pair(link)  # repeats first, then a new value for the same attribute
        if new.metadata.get("settled") or new.metadata.get("state"):
            continue  # decided in an earlier pass
        repeats = [records[a if b == old.id else b] for a, b in twins if old.id in (a, b)]
        change = decide(link, new, old, repeats, closed)
        folded.add(new.id)
        if change:
            changes.append(change)
            closed.update({old.id: change} if change["op"] == "supersede" else {})
    for record in records.values():  # everything else this session added
        if (
            record.metadata.get("session") == DESK["session"]
            and record.status == RecordStatus.VALID
            and record.id not in folded
            and not record.metadata.get("settled")
            and not record.metadata.get("state")
        ):
            annotate(record, settled=True)
            changes.append(
                {
                    "op": "add",
                    "entity": record.metadata.get("entity", "unnamed"),
                    "target": record.id,
                    "record": f"{about(record)}: {value(record)}",
                    "evidence": [witness(record)],
                    "why": f"stated by {record.metadata.get('source')}, level {level(record)}",
                }
            )
    return sorted(changes, key=lambda change: change["entity"])


def show_changes(changes: list[dict]) -> None:
    """A report grouped by entity: each entity once, and under it what changed."""
    heading = None
    for change in changes:
        if change["entity"] != heading:
            heading = change["entity"]
            print(heading)
        print(
            f"    {change['op']:<12}{change['record'].split(' · ', 1)[-1]}\n{'':<16}why: {change['why'][:120]}"
        )


def show_card(card: dict) -> None:
    """An entity card for a person to read: what is true of it on the day, and what used to be."""
    also = f", also called {', '.join(card['aliases'])}" if card["aliases"] else ""
    print(f"{card['entity']} ({card['type']}{also}), as of {card['as_of']}")
    for row in card["attributes"]:
        print(
            f"    {row['attribute']:<24}{(row['value'] or row['memory'])[:44]:<46}{row['source']}, level {row['level']}, "
            f"since {row['valid_from']}"
        )
    for row in card["history"]:
        print(
            f"    earlier {row['attribute']:<16}{(row['value'] or row['memory'])[:44]:<46}{row['valid_from']} to "
            f"{row['valid_to']}, {row['status']}"
        )


def decay(unused_days: int = 90) -> list[dict]:
    """Use reinforces a memory and neglect lets it fade. A record below handbook level that is older than
    `unused_days` and has never once been recalled leaves recall. It stays in the store and can be restored."""
    used = {
        row["memory_id"]
        for row in rows(
            "SELECT DISTINCT memory_id FROM cl_recalls WHERE desk = :d", {"d": DESK["id"]}
        )
    }
    changes = []
    for record in memories(valid_only=True):
        age = (
            date.fromisoformat(DESK["today"])
            - date.fromisoformat((record.timestamp or DESK["today"])[:10])
        ).days
        if level(record) < 3 and age > unused_days and record.id not in used:
            retire(record, "decayed")
            changes.append(
                {
                    "op": "decay",
                    "record": record.content,
                    "target": record.id,
                    "why": f"{age} days old and never recalled",
                }
            )
    return changes


def forget_desk() -> None:
    """Start over: remove this desk's memories, threads and messages from Oracle Agent Memory."""
    agent_memory()
    if OAM["store"].get("user_profile", DESK["id"]) is not None:
        OAM["client"].delete_user(DESK["id"], cascade=True)
