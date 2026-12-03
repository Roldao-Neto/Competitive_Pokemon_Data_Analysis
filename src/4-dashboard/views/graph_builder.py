import pandas as pd
import streamlit as st
from charts import number
from db import describe, params, selected
from graph import edges, filter_graph, nodes, to_zip

KINDS = {"pokemon": "Pokémon", "item": "Itens", "ability": "Habilidades", "move": "Golpes", "type": "Tipos",
         "nature": "Naturezas"}
RELATIONS = {"teammate": "Companheiros", "counter": "Checks e counters", "item": "Itens", "move": "Golpes",
             "ability": "Habilidades", "tera": "Tera types", "nature": "Naturezas"}

st.title("Criação de grafos")
st.caption(describe())

all_nodes, all_edges = nodes(**params()), edges(**params())

# Every filter is off until its toggle is turned on: by default the graph has every node and every relation
st.subheader("Filtros")
filters = {}

if st.toggle("Escolher tipos de nó", key="grafo_kinds_on"):
    filters["kinds"] = st.pills("Tipos de nó mantidos", list(KINDS), format_func=KINDS.get, selection_mode="multi",  # pyright: ignore[reportCallIssue, reportArgumentType]
                                default=list(KINDS), key="grafo_kinds")

if st.toggle("Uso mínimo dos Pokémon", key="grafo_usage_on"):
    filters["min_usage"] = st.number_input("Uso mínimo (%)", 0.0, 100.0, 1.0, step=0.5, format="%.2f",
                                           key="grafo_usage") / 100
    st.caption("Remove os Pokémon com uso abaixo do valor e todas as arestas deles.")

if st.toggle("Escolher relações", key="grafo_relations_on"):
    filters["relations"] = st.pills("Relações mantidas", list(RELATIONS), format_func=RELATIONS.get,  # pyright: ignore[reportCallIssue, reportArgumentType]
                                    selection_mode="multi", default=list(RELATIONS), key="grafo_relations")

if st.toggle("Peso mínimo", key="grafo_weight_on"):
    filters["min_weight"] = st.number_input("Peso mínimo", 0.0, None, 0.05, step=0.01, format="%.3f",
                                            key="grafo_weight")
    st.caption("Remove as arestas com peso abaixo do valor, em todas as relações.")

filters["drop_zero"] = st.toggle("Remover arestas de peso zero", key="grafo_zero")

if st.toggle("Mínimo de confrontos nos counters", key="grafo_n_on"):
    filters["min_n"] = st.number_input("Confrontos (n) mínimos", 0, None, 100, step=10, key="grafo_n")
    st.caption("Remove as arestas de counter com menos confrontos que o valor. As outras relações não mudam.")

filters["reliable_counters"] = st.toggle(
    "Só counters com p − 4d > 0", key="grafo_score",
    help="Critério conservador do Smogon: a chance de derrubar ou forçar a troca, menos 4 desvios padrão.")

filters["drop_self_loops"] = st.toggle("Remover autolaços (A → A)", key="grafo_loops")

if st.toggle("Remover nós isolados", key="grafo_isolated_on"):
    filters["drop_isolated"] = st.pills("Tipos de nó sem arestas removidos", list(KINDS), format_func=KINDS.get,  # pyright: ignore[reportCallIssue, reportArgumentType]
                                        selection_mode="multi", default=list(KINDS), key="grafo_isolated")
    st.caption("Aplicado por último, depois de todos os outros filtros.")

kept_nodes, kept_edges = filter_graph(all_nodes, all_edges, **filters)

# Result: what is left of each kind and relation
st.subheader("Grafo gerado")
left, right = st.columns(2)
left.metric("Nós", number(len(kept_nodes)))
right.metric("Arestas", number(len(kept_edges)))


def counts(kept: pd.Series, total: pd.Series, labels: dict, title: str) -> pd.DataFrame:
    table = pd.DataFrame({"Mantidos": kept.value_counts(), "Total": total.value_counts()})
    table = table.reindex(list(labels)).fillna(0).astype(int).map(number)
    return table.rename(index=labels).rename_axis(title).reset_index()


left.dataframe(counts(kept_nodes["kind"], all_nodes["kind"], KINDS, "Tipo de nó"), hide_index=True)  # pyright: ignore[reportArgumentType]
right.dataframe(counts(kept_edges["relation"], all_edges["relation"], RELATIONS, "Relação"), hide_index=True)  # pyright: ignore[reportArgumentType]

metagame = selected()
st.download_button(
    "Baixar nodes.csv e edges.csv (.zip)",
    data=lambda: to_zip(kept_nodes, kept_edges),
    file_name=f"grafo_{metagame['code']}_{metagame['date']:%Y-%m}_{metagame['rating']}.zip",
    mime="application/zip",
    on_click="ignore",
    type="primary",
    icon=":material/download:",
)

with st.expander("O que tem nos arquivos"):
    st.markdown("""
**nodes.csv**: um nó por linha de cada tabela, com `id` no formato `tipo:id` (ex.: `pokemon:25`), `kind` e `name`.
Os Pokémon trazem `usage` e `raw_count` do recorte (0 se não foram usados), tipos, stats e espécie; as demais colunas
dependem do tipo do nó e ficam vazias nos outros.

**edges.csv**: `source`, `target`, `relation`, `weight`, e `n`, `d`, `score` só nos counters.
O peso é sempre uma probabilidade dada o Pokémon A:

| relação | aresta | peso |
|---|---|---|
| Companheiros | A → B | P(B está no time \\| A está no time) |
| Checks e counters | B → A | `p`: P(B derruba A ou força a troca \\| confronto); `score` = p − 4d |
| Itens, golpes, habilidades, Tera, naturezas | A → X | P(o set de A usa X) |
""")
