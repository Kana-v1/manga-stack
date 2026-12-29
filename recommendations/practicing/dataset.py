import io
import os
import urllib.request
import zipfile
from dataclasses import dataclass, replace

import pandas as pd
import numpy as np

# MovieLens 1M: 1,000,209 ratings (1 to 5 stars) of 3,706 films by 6,040 users, from GroupLens.
# The zip is about 6 MB. It is downloaded once, into DATA_DIR.
MOVIELENS_URL = "https://files.grouplens.org/datasets/movielens/ml-1m.zip"
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


@dataclass
class MovieLens:
    """The three tables of MovieLens 1M, with the column names that rs_datasets uses."""

    ratings: pd.DataFrame  # user_id, item_id, rating, timestamp (seconds since 1970), watch_time_frac
    items: pd.DataFrame  # item_id, title, genres ("Action|Comedy")
    users: pd.DataFrame  # user_id, gender, age, occupation, zip_code

    def synthesize_implicit_feedback(self):
        def add_watch_time(movies, noise: float = 0.15, seed: int = 42):
            ratings = movies.ratings
            ratings_norm = (ratings["rating"] - 1.0) / 4.0  # 1..5 -> 0..1

            rng = np.random.default_rng(seed)
            watch_frac = np.clip(ratings_norm + rng.normal(0, noise, size=len(ratings)), 0.0, 1.0)

            ratings["watch_time_frac"] = watch_frac

            # import matplotlib.pyplot as plt

            # ratings.boxplot(column="watch_time_frac", by="rating")
            # plt.suptitle("")
            # plt.title("Watch Time (%) by Rating")
            # plt.ylabel("Watch Time (%)")
            # plt.show()

        add_watch_time(self)


@dataclass(frozen=True)
class TrainSet:  # everything a model may see
    ratings: pd.DataFrame  # train-period interactions only
    users: pd.DataFrame  # static user features (gender, age, occupation, zip)
    items: pd.DataFrame  # static item features (genres)
    target_users: list[int]  # users to recommend for


@dataclass(frozen=True)
class EvalSet:  # only the metrics see this
    relevant: pd.DataFrame  # test-period ratings >= 4 of target_users


def temporal_split(ml: MovieLens, quantile: float = 0.8) -> tuple[TrainSet, EvalSet]:
    time_threshold = ml.ratings["timestamp"].quantile(quantile, interpolation="nearest")

    train_data = ml.ratings[ml.ratings["timestamp"] <= time_threshold]
    test_data = ml.ratings[ml.ratings["timestamp"] > time_threshold]

    # remain only users that are presented in both train and test sets
    users_intersection = set(test_data["user_id"]) & set(train_data["user_id"])
    test_users = sorted(list(users_intersection))

    test_data = test_data[test_data["user_id"].isin(test_users)]  #  keep only the test ratings from users who also have ratings in train_data (since metrics join left)
    liked = test_data[test_data["rating"] >= 4]  # remain only recommended items that user actually liked in test time (put at least rating 4)

    return (
        TrainSet(ratings=train_data, users=ml.users, items=ml.items, target_users=test_users),
        EvalSet(relevant=liked),
    )
    
def split_train(data: TrainSet, quantile: float = 0.8) -> tuple[TrainSet, TrainSet]:
    ratings = data.ratings
    threshold = ratings["timestamp"].quantile(quantile, interpolation="nearest")
    
    older = ratings[ratings["timestamp"] <= threshold]
    newer = ratings[ratings["timestamp"] > threshold]

    return replace(data, ratings=older), replace(data, ratings=newer)  # from dataclasses import replace



def load_movielens() -> MovieLens:
    """MovieLens 1M as three pandas tables. The first call downloads it."""
    # 1. Download the zip, unless it is in DATA_DIR already.
    folder = os.path.join(DATA_DIR, "ml-1m")
    if not os.path.isdir(folder):
        os.makedirs(DATA_DIR, exist_ok=True)
        with urllib.request.urlopen(MOVIELENS_URL) as response:
            zipfile.ZipFile(io.BytesIO(response.read())).extractall(DATA_DIR)

    def read(name: str, columns: list[str]) -> pd.DataFrame:
        return pd.read_csv(
            os.path.join(folder, name),
            sep="::",
            engine="python",
            names=columns,
            encoding="latin-1",
        )

    movies = MovieLens(
        ratings=read("ratings.dat", ["user_id", "item_id", "rating", "timestamp"]),
        items=read("movies.dat", ["item_id", "title", "genres"]),
        users=read("users.dat", ["user_id", "gender", "age", "occupation", "zip_code"]),
    )

    movies.synthesize_implicit_feedback()

    return movies
