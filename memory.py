"""
Wolfex Assistant - Long-term Memory (RAG)
Stores facts about you in a local vector database (ChromaDB) so Wolfex can recall
them across sessions - not just within one conversation. Runs fully offline, free,
using ChromaDB's built-in embedding model (downloads once, ~80MB, then works locally).
"""

import chromadb
import os
import re
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "wolfex_memory_db")

_client = chromadb.PersistentClient(path=DB_PATH)
_collection = _client.get_or_create_collection(name="wolfex_memories")

# Largest distance (0 = identical, 2 = unrelated) at which a memory may be deleted or
# replaced. It must ALSO contain the request's own words: distance alone rates "my
# brother's name" close to "my sister's name is Priya".
MAX_MATCH_DISTANCE = 1.2
_MAX_HINT_DISTANCE = 1.3
_MATCH_CANDIDATES = 10

_NEGATIONS = {"not", "no", "never", "don't", "dont", "doesn't", "doesnt", "isn't", "isnt",
              "can't", "cant", "won't", "wont", "didn't", "didnt", "aren't", "wasn't", "haven't",
              "hasn't", "illa", "illai", "pidikkadhu", "pidikathu", "pidikkathu"}
_IGNORED_WORDS = set("""
    i i'm im i've ive me my mine we we're us our you your the a an is are was were am be been
    have has had do does did will to of on in at for with about and or that this it it's its
    there there's any more anymore now please what said told
    en ennoda enoda naan enakku namma pathi patti nu da di machi bro
""".split())


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower().replace("\u2019", "'"))


def _stem(word: str) -> str:
    word = re.sub(r"'s$", "", word)
    for suffix in ("ies", "ing", "ic", "s", "y"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def _key_words(text: str) -> set[str]:
    return {_stem(w) for w in _words(text) if w not in _IGNORED_WORDS and w not in _NEGATIONS}


def _is_negative(text: str) -> bool:
    return any(w in _NEGATIONS for w in _words(text))


def _nearest(query: str) -> list[tuple[str, str, float]]:
    """(id, text, distance) of the stored memories closest to 'query', nearest first."""
    count = _collection.count()
    if count == 0:
        return []
    results = _collection.query(query_texts=[query], n_results=min(_MATCH_CANDIDATES, count),
                                include=["documents", "distances"])
    return list(zip(results["ids"][0], results["documents"][0], results["distances"][0]))


def _filter_matches(query: str, nearest: list[tuple[str, str, float]]) -> list[tuple[str, str]]:
    exact = [(i, doc) for i, doc, _ in nearest if _words(doc) == _words(query)]
    if exact:
        return exact

    wanted = _key_words(query)
    if not wanted:
        return []
    matches = []
    for memory_id, doc, distance in nearest:
        if distance > MAX_MATCH_DISTANCE or not wanted <= _key_words(doc):
            continue
        # "I like coffee" must not match "I don't like coffee". A single word such as
        # "coffee" only names the topic, so it may match either.
        if _is_negative(query) != _is_negative(doc) and (len(wanted) > 1 or _is_negative(query)):
            continue
        matches.append((memory_id, doc))
    return matches


def find_matches(query: str) -> list[tuple[str, str]]:
    """
    Memories that are clearly about 'query', as (id, text): close in meaning, and containing
    every key word of the query. A memory with exactly the same words wins outright.
    """
    return _filter_matches(query, _nearest(query))


def _ask_which(docs: list[str]) -> str:
    listed = "\n".join(f'- "{d}"' for d in docs)
    return (f"More than one memory matches, so I haven't changed anything:\n{listed}\n"
            f'Say "forget that" followed by the exact one.')


def remember(fact: str) -> str:
    """
    Stores a new fact/memory permanently.
    """
    if not fact:
        return "There's nothing to remember there."

    memory_id = f"mem_{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    _collection.add(
        documents=[fact],
        ids=[memory_id],
        metadatas=[{"created": datetime.now().strftime("%Y-%m-%d %H:%M")}],
    )
    return f"Got it, I'll remember that: {fact}"


def recall(query: str, n_results: int = 3) -> list[str]:
    """
    Searches stored memories for ones relevant to the current message.
    Returns a list of matching memory texts (empty list if nothing relevant or no memories yet).
    """
    count = _collection.count()
    if count == 0:
        return []

    n_results = min(n_results, count)
    results = _collection.query(query_texts=[query], n_results=n_results)

    documents = results.get("documents", [[]])[0]
    return documents


def forget_all() -> str:
    """
    Wipes all stored memories. Use with care - this cannot be undone.
    """
    global _collection
    _client.delete_collection(name="wolfex_memories")
    _collection = _client.get_or_create_collection(name="wolfex_memories")
    return "I've cleared everything I remembered about you."


def forget_matching(query: str) -> str:
    """
    Deletes the memory that 'query' clearly refers to. Deletes nothing if there is no close
    match or if several different memories match. The reply always shows what was removed.
    """
    nearest = _nearest(query)
    if not nearest:
        return "I don't have anything stored, so there's nothing to forget."

    matches = _filter_matches(query, nearest)
    if not matches:
        reply = "I couldn't find a memory that clearly matches that, so I haven't removed anything."
        _, doc, distance = nearest[0]
        if distance <= _MAX_HINT_DISTANCE:
            reply += f' The closest is "{doc}". If you meant that, say "forget that {doc}".'
        return reply

    docs = list(dict.fromkeys(doc for _, doc in matches))
    if len({tuple(_words(d)) for d in docs}) > 1:
        return _ask_which(docs)

    _collection.delete(ids=[memory_id for memory_id, _ in matches])
    return f"Got it, I removed this from what I remembered: \"{docs[0]}\""


def offer_to_forget(topic: str, loose: bool = False) -> str | None:
    """
    For remarks like "there is no meeting on Friday", which may mean a memory is out of date.
    Never deletes: says how to remove the matching memory, or returns None if there isn't one.
    loose=True is for "that's wrong, my birthday is March 5", where some words will differ.
    """
    matches = find_matches(topic)
    if not matches and loose:
        wanted = _key_words(topic)
        matches = [(memory_id, doc) for memory_id, doc, distance in _nearest(topic)
                   if distance <= MAX_MATCH_DISTANCE and wanted & _key_words(doc)]
    if not matches:
        return None
    doc = matches[0][1]
    return (f'I still have this saved: "{doc}". I haven\'t changed it. '
            f'To remove it, say "forget that {doc}".')


def find_outdated(new_fact: str, old_detail: str) -> list[tuple[str, str]]:
    """Memories, as (id, text), that a correction refers to. See update_matching."""
    old_words = _key_words(old_detail)
    subject = _key_words(new_fact)
    if not old_words <= subject:
        subject -= old_words  # sharing only "March" with the old detail is not enough
    return [
        (memory_id, doc) for memory_id, doc, distance in _nearest(new_fact)
        if old_words and distance <= MAX_MATCH_DISTANCE
        and old_words <= _key_words(doc) and subject & _key_words(doc)
    ]


def update_matching(new_fact: str, old_detail: str) -> str | None:
    """
    Replaces one memory with new_fact, for corrections such as "actually my birthday is
    March 5, not March 3". The memory must contain the old detail and share the subject of
    the new fact. Returns None, changing nothing, if no memory fits.
    """
    matches = find_outdated(new_fact, old_detail)
    if not matches:
        return None

    docs = list(dict.fromkeys(doc for _, doc in matches))
    if len(docs) > 1:
        return _ask_which(docs)

    _collection.update(ids=[matches[0][0]], documents=[new_fact])
    if len(matches) > 1:
        _collection.delete(ids=[memory_id for memory_id, _ in matches[1:]])
    return f'Updated. I replaced "{docs[0]}" with "{new_fact}".'


def memory_count() -> int:
    return _collection.count()
