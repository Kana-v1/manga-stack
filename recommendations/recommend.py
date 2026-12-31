from typing import cast

import pandas as pd
import numpy as np
import dataset
from scipy.sparse import csr_matrix
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfTransformer


def i2i_similarity(interactions: dataset.Interactions, lambd=1000) -> pd.DataFrame:
    """
    Calculate item-to-item similarities with ease (TODO: compare with als).
    Similarity in this case measures how much chance has this item to be read if that item was read

    Returns `item_id` to `item_id` matrix where each cell represents similarity between 2 items
    """

    # drop low related data so similarities matrix fits into the memory
    reads = interactions[interactions.chapters_read > 0]
    n_readers = reads.groupby("item_id")["user_id"].transform("size")
    reads = reads[n_readers >= 20].assign(read=1.0)

    table = reads.pivot(index="user_id", columns="item_id", values="read").fillna(0)
    R = table.to_numpy()  # read
    n_items = R.shape[1]

    S = np.linalg.inv(R.T @ R + lambd * np.eye(n_items))  # similarities
    S = S / -np.diag(S)
    np.fill_diagonal(S, 0)  # item must not recommend itself
    """
        R.T @ R          S = inverse             B = S / -diag(S)

        A    B           A        B              A      B
    A  100   30      A  0.0129  -0.0097      A  -1.00   0.30
    B   30   40      B -0.0097   0.0323      B   0.75  -1.00
    """

    return pd.DataFrame(S, index=table.columns, columns=table.columns)


def item_vectors(items: dataset.Items) -> csr_matrix:
    """
    Turn tags, genres and type of every item into numbers

    Returns items x features matrix. Its rows are in the same order as `items`
    """

    def features(item) -> dict[str, float]:
        tag_weights = {"core": 1.0, "defining": 0.7, "recurrent": 0.4, "unweighted": 0.4, "incidental": 0.1}
        res = dict()

        for tag, weight in item.tags.items():
            res[f"tag:{tag}"] = tag_weights[weight]

        for genre in item.genres:
            res[f"genre:{genre}"] = 1.0

        res[f"type:{item.type}"] = 1.0

        return res

    F = DictVectorizer().fit_transform(features(item) for item in items.itertuples())
    
    # cast changes nothing: sklearn declares ndarray, but returns a sparse matrix here
    return cast(csr_matrix, TfidfTransformer().fit_transform(F))


def content_score(V: csr_matrix, items: dataset.Items, read_ids: pd.Series) -> pd.Series:
    """
    Calculates how similar every item is to the ones that the user has read

    Params:
        V - result of item_vectors(items). items x features matrix
        read_ids - item ids that the user has read

    Returns item_id -> score
    """
    read_rows = np.flatnonzero(items.item_id.isin(read_ids))

    profile = np.asarray(V[read_rows].mean(axis=0)).ravel()  # avg per item
    scores = V @ profile  # one score per item
    scores = (scores - scores.min()) / (scores.max() - scores.min())  # normalize

    return pd.Series(scores, index=items.item_id)


def score_candidates(
    Sim: pd.DataFrame,
    C: pd.Series,
    n_readers: pd.Series,
    read_ids: pd.Series,
    known_ids: pd.Series,
) -> pd.DataFrame:
    """
    Score everything that can be recommended to one user

    Params:
        Sim - result of i2i_similarity
        C - result of content_score for this user
        n_readers - item_id -> how many people have read it
        read_ids - item ids that the user has read
        known_ids - item ids that must not be recommended: read ones and the ones waiting in the library

    Returns item_id -> similarity_score, content_score, n_readers
    """
    candidates = Sim.index.difference(pd.Index(known_ids))

    # how much each item is similar to all the items the user has read
    similarity = Sim.loc[Sim.index.intersection(pd.Index(read_ids))].sum()

    # rank: both scores become 0..1
    return pd.DataFrame(
        {
            "similarity_score": similarity[candidates].rank(pct=True),
            "content_score": C[candidates].rank(pct=True),
            "n_readers": n_readers[candidates],
        }
    )


def confidence(n_readers: pd.Series) -> pd.Series:
    """How much to trust the similarity score: 0 = nobody has read the item, close to 1 = many people have"""
    return n_readers / (n_readers + 100)


def blend(scores: pd.DataFrame) -> pd.Series:
    """
    One final score per item out of the result of score_candidates.
    The more people have read an item, the more weight its similarity score has
    
    Params:
        scores contains:
            ``n_readers`` - num readers
            ``similarity_score`` - similarity score
            ``content_score`` - content score
    """
    alpha = confidence(scores["n_readers"])
    return alpha * scores["similarity_score"] + (1 - alpha) * scores["content_score"]
