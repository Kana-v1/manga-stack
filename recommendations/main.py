from collections.abc import Callable

import dataset

import metrics
import recommend
import pandas as pd


def main():
    movielens = dataset.load_movielens()
    time_threshold = movielens.ratings["timestamp"].quantile(0.8, interpolation="nearest")

    train_data = movielens.ratings[movielens.ratings["timestamp"] <= time_threshold]
    test_data = movielens.ratings[movielens.ratings["timestamp"] > time_threshold]

    measures = list()

    # remain only users that are presented in both train and test sets
    users_intersection = set(test_data["user_id"]) & set(train_data["user_id"])
    test_users = sorted(list(users_intersection))

    test_data = test_data[test_data["user_id"].isin(test_users)]  #  keep only the test ratings from users who also have ratings in train_data (since metrics join left)
    liked = test_data[test_data["rating"] >= 4]  # remain only recommended items that user actually liked in test time (put at least rating 4)

    models = {
        "base_line": recommend.baseline,
        "ease": recommend.ease,
        "u2u": recommend.user2user_CF,
        "i2i": recommend.item2item_CF,
        "als": recommend.als,
    }

    # TODO: we shuold probably apply bm25 before these models
    for name, predict in models.items():
        prediction = predict(train_data, test_users)
        measures.append(
            metrics.measure(
                predictions=prediction,
                true_values=liked,
                all_values=train_data["item_id"],
                name=name,
                metrics=None,
                covered_items=train_data["item_id"],
            )
        )

    table = pd.concat(measures)
    print(table.to_string())


def try_als() -> list[Callable[[pd.DataFrame, list[int]], pd.DataFrame]]:
    """
    try difference hyper params for als
    """

    from functools import partial
    from itertools import product
    import numpy as np

    # params = [
    #     {"num_factors": 32, "alpha": alpha, "epsilon": 1, "lambd": lambd}
    #     for alpha, lambd in product([5, 15, 40], [1, 10, 50, 100])
    # ] # pick main params

    # params = [{"num_factors": num_factors, "alpha": 5, "epsilon": 1, "lambd": 100} for num_factors in [16, 32, 64, 128]] # pick num factors
    # params = [{"num_factors": 32, "alpha": 5, "epsilon": epsilon, "lambd": 100} for epsilon in np.geomspace(0.1, 10, 5).tolist()]  # 0.1, 0.316, 1.0, 3.16, 10.0; pick epsilon

    params = [{"num_factors": num_factors, "alpha": alpha, "epsilon": 1, "lambd": lambd, "epsilon": epsilon} for alpha, lambd, num_factors, epsilon in product([5, 15], [50, 100], [16, 32], [3.162, 10])]  # select over top n params across all params

    def als_verbose(train_data: pd.DataFrame, test_users: list[int], **kwargs) -> pd.DataFrame:
        print(f"alpha: {kwargs['alpha']}, lambd: {kwargs['lambd']}, num_factors: {kwargs['num_factors']}, epsilon: {kwargs['epsilon']}")
        return recommend.als(train_data, test_users, **kwargs)

    # the best is alpha: 15, lambd: 100, num_factors: 32, epsilon: 10. But same params with factors == 16 has almost same metrics but better speed
    return [partial(als_verbose, **param) for param in params]


if __name__ == "__main__":
    main()


# TODO: I can approximate nearest search for "these are similar" titles in on the title page
