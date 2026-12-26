from collections.abc import Callable

import dataset

import metrics
import recommend
import post_processing as postproc
import pandas as pd


def main():
    outer_k = 50 # num of items to recommend for them to be post processed and shrink to inner_k quantity
    inner_k = 10 # num of items to actually recommend
    
    train, evaluation = dataset.temporal_split(dataset.load_movielens())
    
    bandit = postproc.Bandit(k=outer_k)

    models = {
        # "base_line": recommend.baseline,
        # "ease": recommend.ease,
        # "u2u": recommend.user2user_CF,
        # "i2i": recommend.item2item_CF,
        # "als": recommend.als,
        "nfc": recommend.nfc,
    }

    measures = list()

    # TODO: we shuold probably apply bm25 before these models
    for name, predict in models.items():
        prediction = predict(train,k=outer_k)
        
        bandit_train, bandit_test = dataset.split_train(train, quantile=0.8)
        regrets = bandit.apply(bandit_train, bandit_test)
        plot_regrets(regrets)
       
        
        prediction = postproc.apply_diversity(
            recs=prediction,
            all_items=train.items,
            k=inner_k,
        )
        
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
    
            #  hit_rate@10 coverage@10   ndcg@10 diversity.score@10 diversity.n_avg_genres@10 inequality@10
    # base_line    0.632799    0.037411  0.214495           0.557208                 10.029746      0.763251
    # ease         0.671123    0.255871  0.221997           0.542724                  9.769029      0.650953
    # u2u          0.547237    0.151283  0.153859           0.502527                  9.045494      0.869784
    # i2i           0.51426    0.352813  0.141590           0.461942                  8.314961      0.669818
    # als          0.705882    0.096942  0.274672           0.530524                  9.549431      0.736461
    # nfc          0.688057    0.146641  0.266162           0.533051                  9.594926      0.768791
    
    # === with MMR ===
              # hit_rate@10 coverage@10   ndcg@10 diversity.score@10 diversity.n_avg_genres@10 inequality@10
    # base_line    0.615865    0.059257  0.189750           0.813502                 14.643045      0.790617
    # ease         0.649733    0.248225  0.205189           0.699669                 12.594051      0.671515
    # u2u          0.520499    0.154833  0.134345           0.659327                 11.867892      0.859340
    # i2i           0.50713    0.339432  0.131240           0.640371                 11.526684      0.684394
    # als          0.696078     0.10213  0.260852           0.679207                 12.225722      0.755888
    # nfc          0.688948    0.139541  0.255673           0.665938                 11.986877      0.774301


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


def plot_regrets(regrets: list[float], window: int = 10**3) -> None:
    import matplotlib.pyplot as plt
    
    regret = pd.Series(regrets)

    fig, top = plt.subplots(figsize=(10, 5))

    top.plot(regret.rolling(window).mean(), linewidth=2)
    top.set_title("Average regret per round")
    top.set_ylim(bottom=0)
    top.set_xlabel("Round")
    top.xaxis.set_major_formatter("{x:,.0f}")  # 200,000 instead of 0.2
    
    fig.tight_layout()
    plt.show()

if __name__ == "__main__":
    main()


# TODO: I can approximate nearest search for "these are similar" titles in on the title page
