import pandas as pd
from copy import deepcopy
import numpy as np
import collections


def measure(
    predictions: pd.DataFrame,
    true_values: pd.DataFrame,
    all_values: pd.DataFrame,  # ratings: user_id, item_id, rating, timestamp (seconds since 1970), watch_time_frac
    name: str,
    metrics: pd.DataFrame | None,
    covered_items: pd.Series | None,
    all_items: pd.DataFrame,  # items data: item_id, genres, title
) -> pd.DataFrame:
    ks = [
        # 3,
        # 5,
        10,
    ]
    if metrics is None:
        metrics = pd.DataFrame(columns=[[f"hit_rate@{k}", f"coverage@{k}"] for k in ks])

    for k in ks:
        metrics.loc[name, f"hit_rate@{k}"] = _metric_wrap(
            predictions=predictions,
            ground_truth=true_values,
            k=k,
            metric_by_user=_user_hr,
        )[0]

        metrics.loc[name, f"ndcg@{k}"] = _metric_wrap(
            predictions=predictions,
            ground_truth=true_values,
            k=k,
            metric_by_user=_user_ndcg,
        )[0]

        if covered_items is not None:
            metrics.loc[name, f"coverage@{k}"] = _coverage(predictions, k, all_values["item_id"])

        for metric, value in _diversity(predictions, k, all_items[["item_id", "genres"]].drop_duplicates()).items():
            metrics.loc[name, f"diversity.{metric}@{k}"] = value

        metrics.loc[name, f"inequality@{k}"] = _inqeality(predictions, k, all_items)

    return metrics


def _metric_wrap(
    predictions: pd.DataFrame,
    ground_truth: pd.DataFrame,
    k: int,
    metric_by_user,
) -> tuple[float, pd.Series]:
    """
    Prepare data for metric calculation (create dataframe with columns 'user_id', 'pred_list', 'gt_list').

    'predictions' contains
        a list of user ids ``user_id`` and
        a list or ratings ``rating``

    'pred_list' is a list of top-k recommendation ordered by relevance (most relevant is the first)
    'gt_list' is a list of items from tests data.
    Return mean metric value and dataframe with metric value for each user
    """
    top_k_predictions = _leave_top_k(predictions, k, "user_id", "rating")
    # prepare score lists
    predictions_grouped = top_k_predictions.sort_values(["user_id", "rating"], ascending=[False, False]).groupby("user_id")["item_id"].apply(list).rename("pred_list")

    gt_grouped = ground_truth.groupby("user_id")["item_id"].apply(list).rename("gt_list")
    to_compare = gt_grouped.to_frame().join(predictions_grouped, how="left")
    to_compare["pred_list"] = to_compare["pred_list"].apply(lambda x: x if isinstance(x, list) else [])
    # compute metric
    metric_by_user = to_compare.apply(metric_by_user, args=(k,), axis=1)

    return metric_by_user.mean(), metric_by_user


def _user_hr(row: pd.Series, _: int) -> int:
    """
    Calculate HitRate value.

    Hitrate  measures how many users got at least one useful recommendation.
    A recommendation is useful if the user really watched it later, in the test period

    'row' contains
        a list of ground truth items in ``gt_items`` and
        a list of recommended items in ``pred_list``.
    """
    gt = set(row["gt_list"])

    for item in row["pred_list"]:
        if item in gt:
            return 1

    return 0


def _user_ndcg(row: pd.Series, k: int) -> float:
    """
    Normalized Discounted Cumulative Gain

    measures how well rec sys ranks relevant elements
    """

    gt = set(row["gt_list"])
    dcg = sum(1 / np.log2(i + 2) for i, item in enumerate(row["pred_list"]) if item in gt)
    idcg = sum(1 / np.log2(i + 2) for i in range(min(len(gt), k)))

    return dcg / idcg


def _diversity(predictions: pd.DataFrame, k: int, all_items: pd.DataFrame) -> dict:
    """
    Calculate diversity metrics for a set of recommendations.
    Diversity measures by how many different categories appear in the recommendations.
    Higher diversity = more varied results

    'predictions' contains
        a list of user ids ``user_id`` and
        a list of item ids ``item_id`` and
        a list or ratings ``rating``
    'all_items' contains
        a list of item genres ``genre``
        a list of item ids ``item_id``
    """

    print(all_items)
    film_to_genre = dict(
        zip(
            all_items["item_id"],
            all_items["genres"],
        )
    )

    n_possible_genres = len(set(all_items["genres"].str.split("|").explode()))

    diversity_scores = []
    genre_counts = []
    all_genres = []

    predictions = _leave_top_k(predictions, k, "user_id", "rating")

    for user_id, item_ids in predictions.groupby("user_id")["item_id"]:
        genres = [film_to_genre.get(item_id, "Unknown") for item_id in item_ids]  # 'Action|Crime|Drama', 'Film-Noir|Thriller', ...
        user_genres = "|".join(genres).split("|")

        unique_genres = set(user_genres)
        genre_counts.append(len(unique_genres))
        all_genres.extend(user_genres)

        diversity_scores.append(len(unique_genres) / n_possible_genres)

    avg_diversity = np.mean(diversity_scores)
    avg_genres = np.mean(genre_counts)

    return {
        "score": avg_diversity,
        "n_avg_genres": avg_genres,
        # 'genres_distribution': collections.Counter(all_genres),
        # 'diversity_scores_per_user': diversity_scores,
    }


def _inqeality(predictions: pd.DataFrame, k: int, all_items: pd.DataFrame) -> float:
    """
    Calculate Gini coef to measure exposure inequality

    - 0.0: Every item gets equal exposure
    - 0.3-0.4: Acceptable inequality (natural popularity differences)
    - 0.5-0.6: Concerning inequality
    - 0.7+: Severe inequality (most items get no exposure)
    """

    def measure_item_exposure(predictions: pd.DataFrame, k: int, all_items: pd.DataFrame) -> np.ndarray:
        """
        Measure how often each item appears in recommendations
        """

        top_k = _leave_top_k(predictions, k, "user_id", "rating")
        items_ids = top_k["item_id"]
        counts = items_ids.value_counts()  # index: item id. value: how many times each item was recommended
        counts = counts.reindex(all_items["item_id"].unique(), fill_value=0).to_numpy()  # add 0s for items that were not recommended

        return np.sort(counts)

    exposure_counts = measure_item_exposure(predictions, k, all_items)

    if exposure_counts.sum() == 0:
        return 1

    # remove zeros for calculation (or they dominate
    # p.s. they might be included to penalize for not including items more heavily
    exposure_counts = exposure_counts[exposure_counts > 0]

    n = len(exposure_counts)
    idxs = np.arange(1, n + 1)

    # gini formula (simplified):
    # G = 2 * sum(i * x_i) / (n * sum(X)) - (n + 1) / n
    gini = 2 * np.sum(idxs * exposure_counts) / (n * np.sum(exposure_counts)) - (n + 1) / n

    return float(gini)


def _coverage(predictions: pd.DataFrame, k: int, all_items: pd.Series) -> float:
    """
    Calculate coverage value (% of all items that took a place in the recommendation).

    'predictions' contains
        a list of user ids ``user_id`` and
        a list or ratings ``rating``
    'all_items' contains
        a list of item ids ``item_id``
    """
    top_k_predictions = set(_leave_top_k(predictions, k, "user_id", "rating")["item_id"].values)
    all_items_unique = set(all_items.unique())

    return len(top_k_predictions & all_items_unique) / len(all_items_unique)


def _leave_top_k(predictions: pd.DataFrame, k: int, group_by_col: str, order_by_col: str) -> pd.DataFrame:
    """
    crop predictions to leave top-k recommendations for each user
    """
    if predictions.groupby(group_by_col)[group_by_col].count().max() <= k:
        return predictions

    cropped_pred = deepcopy(predictions)
    cropped_pred["rank"] = cropped_pred.groupby(group_by_col)[[order_by_col]].rank(method="first", ascending=False)

    cropped_pred = cropped_pred[cropped_pred["rank"] <= k].drop(columns=["rank"])
    return cropped_pred
