"""Graph of one metagame (tier, month, rating) as two plain tables: nodes and edges.

Nodes: every row of pokemon, item, ability, move, type and nature, whether used in the month or not.
Ids are "kind:id" (e.g. "pokemon:25", "item:12"), since ids repeat across tables.

Edges: only the month's usage relations. The weight always means the same thing, a probability given A:

- teammate  A -> B     P(B is on the team | A is on the team)
- counter   B -> A     p = P(B KOs A or forces it out | they meet), with n (encounters), d (std of p), score = p - 4d
- item, move, ability, tera, nature   A -> X     P(A's set uses X); nature sums A's spreads with that nature

Nothing is cut here (self-loops, zero weights and negative scores included): every cut is a filter in the view.
"""

import io
import zipfile

import pandas as pd
from db import query
from queries import METAGAME_TOTALS

NODES = {
    "pokemon": """
        WITH u AS (
            SELECT pokemon_id, usage, raw_count FROM usage
            WHERE date = :date AND category_id = :category_id AND rating = :rating
        )
        SELECT 'pokemon:' || p.id AS id, 'pokemon' AS kind, p.name,
               coalesce(u.usage, 0) AS usage, coalesce(u.raw_count, 0) AS raw_count,
               t1.name AS type_1, t2.name AS type_2,
               p.hp, p.attack, p.defense, p.special_attack, p.special_defense, p.speed, p.weight,
               p.is_fully_evolved, s.is_legendary, s.is_mythical, s.generation
        FROM pokemon p
        LEFT JOIN u ON u.pokemon_id = p.id
        LEFT JOIN "type" t1 ON t1.id = p.type_1_id
        LEFT JOIN "type" t2 ON t2.id = p.type_2_id
        LEFT JOIN species s ON s.id = p.species_id
    """,
    "item": """
        SELECT 'item:' || i.id AS id, 'item' AS kind, i.name, c.name AS category
        FROM item i LEFT JOIN item_category c ON c.id = i.category_id
    """,
    "ability": """
        SELECT 'ability:' || id AS id, 'ability' AS kind, name, generation FROM ability
    """,
    "move": """
        SELECT 'move:' || m.id AS id, 'move' AS kind, m.name, t.name AS type, dc.name AS damage_class,
               m.power, m.accuracy, m.priority, m.pp, m.generation
        FROM move m
        LEFT JOIN "type" t ON t.id = m.type_id
        LEFT JOIN damage_class dc ON dc.id = m.damage_class_id
    """,
    "type": """
        SELECT 'type:' || id AS id, 'type' AS kind, name, generation FROM "type"
    """,
    "nature": """
        SELECT 'nature:' || n.id AS id, 'nature' AS kind, n.name,
               up.name AS increased_stat, down.name AS decreased_stat
        FROM nature n
        LEFT JOIN stat up ON up.id = n.increased_stat_id
        LEFT JOIN stat down ON down.id = n.decreased_stat_id
    """,
}

# Pokémon -> X relations read straight from one usage table: relation -> (table, column, node kind)
SET_RELATIONS = {
    "item":    ("usage_item",      "item_id",    "item"),
    "move":    ("usage_move",      "move_id",    "move"),
    "ability": ("usage_ability",   "ability_id", "ability"),
    "tera":    ("usage_tera_type", "type_id",    "type"),
}

SET_EDGES = "\nUNION ALL\n".join(f"""
    SELECT 'pokemon:' || u.pokemon_id, '{kind}:' || x.{column}, '{relation}',
           x.weight / total.total, NULL::float8, NULL::float8, NULL::float8
    FROM {table} x JOIN u USING (usage_id) JOIN total USING (usage_id)
""" for relation, (table, column, kind) in SET_RELATIONS.items())

EDGES = METAGAME_TOTALS + f"""
    SELECT 'pokemon:' || u.pokemon_id AS source, 'pokemon:' || x.teammate_id AS target, 'teammate' AS relation,
           x.weight / total.total AS weight, NULL::float8 AS n, NULL::float8 AS d, NULL::float8 AS score
    FROM usage_teammate x JOIN u USING (usage_id) JOIN total USING (usage_id)

    UNION ALL

    SELECT 'pokemon:' || c.counter_id, 'pokemon:' || u.pokemon_id, 'counter', c.p, c.n, c.d, c.p - 4 * c.d
    FROM usage_check_counter c JOIN u USING (usage_id)

    UNION ALL

    {SET_EDGES}

    UNION ALL

    SELECT 'pokemon:' || u.pokemon_id, 'nature:' || x.nature_id, 'nature',
           sum(x.weight) / total.total, NULL::float8, NULL::float8, NULL::float8
    FROM usage_spread x JOIN u USING (usage_id) JOIN total USING (usage_id)
    GROUP BY u.pokemon_id, x.nature_id, total.total
"""


def nodes(category_id: int, date, rating: int) -> pd.DataFrame:
    """Every node of every kind; month attributes (usage, raw_count) are 0 for Pokémon not used."""
    params = {"category_id": category_id, "date": date, "rating": rating}
    return pd.concat([query(sql, **(params if kind == "pokemon" else {})) for kind, sql in NODES.items()],
                     ignore_index=True)


def edges(category_id: int, date, rating: int) -> pd.DataFrame:
    """Every usage relation of the metagame, uncut."""
    return query(EDGES, category_id=category_id, date=date, rating=rating)


def filter_graph(nodes: pd.DataFrame, edges: pd.DataFrame, *, kinds=None, min_usage=None, relations=None,
                 min_weight=None, drop_zero=False, min_n=None, reliable_counters=False, drop_self_loops=False,
                 drop_isolated=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each argument is one filter; None / False = off, so with no arguments the graph comes back whole.

    kinds: node kinds kept · min_usage: Pokémon with usage below it are removed (0-1) · relations: relations kept ·
    min_weight: edges with weight below it are removed · drop_zero: edges with weight 0 are removed ·
    min_n: counter edges with fewer encounters are removed · reliable_counters: counter edges with p - 4d <= 0
    are removed · drop_self_loops: A -> A edges are removed · drop_isolated: node kinds whose nodes without
    edges are removed (applied last, after every other filter).

    An edge whose endpoint was removed by a node filter goes with it.
    """
    if kinds is not None:
        nodes = nodes[nodes["kind"].isin(kinds)]  # pyright: ignore[reportAssignmentType]
    if min_usage is not None:
        nodes = nodes[(nodes["kind"] != "pokemon") | (nodes["usage"] >= min_usage)]  # pyright: ignore[reportAssignmentType]

    if relations is not None:
        edges = edges[edges["relation"].isin(relations)]  # pyright: ignore[reportAssignmentType]
    if min_weight is not None:
        edges = edges[edges["weight"] >= min_weight]  # pyright: ignore[reportAssignmentType]
    if drop_zero:
        edges = edges[edges["weight"] > 0]  # pyright: ignore[reportAssignmentType]
    if min_n is not None:
        edges = edges[(edges["relation"] != "counter") | (edges["n"] >= min_n)]  # pyright: ignore[reportAssignmentType]
    if reliable_counters:
        edges = edges[(edges["relation"] != "counter") | (edges["score"] > 0)]  # pyright: ignore[reportAssignmentType]
    if drop_self_loops:
        edges = edges[edges["source"] != edges["target"]]  # pyright: ignore[reportAssignmentType]

    edges = edges[edges["source"].isin(nodes["id"]) & edges["target"].isin(nodes["id"])]  # pyright: ignore[reportAssignmentType]

    if drop_isolated is not None:
        linked = pd.concat([edges["source"], edges["target"]]).unique()
        nodes = nodes[~nodes["kind"].isin(drop_isolated) | nodes["id"].isin(linked)]  # pyright: ignore[reportAssignmentType, reportArgumentType]

    return nodes, edges


def to_zip(nodes: pd.DataFrame, edges: pd.DataFrame) -> bytes:
    """nodes.csv + edges.csv in one ZIP. Node columns of other kinds are left empty (integers stay integers)."""
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("nodes.csv", nodes.convert_dtypes().to_csv(index=False))
        archive.writestr("edges.csv", edges.to_csv(index=False))

    return buffer.getvalue()
