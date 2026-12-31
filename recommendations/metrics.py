import numpy as np
import pandas as pd

import dataset


def measure(
    name: str,
    predictions: pd.DataFrame,
    relevant: pd.DataFrame,
    items: dataset.Items,
    candidates: pd.Index,
    k: int = 10,
) -> pd.DataFrame:
    """
    Measure how good the recommendations of one model are.

    Params:
        name - model name, becomes the row label
        predictions - user_id, item_id, score. Higher score = better recommendation
        relevant - user_id, item_id. What each user really read, but the model did not see
        items - to look up genres
        candidates - item ids that the model is able to recommend (Sim.index)
        k - how many recommendations per user to look at

    Returns one row with a column per metric. Use pd.concat to compare several models
    """
    top_k = _leave_top_k(predictions, k)
    by_user = _lists_by_user(top_k, relevant)

    return pd.DataFrame(
        {
            f"hit_rate@{k}": by_user.apply(_user_hit_rate, axis=1).mean(),
            f"ndcg@{k}": by_user.apply(_user_ndcg, args=(k,), axis=1).mean(),
            f"coverage@{k}": _coverage(top_k, candidates),
            f"n_genres@{k}": _n_genres(top_k, items),
            f"inequality@{k}": _inequality(top_k),
        },
        index=[name],
    )


def _leave_top_k(predictions: pd.DataFrame, k: int) -> pd.DataFrame:
    """k best recommendations of each user, the best is the first"""
    return predictions.sort_values(["user_id", "score"], ascending=[True, False]).groupby("user_id").head(k)


def _lists_by_user(top_k: pd.DataFrame, relevant: pd.DataFrame) -> pd.DataFrame:
    """
    Returns user_id -> pred_list, gt_list

    pred_list - recommended item ids, the best is the first
    gt_list - item ids that the user really read
    """
    pred_lists = top_k.groupby("user_id")["item_id"].apply(list).rename("pred_list")
    gt_lists = relevant.groupby("user_id")["item_id"].apply(list).rename("gt_list")

    # left join: a user without any recommendations counts as a miss, instead of disappearing
    by_user = gt_lists.to_frame().join(pred_lists, how="left")
    by_user["pred_list"] = by_user["pred_list"].apply(lambda x: x if isinstance(x, list) else [])

    return by_user


def _user_hit_rate(row: pd.Series) -> int:
    """1 if the user really read at least one of the recommended items, else 0"""
    return int(bool(set(row["pred_list"]) & set(row["gt_list"])))


def _user_ndcg(row: pd.Series, k: int) -> float:
    """
    Normalized Discounted Cumulative Gain

    Counts hits, but a hit on the 1st place is worth more than on the 10th.
    1.0 = all top places are hits, 0.0 = no hits
    """
    gt = set(row["gt_list"])
    dcg = sum(1 / np.log2(i + 2) for i, item in enumerate(row["pred_list"]) if item in gt)
    idcg = sum(1 / np.log2(i + 2) for i in range(min(len(gt), k)))  # the best possible dcg

    return dcg / idcg


def _coverage(top_k: pd.DataFrame, candidates: pd.Index) -> float:
    """Share of the candidates that were recommended to at least one user"""
    return candidates.isin(top_k["item_id"]).mean()


def _n_genres(top_k: pd.DataFrame, items: dataset.Items) -> float:
    """How many different genres one user gets, on average. There are 21 in total"""
    genres = items.set_index("item_id")["genres"]  # 105398 -> ["Action", "Fantasy"]
    recommended = top_k[["user_id"]].assign(genre=genres.reindex(top_k["item_id"]).to_numpy())

    # explode: one row per genre instead of one row per item
    return recommended.explode("genre").groupby("user_id")["genre"].nunique().mean()


def _inequality(top_k: pd.DataFrame) -> float:
    """
    Gini coefficient of how often each item is recommended

    0.0 = all recommended items appear equally often, close to 1.0 = a few items take almost all places.
    Items that were never recommended are not counted here, coverage shows them
    """
    counts = np.sort(top_k["item_id"].value_counts().to_numpy())  # [1, 1, 3, 250]
    n = len(counts)
    if n == 0:
        return 1.0

    # G = 2 * sum(i * x_i) / (n * sum(x)) - (n + 1) / n
    places = np.arange(1, n + 1)
    return float(2 * np.sum(places * counts) / (n * counts.sum()) - (n + 1) / n)
