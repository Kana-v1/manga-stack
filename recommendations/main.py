from collections.abc import Callable

import dataset

import metrics
import recommend
import pandas as pd


def main():
    train, evaluation = dataset.temporal_split(dataset.load_movielens())


    models = {
        "base_line": recommend.baseline,
        "ease": recommend.ease,
        "u2u": recommend.user2user_CF,
        "i2i": recommend.item2item_CF,
        "als": recommend.als,
        "nfc": recommend.nfc,
    }

    measures = list()

    # TODO: we shuold probably apply bm25 before these models
    for name, predict in models.items():
        prediction = predict(train)
        measures.append(
            metrics.measure(
                predictions=prediction,
                true_values=evaluation.relevant,
                all_values=train.ratings,
                name=name,
                metrics=None,
                covered_items=train.ratings['item_id'],
                all_items=train.items
            )
        )

    table = pd.concat(measures)
    print(table.to_string())
    
    #               hit_rate@10 coverage@10   ndcg@10
    # base_line    0.632799    0.037411  0.214495
    # ease         0.671123    0.255871  0.221997
    # u2u          0.547237    0.151283  0.153859
    # i2i           0.51426    0.352813  0.141590
    # als          0.705882    0.096942  0.274672
    # nfc          0.688057    0.146641  0.266162


def try_als() -> list[Callable[[dataset.TrainSet], pd.DataFrame]]:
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

    def als_verbose(train_data: dataset.TrainSet, **kwargs) -> pd.DataFrame:
        print(f"alpha: {kwargs['alpha']}, lambd: {kwargs['lambd']}, num_factors: {kwargs['num_factors']}, epsilon: {kwargs['epsilon']}")
        return recommend.als(train_data, **kwargs)

    # the best is alpha: 15, lambd: 100, num_factors: 32, epsilon: 10. But same params with factors == 16 has almost same metrics but better speed
    return [partial(als_verbose, **param) for param in params]


if __name__ == "__main__":
    main()


# TODO: I can approximate nearest search for "these are similar" titles in on the title page
