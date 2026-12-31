"""
python evaluate.py
"""

from collections.abc import Iterable
from typing import cast

import pandas as pd

import dataset
import diversity
import metrics
import recommend as rec


def main() -> None:
    items, interactions = dataset.load()
    train, hidden = hide_reads(interactions)

    print(evaluate(items, train, hidden).round(3).to_string())


def hide_reads(
    interactions: dataset.Interactions,
    n_users: int = 500,
    n_hidden: int = 5,
    min_reads: int = 20,
    seed: int = 42,
) -> tuple[dataset.Interactions, dataset.Interactions]:
    """
    Hide some random reads of some random users so recommendations can be evaluated by those hidden reads

    Params:
        n_users - how many users to test on
        n_hidden - how many reads to hide per user
        min_reads - only users with at least this many reads, so something is left to learn from
        seed - the same seed hides the same reads, so results of two runs can be compared

    Returns (what the model may see, hidden reads)
    """
    liked = interactions[(interactions.chapters_read > 0) & (interactions.status != "DROPPED")]

    n_reads = liked.groupby("user_id").size()
    user_ids = n_reads[n_reads >= min_reads].sample(n_users, random_state=seed).index

    hidden = liked[liked.user_id.isin(user_ids)].groupby("user_id").sample(n_hidden, random_state=seed)

    return interactions.drop(hidden.index), cast(dataset.Interactions, hidden)


def evaluate(
    items: dataset.Items,
    train: dataset.Interactions,
    hidden: dataset.Interactions,
    k: int = 10,
    gamma: float = 0.15,
) -> pd.DataFrame:
    """
    Compare several scores: which one puts the hidden reads into the top k?

    Returns one row per score, one column per metric
    """
    Sim = rec.i2i_similarity(train)

    # 1. for every test user, score all manga that are not in their library yet
    scores = score_test_users(Sim, items, train, hidden.user_id.unique())
    scores["blend"] = rec.blend(scores)
    scores["blend_penalty"] = diversity.apply_popularity_penalty(scores["blend"], scores["n_readers"], gamma)

    # 2. recommend by one score at a time, and measure the result
    results = []
    for name in [
        "n_readers", # baseline. The most popular items
        "similarity_score", # recommend by the similarity of the items that user has already read
        "similarity_score", # recommend by the content score of the read items (similar tags and genres)
        "blend", # similarity_score + similarity_score
        "blend_penalty", # blend with popularity penalty
    ]:
        predictions = scores[["user_id", "item_id"]].copy()
        predictions["score"] = scores[name]
        results.append(metrics.measure(name, predictions, hidden, items, Sim.index, k))

    return pd.concat(results)


def score_test_users(
    Sim: pd.DataFrame,
    items: dataset.Items,
    train: dataset.Interactions,
    user_ids: Iterable[int],
) -> pd.DataFrame:
    """
    Do for every test user what main.offline does for one user

    Returns one row per user and item:
        item_id  similarity_score  content_score  n_readers  user_id
    """
    reads = train[train.chapters_read > 0]
    n_readers = reads.groupby("item_id")["user_id"].count()  # item_id -> how many people have read it
    V = rec.item_vectors(items)

    tables = []
    for user_id in user_ids:
        known_ids = train[train.user_id == user_id].item_id  # items presented in the library (read or not)
        read_ids = reads[reads.user_id == user_id].item_id

        C = rec.content_score(V, items, read_ids)
        table = rec.score_candidates(Sim, C, n_readers, read_ids, known_ids)
        table["user_id"] = user_id
        tables.append(table)

    return pd.concat(tables).reset_index()  # reset_index: item_id becomes a normal column


if __name__ == "__main__":
    main()
