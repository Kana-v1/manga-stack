import pandas as pd
import numpy as np
import dataset
from copy import deepcopy
import sklearn.feature_extraction as ft


def i2i_similarity(interactions: dataset.Interactions, lambd=1000) -> pd.DataFrame:
    """
    Calculate item-to-item similarities with ease (TODO: compare with als).
    Similarity in this case measures how much chance has this manga to be read if that manga was read

    Returns `item_id` to `item_id` matrix where each cell represents similarity between 2 items
    """

    # drop low related data so similarities matrix fits into the memory
    reads = interactions[interactions.chapters_read > 0]
    n_readers = reads.groupby("item_id")["user_id"].transform("size")
    reads = reads[n_readers >= 20].assign(read=1.0)

    table = reads.pivot(index="user_id", columns="item_id", values="read").fillna(0)
    R = table.to_numpy()  # read
    n_mangas = R.shape[1]

    S = np.linalg.inv(R.T @ R + lambd * np.eye(n_mangas))  # similarities
    S = S / -np.diag(S)
    np.fill_diagonal(S, 0)  # manga must not recommend itself
    """
        R.T @ R          S = inverse             B = S / -diag(S)

        A    B           A        B              A      B
    A  100   30      A  0.0129  -0.0097      A  -1.00   0.30
    B   30   40      B -0.0097   0.0323      B   0.75  -1.00
    """

    return pd.DataFrame(S, index=table.columns, columns=table.columns)


def content_score(items: dataset.Items, interactions: dataset.Interactions, user_id:int) -> pd.Series:
    """
    Calculates score of the read items for a specific user
    
    Returns item_id -> score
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

    F = ft.DictVectorizer().fit_transform(features(item) for item in items.itertuples())
    V = ft.text.TfidfTransformer().fit_transform(F)  # items x features

    
    read_ids = interactions[(interactions.user_id == user_id) & (interactions.chapters_read > 0)].item_id
    read_rows = np.flatnonzero(items.item_id.isin(read_ids))

    profile = np.asarray(V[read_rows].mean(axis=0)).ravel()  # avg per manga
    scores = V @ profile  # one score per manga
    scores = (scores - scores.min()) / (scores.max() - scores.min())  # normalize

    return pd.Series(scores, index=items.item_id)
