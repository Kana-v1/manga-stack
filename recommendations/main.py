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
        # "base_line": recommend.baseline,
        # "ease": recommend.ease,
        # "u2u": recommend.user2user_CF,
        # "i2i": recommend.item2item_CF,
        "als": recommend.als,
    }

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
        
if __name__ == "__main__":
    main()


# TODO: I can approximate nearest search for "these are similar" titles in on the title page